# REIMUKS

为 W202DS 与小米 MIX 2S 组合可复用的内核、Debian、板级和桌面层包。

在仓库根目录使用 Python 3.11+：

```sh
python3 reimuks.py --board w202ds --preset debian-niri --plan
```

`--plan` 列出选中的目标、输入和路径。板级构建显式传 `--board`；用 `--target` 运行板级阶段，或者用 `--preset` / `--compose-config` 组装配方。预设放在 `devices/<board>/targets/`。

| 板子 (`--board`) | 预设 (`--preset`) | 产物 |
| --- | --- | --- |
| [W202DS](devices/w202ds/) `w202ds` | `debian-server`、`debian-kde` | 层包归档 `.tar` |
| W202DS `w202ds` | `debian-niri`、`debian-kde-remote` | 完整 rootfs `.tar.gz` |
| [小米 MIX 2S](devices/polaris/) `polaris` | `debian-server` | 层包归档 `.tar` |

- `--app-overlay` 叠加 `remote`、`tui-app-basic` 或 `gui-test`，可重复指定。
- `--user-overlay` 叠加 `passkey`、`kde-theme` 或 `rexeterm`，可重复指定。用 `--user-overlay ID=PATH` 选择输入，也可以直接传已打包的 `package.json` 路径。
- `--clean` 替换默认路径下同名的 rootfs 预设成品，保留共享层包和下载缓存。

共享目录默认是仓库里的 `build/`，可用 `REIMUKS_SHARED_BUILD_ROOT` 改。层包从共享目录的 `packages/` 读取；每块板的构建目录为 `boards/<board>/`，配方成品在其 `artifacts/targets/` 下。设备私有输入默认从共享目录的 `device-inputs/<board>/` 读取，也可以用 `--device-input-root` 指定。

内核构建和导出目录是 `kernel-build/<profile>` 与 `kernel-export/<profile>`。EFI/UEFI 的工作区、成品和源码缓存是 `boot/work`、`artifacts/boot` 和 `boot-sources`。`--build-root` 一起调整这些板级路径，启动成品和缓存也可通过 `--output` 和 `--source-cache` 单独指定。启动配置用 `--boot-inputs` 传入。

更多参数见 `python3 reimuks.py --help`；添加板级构建目标、层包及私有输入见[分层说明](ARCHITECTURE.md)。
