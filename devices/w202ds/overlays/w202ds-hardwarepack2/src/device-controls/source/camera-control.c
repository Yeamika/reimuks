/* SPDX-License-Identifier: GPL-2.0-only */
#include "native.h"
#include "camera-gate.h"

#define CAMERA_CONFIG "/etc/modprobe.d/90-w202-camera-privacy.conf"

static bool set_gate(unsigned int index, bool enabled)
{
    int fd = open(camera_gate_path[index], O_WRONLY | O_CLOEXEC);
    if (fd < 0)
        return false;
    bool ok = write(fd, enabled ? "1\n" : "0\n", 2) == 2;
    close(fd);
    return ok && camera_gate_state(index) == enabled;
}

static int apply_camera_gate(unsigned int slot, bool enabled)
{
    int states[] = {camera_gate_state(0), camera_gate_state(1)};
    if (states[0] < 0 || states[1] < 0)
        return json_error("Camera controls unavailable");

    char temporary[] = "/etc/modprobe.d/.w202-camera-privacy.XXXXXX";
    int fd = mkostemp(temporary, O_CLOEXEC);
    if (fd < 0)
        return json_error("Cannot save camera settings");
    bool saved = fchmod(fd, 0644) == 0 &&
                 dprintf(fd, "options w202_camera_probe front_enabled=%d rear_enabled=%d\n",
                         slot == 0 ? enabled : states[0],
                         slot == 1 ? enabled : states[1]) > 0 &&
                 fsync(fd) == 0;
    if (close(fd))
        saved = false;
    if (!saved || !set_gate(slot, enabled)) {
        unlink(temporary);
        return json_error(saved ? "Cannot set camera switch" : "Cannot save camera settings");
    }
    if (rename(temporary, CAMERA_CONFIG)) {
        set_gate(slot, states[slot]);
        unlink(temporary);
        return json_error("Cannot save camera settings");
    }
    puts("{\"ok\":true}");
    return 0;
}

int main(int argc, char **argv)
{
    static const char *const actions[] = {
        "camera-front-off", "camera-front-on", "camera-rear-off", "camera-rear-on",
    };

    if (argc != 2 || geteuid() != 0)
        return json_error("Expected one camera action as root");
    for (unsigned int i = 0; i < sizeof(actions) / sizeof(*actions); i++) {
        if (strcmp(argv[1], actions[i]))
            continue;
        int lock = open("/run/w202-camera-control.lock",
                        O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
        if (lock < 0)
            return json_error("Camera controls unavailable");
        int result = flock(lock, LOCK_EX) ? json_error("Camera controls busy") :
                     apply_camera_gate(i / 2, i % 2);
        close(lock);
        return result;
    }
    return json_error("Invalid camera action");
}
