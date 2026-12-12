/* SPDX-License-Identifier: GPL-2.0-only */
#define _GNU_SOURCE
#include "reports.h"
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <systemd/sd-bus.h>
#include <systemd/sd-daemon.h>
#include <time.h>
#include <unistd.h>

#define BLUEZ "org.bluez"
#define GATT BLUEZ ".Gatt"
#define ADV BLUEZ ".LEAdvertisement1"
#define DEVICE BLUEZ ".Device1"
#define APP "/org/reimuks/w202_hid"
#define HID APP "/hid"
#define BATTERY APP "/battery"
#define DEVICE_INFO APP "/device_info"
#define ADVERTISEMENT "/org/reimuks/w202_hid_advertisement"
#define KBD HID "/keyboard"
#define MOUSE HID "/pointer"
#define MEDIA HID "/consumer"
#define LED HID "/led"
#define UUID(n) "0000" n "-0000-1000-8000-00805f9b34fb"
#define HID_UUID UUID("1812")
#define PAIR_SECONDS 120
#define QUEUE_SIZE 32
#define STATUS_DIR "/run/w202-bluetooth-hid"

struct channel {
    int fd;
    unsigned head, count;
    uint8_t queue[QUEUE_SIZE][KEYBOARD_SIZE];
};

struct source {
    int fd;
    bool desynced;
};

struct app {
    sd_bus *bus;
    const char *bluez_owner, *peer;
    char adapter[48];
    bool pair_only, managed, ready, suspended, stopping, failed;
    struct source kb, pad;
    struct keyboard keyboard;
    struct touchpad touchpad;
    struct channel channels[REPORT_COUNT];
};

enum value_type { FIXED, SERVICE, CONTROL, OUTPUT, INPUT, BATTERY_LEVEL };
struct attribute {
    struct app *app;
    const char *path, *uuid, *characteristic;
    const char *service;
    enum value_type type;
    const uint8_t *value;
    size_t size;
    int report;
};

static volatile sig_atomic_t stop_signal;

static void handle_signal(int sig)
{
    (void)sig;
    stop_signal = 1;
}

static uint64_t now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static void close_channel(struct channel *ch)
{
    if (ch->fd >= 0)
        close(ch->fd);
    *ch = (struct channel){ .fd = -1 };
}

static void flush(struct app *app, int report)
{
    struct channel *ch = &app->channels[report];
    while (ch->fd >= 0 && ch->count) {
        const size_t size = report_sizes[report];
        ssize_t n = send(ch->fd, ch->queue[ch->head], size, MSG_NOSIGNAL);
        if (n < 0 && errno == EINTR)
            continue;
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
            return;
        if (n != (ssize_t)size) {
            close_channel(ch);
            return;
        }
        ch->head = (ch->head + 1) % QUEUE_SIZE;
        --ch->count;
    }
}

static void transmit(void *ctx, int report, const uint8_t *data)
{
    struct app *app = ctx;
    struct channel *ch = &app->channels[report];
    if (ch->fd < 0)
        return;
    /* On prolonged pressure, keep the newest state (including releases). */
    if (ch->count == QUEUE_SIZE)
        ch->head = ch->count = 0;
    memcpy(ch->queue[(ch->head + ch->count) % QUEUE_SIZE], data, report_sizes[report]);
    ++ch->count;
    flush(app, report);
}

static void neutral(struct app *app, int report)
{
    const uint8_t zero[KEYBOARD_SIZE] = {0};
    app->channels[report].count = 0;
    transmit(app, report, zero);
}

static void reset_input(struct app *app, bool is_pad)
{
    if (is_pad) {
        touchpad_reset(&app->touchpad);
        neutral(app, POINTER);
    } else {
        keyboard_reset(&app->keyboard);
        neutral(app, KEYBOARD);
        neutral(app, CONSUMER);
    }
}

static void release_source(struct app *app, bool is_pad)
{
    struct source *source = is_pad ? &app->pad : &app->kb;
    reset_input(app, is_pad);
    if (source->fd >= 0) {
        ioctl(source->fd, EVIOCGRAB, 0);
        close(source->fd);
    }
    *source = (struct source){ .fd = -1 };
}

static int publish_status(const struct app *app)
{
    FILE *status = fopen(STATUS_DIR "/status.new", "we");
    if (!status)
        return -errno;
    int r = fprintf(status, "{\"enabled\":true,\"keyboard\":%s,\"touchpad\":%s}\n",
                    app->kb.fd >= 0 ? "true" : "false", app->pad.fd >= 0 ? "true" : "false");
    if (fclose(status) || r < 0)
        return -EIO;
    return rename(STATUS_DIR "/status.new", STATUS_DIR "/status.json") ? -errno : 0;
}

static bool grab_idle_input(int fd)
{
    /* Let existing local key presses and clicks finish before switching. */
    uint8_t keys[(KEY_MAX + 8) / 8] = {0};
    if (ioctl(fd, EVIOCGKEY(sizeof(keys)), keys) < 0)
        return false;
    for (size_t i = 0; i < sizeof(keys); ++i)
        if (keys[i])
            return false;
    return ioctl(fd, EVIOCGRAB, 1) == 0;
}

static void read_pad_slot(struct app *app)
{
    struct input_absinfo abs;
    app->touchpad.slot = ioctl(app->pad.fd, EVIOCGABS(ABS_MT_SLOT), &abs) >= 0 &&
        abs.value >= 0 && abs.value < SLOTS ? abs.value : -1;
}

static void find_inputs(struct app *app, bool want_kb, bool want_pad)
{
    DIR *dir = opendir("/dev/input");
    if (!dir)
        return;
    for (struct dirent *e; (e = readdir(dir));) {
        if (strncmp(e->d_name, "event", 5))
            continue;
        int fd = openat(dirfd(dir), e->d_name, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
        if (fd < 0)
            continue;
        struct input_id id;
        char phys[64] = {0};
        if (ioctl(fd, EVIOCGID, &id) >= 0 && id.bustype == BUS_RS232 &&
            id.vendor == 0x19d2 && ioctl(fd, EVIOCGPHYS(sizeof(phys) - 1), phys) >= 0) {
            if (want_kb && id.product == 0x1987 && !strcmp(phys, "w202-zsk/keyboard") &&
                grab_idle_input(fd)) {
                app->kb.fd = fd;
                want_kb = false;
                continue;
            }
            if (want_pad && id.product == 0x2023 && !strcmp(phys, "w202-zsk/touchpad") &&
                grab_idle_input(fd)) {
                app->pad.fd = fd;
                read_pad_slot(app);
                want_pad = false;
                continue;
            }
        }
        close(fd);
    }
    closedir(dir);
}

static void read_input(struct app *app, bool is_pad)
{
    struct source *source = is_pad ? &app->pad : &app->kb;
    struct input_event events[32];
    ssize_t n = read(source->fd, events, sizeof(events));
    if (n < 0 && (errno == EAGAIN || errno == EINTR))
        return;
    if (n <= 0 || n % sizeof(events[0])) {
        release_source(app, is_pad);
        return;
    }
    for (size_t i = 0; i < (size_t)n / sizeof(events[0]); ++i) {
        const struct input_event *ev = &events[i];
        if (ev->type == EV_SYN && ev->code == SYN_DROPPED) {
            source->desynced = true;
            reset_input(app, is_pad);
        } else if (source->desynced) {
            if (ev->type == EV_SYN && ev->code == SYN_REPORT) {
                source->desynced = false;
                if (is_pad)
                    read_pad_slot(app);
            }
        } else if (is_pad) {
            touchpad_event(&app->touchpad, ev, transmit, app);
        } else {
            keyboard_event(&app->keyboard, ev, transmit, app);
        }
    }
}

struct options {
    const char *device, *link;
    uint16_t mtu, offset;
};

static int read_options(sd_bus_message *message, struct options *opts)
{
    int r = sd_bus_message_enter_container(message, 'a', "{sv}");
    if (r <= 0)
        return r < 0 ? r : -EINVAL;
    while ((r = sd_bus_message_enter_container(message, 'e', "sv")) > 0) {
        const char *key;
        if ((r = sd_bus_message_read(message, "s", &key)) < 0)
            return r;
        if (!strcmp(key, "device"))
            r = sd_bus_message_read(message, "v", "o", &opts->device);
        else if (!strcmp(key, "link"))
            r = sd_bus_message_read(message, "v", "s", &opts->link);
        else if (!strcmp(key, "mtu"))
            r = sd_bus_message_read(message, "v", "q", &opts->mtu);
        else if (!strcmp(key, "offset"))
            r = sd_bus_message_read(message, "v", "q", &opts->offset);
        else
            r = sd_bus_message_skip(message, "v");
        if (r < 0 || (r = sd_bus_message_exit_container(message)) < 0)
            return r;
    }
    return r < 0 ? r : sd_bus_message_exit_container(message);
}

static bool from_bluez(const struct app *app, sd_bus_message *message)
{
    const char *sender = sd_bus_message_get_sender(message);
    return sender && !strcmp(sender, app->bluez_owner);
}

static bool bonded_peer(struct app *app, const char *path)
{
    int bonded = 0;
    char *address = NULL;
    if (!app->peer || !path)
        return false;
    int r = sd_bus_get_property_string(app->bus, app->bluez_owner, path,
                                       DEVICE, "Address", NULL, &address);
    bool ok = r >= 0 && !strcasecmp(address, app->peer) &&
        sd_bus_get_property_trivial(app->bus, app->bluez_owner, path, DEVICE,
                                    "Bonded", NULL, 'b', &bonded) >= 0 && bonded;
    free(address);
    return ok;
}

static bool le_device(const struct app *app, const struct options *opts)
{
    size_t count = strlen(app->adapter);
    return opts->device && opts->link && !strcmp(opts->link, "LE") &&
        !strncmp(opts->device, app->adapter, count) && !strncmp(opts->device + count, "/dev_", 5);
}

static bool selected_peer(struct app *app, const struct options *opts)
{
    return le_device(app, opts) && bonded_peer(app, opts->device);
}

static int denied(sd_bus_message *message)
{
    return sd_bus_reply_method_errorf(message, BLUEZ ".Error.Failed", "HID peer unavailable");
}

static int acquire(sd_bus_message *message, void *data, sd_bus_error *error)
{
    (void)error;
    struct attribute *attr = data;
    struct app *app = attr->app;
    struct options opts = {0};
    if (!from_bluez(app, message) || read_options(message, &opts) < 0 || opts.mtu < 23 ||
        !(app->pair_only ? le_device(app, &opts) : selected_peer(app, &opts)))
        return denied(message);

    int sockets[2];
    if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0, sockets) < 0)
        return -errno;
    int r = sd_bus_reply_method_return(message, "hq", sockets[1], opts.mtu);
    close(sockets[1]); /* sd-bus has its own duplicate */
    if (r < 0) {
        close(sockets[0]);
        return r;
    }
    struct channel *ch = &app->channels[attr->report];
    close_channel(ch);
    ch->fd = sockets[0];
    /* Skip input that was already queued before the new subscription. */
    if (attr->report == CONSUMER)
        neutral(app, CONSUMER);
    else
        release_source(app, attr->report == POINTER);
    return r;
}

static int read_value(sd_bus_message *message, void *data, sd_bus_error *error)
{
    (void)error;
    const struct attribute *attr = data;
    struct options opts = {0};
    if (!from_bluez(attr->app, message))
        return denied(message);
    int r = read_options(message, &opts);
    if (r < 0)
        return r;
    size_t size = attr->type == INPUT ? report_sizes[attr->report] : attr->size;
    if (opts.offset > size)
        return sd_bus_reply_method_errorf(message, BLUEZ ".Error.InvalidOffset", "Invalid offset");
    uint8_t buffer[KEYBOARD_SIZE] = {0};
    if (attr->type == BATTERY_LEVEL) {
        FILE *battery = fopen("/sys/class/power_supply/w202-battery/capacity", "re");
        int percent = -1;
        if (battery) {
            if (fscanf(battery, "%d", &percent) != 1)
                percent = -1;
            fclose(battery);
        }
        if (percent < 0 || percent > 100)
            return sd_bus_reply_method_errorf(message, BLUEZ ".Error.Failed", "Battery level unavailable");
        buffer[0] = (uint8_t)percent;
    }
    const uint8_t *value = attr->value ? attr->value : buffer;
    sd_bus_message *reply = NULL;
    if ((r = sd_bus_message_new_method_return(message, &reply)) >= 0 &&
        (r = sd_bus_message_append_array(reply, 'y', value + opts.offset, size - opts.offset)) >= 0)
        r = sd_bus_send(NULL, reply, NULL);
    sd_bus_message_unref(reply);
    return r;
}

static int write_value(sd_bus_message *message, void *data, sd_bus_error *error)
{
    (void)error;
    const struct attribute *attr = data;
    struct app *app = attr->app;
    const void *bytes;
    size_t size;
    struct options opts = {0};
    if (!from_bluez(app, message))
        return denied(message);
    int r = sd_bus_message_read_array(message, 'y', &bytes, &size);
    if (r < 0 || (r = read_options(message, &opts)) < 0)
        return r;
    if (opts.offset)
        return sd_bus_reply_method_errorf(message, BLUEZ ".Error.InvalidOffset", "Invalid offset");
    if (size != 1)
        return sd_bus_reply_method_errorf(message, BLUEZ ".Error.InvalidValueLength", "Expected one byte");
    if (attr->type == CONTROL && selected_peer(app, &opts)) {
        uint8_t command = *(const uint8_t *)bytes;
        if (command <= 1 && app->suspended == (command == 1)) {
            app->suspended = command == 0;
            release_source(app, false);
            release_source(app, true);
        }
    }
    return sd_bus_reply_method_return(message, "");
}

static int property(sd_bus *bus, const char *path, const char *interface, const char *prop,
                    sd_bus_message *reply, void *data, sd_bus_error *error)
{
    (void)bus; (void)path; (void)interface; (void)error;
    const struct attribute *attr = data;
    if (!strcmp(prop, "UUID"))
        return sd_bus_message_append(reply, "s", attr->uuid);
    if (!strcmp(prop, "Primary"))
        return sd_bus_message_append(reply, "b", 1);
    if (!strcmp(prop, "Service"))
        return sd_bus_message_append(reply, "o", attr->service ? attr->service : HID);
    if (!strcmp(prop, "Characteristic"))
        return sd_bus_message_append(reply, "o", attr->characteristic);
    if (!strcmp(prop, "NotifyAcquired"))
        return sd_bus_message_append(reply, "b", attr->app->channels[attr->report].fd >= 0);
    switch (attr->type) {
    case CONTROL: return sd_bus_message_append(reply, "as", 2, "write-without-response", "encrypt-write");
    case OUTPUT: return sd_bus_message_append(reply, "as", 3, "encrypt-read", "encrypt-write", "write-without-response");
    case INPUT: return sd_bus_message_append(reply, "as", 2, "encrypt-read", "encrypt-notify");
    default: return sd_bus_message_append(reply, "as", 1, "read");
    }
}

#define PROP(n, t) SD_BUS_PROPERTY(n, t, property, 0, SD_BUS_VTABLE_PROPERTY_CONST)
#define METHOD(n, in, out, cb) SD_BUS_METHOD(n, in, out, cb, SD_BUS_VTABLE_UNPRIVILEGED)
static const sd_bus_vtable service[] = {
    SD_BUS_VTABLE_START(0), PROP("UUID", "s"), PROP("Primary", "b"), SD_BUS_VTABLE_END
};
static const sd_bus_vtable descriptor[] = {
    SD_BUS_VTABLE_START(0), PROP("UUID", "s"), PROP("Characteristic", "o"), PROP("Flags", "as"),
    METHOD("ReadValue", "a{sv}", "ay", read_value), SD_BUS_VTABLE_END
};
#define CHARACTERISTIC PROP("UUID", "s"), PROP("Service", "o"), PROP("Flags", "as")
#define READ METHOD("ReadValue", "a{sv}", "ay", read_value)
#define WRITE METHOD("WriteValue", "aya{sv}", "", write_value)
static const sd_bus_vtable readable[] = {
    SD_BUS_VTABLE_START(0), CHARACTERISTIC, READ, SD_BUS_VTABLE_END
};
static const sd_bus_vtable writable[] = {
    SD_BUS_VTABLE_START(0), CHARACTERISTIC, WRITE, SD_BUS_VTABLE_END
};
static const sd_bus_vtable output[] = {
    SD_BUS_VTABLE_START(0), CHARACTERISTIC, READ, WRITE, SD_BUS_VTABLE_END
};
static const sd_bus_vtable input[] = {
    SD_BUS_VTABLE_START(0), CHARACTERISTIC, READ,
    SD_BUS_PROPERTY("NotifyAcquired", "b", property, 0, 0),
    METHOD("AcquireNotify", "a{sv}", "hq", acquire), SD_BUS_VTABLE_END
};

static int advertisement_property(sd_bus *bus, const char *path, const char *interface,
                                  const char *prop, sd_bus_message *reply, void *data,
                                  sd_bus_error *error)
{
    (void)bus; (void)path; (void)interface; (void)error;
    const struct app *app = data;
    if (!strcmp(prop, "Type"))
        return sd_bus_message_append(reply, "s", "peripheral");
    if (!strcmp(prop, "ServiceUUIDs"))
        return sd_bus_message_append(reply, "as", 1, HID_UUID);
    if (!strcmp(prop, "LocalName"))
        return sd_bus_message_append(reply, "s", "W202DS HID");
    if (!strcmp(prop, "Appearance"))
        return sd_bus_message_append(reply, "q", 0x03c1);
    if (!strcmp(prop, "Discoverable"))
        return sd_bus_message_append(reply, "b", app->pair_only);
    return sd_bus_message_append(reply, "q", app->pair_only ? PAIR_SECONDS : 0);
}

static int advertisement_release(sd_bus_message *message, void *data, sd_bus_error *error)
{
    (void)error;
    struct app *app = data;
    if (!from_bluez(app, message))
        return denied(message);
    app->stopping = true;
    return sd_bus_reply_method_return(message, "");
}

#define ADV_PROP(n, t) SD_BUS_PROPERTY(n, t, advertisement_property, 0, SD_BUS_VTABLE_PROPERTY_CONST)
static const sd_bus_vtable advertisement[] = {
    SD_BUS_VTABLE_START(0), ADV_PROP("Type", "s"), ADV_PROP("ServiceUUIDs", "as"),
    ADV_PROP("LocalName", "s"), ADV_PROP("Appearance", "q"), ADV_PROP("Discoverable", "b"),
    ADV_PROP("Timeout", "q"), METHOD("Release", "", "", advertisement_release), SD_BUS_VTABLE_END
};

static int owner_changed(sd_bus_message *message, void *data, sd_bus_error *error)
{
    (void)error;
    struct app *app = data;
    const char *name, *old_owner, *new_owner;
    int r = sd_bus_message_read(message, "sss", &name, &old_owner, &new_owner);
    if (r > 0 && !strcmp(name, BLUEZ) && strcmp(app->bluez_owner, new_owner))
        app->stopping = app->failed = true;
    return r;
}

static int advertisement_registered(sd_bus_message *message, void *data, sd_bus_error *error)
{
    (void)error;
    struct app *app = data;
    const sd_bus_error *e = sd_bus_message_get_error(message);
    if (e) {
        fprintf(stderr, "RegisterAdvertisement: %s\n", e->message);
        app->stopping = app->failed = true;
    } else {
        if (app->managed && (publish_status(app) < 0 || sd_notify(0, "READY=1") <= 0)) {
            fputs("Could not report readiness to systemd.\n", stderr);
            app->stopping = app->failed = true;
            return 1;
        }
        app->ready = true;
        puts(app->pair_only ? "W202DS HID advertising for pairing; input is off."
                            : "W202DS HID advertising for the configured peer.");
        fflush(stdout);
    }
    return 1;
}

static int application_registered(sd_bus_message *message, void *data, sd_bus_error *error)
{
    (void)error;
    struct app *app = data;
    const sd_bus_error *e = sd_bus_message_get_error(message);
    if (e) {
        fprintf(stderr, "RegisterApplication: %s\n", e->message);
        app->stopping = app->failed = true;
    } else {
        int r = sd_bus_call_method_async(app->bus, NULL, app->bluez_owner, app->adapter,
            BLUEZ ".LEAdvertisingManager1", "RegisterAdvertisement", advertisement_registered,
            app, "oa{sv}", ADVERTISEMENT, 0);
        if (r < 0) {
            fprintf(stderr, "RegisterAdvertisement: %s\n", strerror(-r));
            app->stopping = app->failed = true;
        }
    }
    return 1;
}

static bool wants_source(const struct app *app, bool is_pad)
{
    return app->ready && !app->pair_only && !app->suspended &&
        app->channels[is_pad ? POINTER : KEYBOARD].fd >= 0;
}

static int loop(struct app *app)
{
    uint64_t retry = 0, deadline = now_ms() + PAIR_SECONDS * 1000;
    bool published_kb = false, published_pad = false;
    while (!stop_signal && !app->stopping) {
        int r;
        while ((r = sd_bus_process(app->bus, NULL)) > 0 && !stop_signal && !app->stopping)
            ;
        if (r < 0)
            return r;
        uint64_t now = now_ms();
        if (stop_signal || app->stopping || (app->pair_only && now >= deadline))
            break;
        if (app->channels[KEYBOARD].fd < 0 && app->channels[POINTER].fd < 0)
            app->suspended = false;
        bool kb = wants_source(app, false), pad = wants_source(app, true);
        if (!kb && app->kb.fd >= 0)
            release_source(app, false);
        if (!pad && app->pad.fd >= 0)
            release_source(app, true);
        if (now >= retry && ((kb && app->kb.fd < 0) || (pad && app->pad.fd < 0))) {
            find_inputs(app, kb && app->kb.fd < 0, pad && app->pad.fd < 0);
            retry = now + 500;
        }
        bool grabbed_kb = app->kb.fd >= 0, grabbed_pad = app->pad.fd >= 0;
        if (app->managed && app->ready && (published_kb != grabbed_kb || published_pad != grabbed_pad)) {
            if ((r = publish_status(app)) < 0)
                return r;
            published_kb = grabbed_kb;
            published_pad = grabbed_pad;
        }

        struct pollfd fds[3 + REPORT_COUNT] = {
            { .fd = sd_bus_get_fd(app->bus), .events = sd_bus_get_events(app->bus) },
            { .fd = app->kb.fd, .events = POLLIN },
            { .fd = app->pad.fd, .events = POLLIN },
        };
        for (int i = 0; i < REPORT_COUNT; ++i)
            fds[3 + i] = (struct pollfd){ .fd = app->channels[i].fd,
                .events = app->channels[i].count ? POLLOUT : 0 };
        if (poll(fds, 3 + REPORT_COUNT, 250) < 0) {
            if (errno == EINTR)
                continue;
            return -errno;
        }
        for (int i = 0; i < REPORT_COUNT; ++i) {
            if (fds[3 + i].revents & (POLLHUP | POLLERR | POLLNVAL))
                close_channel(&app->channels[i]);
            else if (fds[3 + i].revents & POLLOUT)
                flush(app, i);
        }
        for (int i = 1; i <= 2; ++i) {
            if (fds[i].fd < 0)
                continue;
            if (!wants_source(app, i == 2) || (fds[i].revents & (POLLHUP | POLLERR | POLLNVAL)))
                release_source(app, i == 2);
            else if (fds[i].revents & POLLIN)
                read_input(app, i == 2);
        }
    }
    return app->failed ? -EIO : 0;
}

static int start(struct app *app)
{
    sd_bus_creds *creds = NULL;
    int r = sd_bus_open_system(&app->bus);
    if (r < 0)
        return r;
    if ((r = sd_bus_get_name_creds(app->bus, BLUEZ, SD_BUS_CREDS_UNIQUE_NAME, &creds)) < 0 ||
        (r = sd_bus_creds_get_unique_name(creds, &app->bluez_owner)) < 0)
        goto done;
    sd_bus_set_method_call_timeout(app->bus, 2000000);

    int powered = 0;
    r = sd_bus_get_property_trivial(app->bus, app->bluez_owner, app->adapter, BLUEZ ".Adapter1",
                                    "Powered", NULL, 'b', &powered);
    if (r < 0 || !powered) {
        fprintf(stderr, "%s is unavailable or powered off.\n", app->adapter);
        r = -ENODEV;
        goto done;
    }
    if (app->peer) {
        char peer_path[80];
        snprintf(peer_path, sizeof(peer_path), "%s/dev_%s", app->adapter, app->peer);
        for (char *c = peer_path + strlen(app->adapter) + 5; *c; ++c)
            *c = *c == ':' ? '_' : (char)toupper((unsigned char)*c);
        if (!bonded_peer(app, peer_path)) {
            fputs("The configured Bluetooth receiver is not bonded.\n", stderr);
            r = -ENODEV;
            goto done;
        }
    }

    static const uint8_t info[] = { 0x11, 0x01, 0, 0x02 };
    static const uint8_t keyboard[] = { 1, 1 }, mouse[] = { 2, 1 },
                         consumer[] = { 3, 1 }, led[] = { 1, 2 };
    /* USB vendor ID source; the vendor and product match the attached ZTE keyboard. */
    static const uint8_t pnp[] = { 2, 0xd2, 0x19, 0x87, 0x19, 1, 0 };
    struct attribute attrs[] = {
        { .path=HID, .uuid=HID_UUID, .type=SERVICE },
        { .path=HID "/info", .uuid=UUID("2a4a"), .value=info, .size=sizeof(info) },
        { .path=HID "/map", .uuid=UUID("2a4b"), .value=report_map, .size=report_map_size },
        { .path=HID "/control", .uuid=UUID("2a4c"), .type=CONTROL },
        { .path=KBD, .uuid=UUID("2a4d"), .type=INPUT, .report=KEYBOARD },
        { .path=MOUSE, .uuid=UUID("2a4d"), .type=INPUT, .report=POINTER },
        { .path=MEDIA, .uuid=UUID("2a4d"), .type=INPUT, .report=CONSUMER },
        { .path=LED, .uuid=UUID("2a4d"), .type=OUTPUT, .size=1 },
        { .path=KBD "/ref", .uuid=UUID("2908"), .characteristic=KBD, .value=keyboard, .size=2 },
        { .path=MOUSE "/ref", .uuid=UUID("2908"), .characteristic=MOUSE, .value=mouse, .size=2 },
        { .path=MEDIA "/ref", .uuid=UUID("2908"), .characteristic=MEDIA, .value=consumer, .size=2 },
        { .path=LED "/ref", .uuid=UUID("2908"), .characteristic=LED, .value=led, .size=2 },
        { .path=BATTERY, .uuid=UUID("180f"), .type=SERVICE },
        { .path=BATTERY "/level", .uuid=UUID("2a19"), .service=BATTERY, .type=BATTERY_LEVEL, .size=1 },
        { .path=DEVICE_INFO, .uuid=UUID("180a"), .type=SERVICE },
        { .path=DEVICE_INFO "/pnp", .uuid=UUID("2a50"), .service=DEVICE_INFO, .value=pnp, .size=sizeof(pnp) },
    };
    if ((r = sd_bus_add_object_manager(app->bus, NULL, APP)) < 0 ||
        (r = sd_bus_add_object_vtable(app->bus, NULL, ADVERTISEMENT, ADV, advertisement, app)) < 0)
        goto done;
    for (size_t i = 0; i < sizeof(attrs) / sizeof(attrs[0]); ++i) {
        struct attribute *a = &attrs[i];
        a->app = app;
        const char *iface = a->type == SERVICE ? GATT "Service1" :
            a->characteristic ? GATT "Descriptor1" : GATT "Characteristic1";
        const sd_bus_vtable *vtable = a->type == SERVICE ? service : a->characteristic ? descriptor :
            a->type == INPUT ? input : a->type == OUTPUT ? output : a->type == CONTROL ? writable : readable;
        if ((r = sd_bus_add_object_vtable(app->bus, NULL, a->path, iface, vtable, a)) < 0)
            goto done;
    }
    r = sd_bus_add_match(app->bus, NULL, "type='signal',sender='org.freedesktop.DBus',"
        "interface='org.freedesktop.DBus',member='NameOwnerChanged',arg0='org.bluez'", owner_changed, app);
    if (r < 0)
        goto done;
    r = sd_bus_call_method_async(app->bus, NULL, app->bluez_owner, app->adapter,
        GATT "Manager1", "RegisterApplication", application_registered, app, "oa{sv}", APP, 0);
    if (r >= 0)
        r = loop(app);
    release_source(app, false);
    release_source(app, true);

done:
    /* Removing the D-Bus owner removes the GATT application and advertisement. */
    app->bus = sd_bus_flush_close_unref(app->bus);
    sd_bus_creds_unref(creds);
    return r;
}

static bool mac_address(const char *text)
{
    if (strlen(text) != 17)
        return false;
    for (int i = 0; i < 17; ++i)
        if (i % 3 == 2 ? text[i] != ':' : !strchr("0123456789abcdefABCDEF", text[i]))
            return false;
    return true;
}

int main(int argc, char **argv)
{
    struct app app = { .kb.fd = -1, .pad.fd = -1 };
    for (int i = 0; i < REPORT_COUNT; ++i)
        app.channels[i].fd = -1;
    const char *adapter = "hci0";
    for (int i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--pair"))
            app.pair_only = true;
        else if (!strcmp(argv[i], "--managed"))
            app.managed = true;
        else if (!strcmp(argv[i], "--peer") && i + 1 < argc)
            app.peer = argv[++i];
        else if (!strcmp(argv[i], "--adapter") && i + 1 < argc)
            adapter = argv[++i];
        else
            goto usage;
    }
    if (app.pair_only == !!app.peer || (app.managed && app.pair_only) ||
        (app.peer && !mac_address(app.peer)) ||
        strncmp(adapter, "hci", 3) || strlen(adapter) < 4 || strlen(adapter) > 10 ||
        adapter[3 + strspn(adapter + 3, "0123456789")])
        goto usage;
    snprintf(app.adapter, sizeof(app.adapter), "/org/bluez/%s", adapter);

    struct sigaction action = { .sa_handler = handle_signal };
    sigemptyset(&action.sa_mask);
    sigaction(SIGINT, &action, NULL);
    sigaction(SIGTERM, &action, NULL);
    int r = start(&app);
    for (int i = 0; i < REPORT_COUNT; ++i)
        close_channel(&app.channels[i]);
    if (r < 0)
        fprintf(stderr, "w202-bluetooth-hid: %s\n", strerror(-r));
    return r < 0;

usage:
    fprintf(stderr, "Usage: %s [--adapter hci0] (--pair | --peer XX:XX:XX:XX:XX:XX)\n", argv[0]);
    return 2;
}
