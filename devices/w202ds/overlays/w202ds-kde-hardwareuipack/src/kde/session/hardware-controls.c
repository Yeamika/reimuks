/* SPDX-License-Identifier: GPL-2.0-only */
#include "session.h"
#include "signals.h"
#include "../rotation/bus-name.h"

static char *read_rotation_status(void)
{
    sd_bus *bus = NULL;
    sd_bus_message *reply = NULL;
    const char *status = NULL;
    char *result = NULL;

    /* If the KDE session service is unavailable, leave rotation unknown. */
    if (sd_bus_open_user(&bus) >= 0 &&
        sd_bus_set_method_call_timeout(bus, 1500000) >= 0 &&
        sd_bus_call_method(bus, W202_ROTATION_SERVICE, W202_ROTATION_PATH,
                           W202_ROTATION_SERVICE, W202_ROTATION_GET_STATUS,
                           NULL, &reply, "") >= 0 &&
        sd_bus_message_read(reply, "s", &status) > 0)
        result = strdup(status);

    sd_bus_message_unref(reply);
    sd_bus_unref(bus);
    return result;
}

int main(int argc, char **argv)
{
    if (argc != 2) return json_error("Expected one action");
    const char *action = argv[1];
    const bool tablet_action = !strcmp(action, "tablet-on") || !strcmp(action, "tablet-off");
    const bool rotation_action = !strcmp(action, "rotation-on") || !strcmp(action, "rotation-off");
    char *rotation = NULL;

    if (!strcmp(action, "keyboard-on") || !strcmp(action, "keyboard-off")) {
        bool on = !strcmp(action, "keyboard-on");
        if (bus_bool(true, "org.kde.KWin", "/VirtualKeyboard", "org.kde.kwin.VirtualKeyboard", "available") != 1)
            return json_error("Virtual keyboard unavailable");
        if (bus_set(true, "org.kde.KWin", "/VirtualKeyboard", "org.kde.kwin.VirtualKeyboard", "enabled", on))
            return json_error("Cannot set virtual keyboard state");
        action = "status";
    }
    if (tablet_action || rotation_action) {
        char *args[] = {tablet_action ? "/usr/libexec/w202-tablet-mode" : "/usr/bin/w202-rotation",
                        (char *)strrchr(action, '-') + 1, NULL};
        /* A rotation write already returns its verified state. */
        if (run_command(args, 15, rotation_action ? &rotation : NULL)) {
            free(rotation);
            return json_error("Session request failed");
        }
        action = "status";
    }
    char *shared = session_device_request(action);
    if (!shared) {
        free(rotation);
        return json_error("Device request failed");
    }
    if (!rotation) rotation = read_rotation_status();
    struct json detail = {0};
    int enabled = -1, tablet = -1;
    if (rotation && jparse(&detail, rotation)) {
        enabled = jbool(&detail, jget(&detail, 0, "enabled"));
        tablet = jbool(&detail, jget(&detail, 0, "tablet_mode"));
    }
    int keyboard_available = bus_bool(true, "org.kde.KWin", "/VirtualKeyboard", "org.kde.kwin.VirtualKeyboard", "available");
    int keyboard = keyboard_available == 1 ?
        bus_bool(true, "org.kde.KWin", "/VirtualKeyboard", "org.kde.kwin.VirtualKeyboard", "enabled") : -1;
    int result = session_status(shared, enabled, tablet, keyboard, rotation);
    free(detail.v);
    free(shared);
    free(rotation);
    return result;
}
