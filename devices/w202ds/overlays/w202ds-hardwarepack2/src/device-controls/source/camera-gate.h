/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef W202_CAMERA_GATE_H
#define W202_CAMERA_GATE_H

#include <fcntl.h>
#include <unistd.h>

#define CAMERA_PARAMETERS "/sys/module/w202_camera_probe/parameters/"
#define CAMERA_HELPER "/usr/libexec/w202-camera-control"

static const char *const camera_gate_path[] = {
    CAMERA_PARAMETERS "front_enabled",
    CAMERA_PARAMETERS "rear_enabled",
};

static int camera_gate_state(unsigned int index)
{
    int fd = open(camera_gate_path[index], O_RDONLY | O_CLOEXEC);
    char value;
    if (fd < 0)
        return -1;
    ssize_t size = read(fd, &value, 1);
    close(fd);
    return size == 1 && value == 'Y' ? 1 : size == 1 && value == 'N' ? 0 : -1;
}

#endif
