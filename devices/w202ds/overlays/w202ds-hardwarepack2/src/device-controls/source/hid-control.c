/* SPDX-License-Identifier: GPL-2.0-only */
#include "native.h"

int main(int argc, char **argv)
{
    if (argc != 2 || (strcmp(argv[1], "start") && strcmp(argv[1], "stop")))
        return json_error("Expected start or stop");
    if (!native_root())
        return json_error("Administrator authorization is required");

    char *args[] = {"/usr/bin/systemctl", argv[1], "w202-bluetooth-hid.service", NULL};
    if (run_command(args, 18, NULL))
        return json_error(!strcmp(argv[1], "start") ?
            "打开 HID 失败。请打开蓝牙，并在 /etc/default/w202-bluetooth-hid 中将 PEER 设为已配对的接收设备。" :
            "无法关闭 Bluetooth HID");
    return 0;
}
