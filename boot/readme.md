# 启动交接

[`initramfs/init`](../initramfs/init) 读取 DT `/chosen/pj4edk2,root-partuuid`，值为 36 字节 GPT PARTUUID 加 NUL。用内核直接启动时也可以用命令行 `root=` 选择根分区。

initramfs 挂载 ext4，并核对根系统记录的内核版本、Image 校验值和模块目录，再切换到根系统。

W202DS 可用 [`scripts/boot_bundle.py`](../scripts/boot_bundle.py) 从匹配的 Image、initramfs、DTB 和实际 PARTUUID 生成 ESP 载荷。LinuxBoot EFI 由板级启动工程提供；载荷组装不分区、不刷机。
