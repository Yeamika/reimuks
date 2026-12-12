#!/usr/bin/env python3
"""Build the selected board targets or assemble a recipe."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT/'scripts'))

from boards import boards, targets as board_targets
from distributions import DEFAULT, distributions, load_distribution, resolve_profile
from output_paths import boot_layout, distribution_layout, kernel_layout, resolve_paths, temporary_environment

BUILTIN = ('kernel', 'userspace', 'kernel-runtime', 'uefi', 'efi', 'esp', 'initramfs')


def selected_paths(args, board):
    return resolve_paths(board, work=args.build_root, packages=args.package_root,
                         user_inputs=args.user_input_root, device_inputs=args.device_input_root)


def start_build(paths, distribution=None):
    environment = temporary_environment(paths.work, paths.environment(distribution))
    os.environ.clear()
    os.environ.update(environment)


def run(script, *args, cwd=ROOT):
    subprocess.run([sys.executable, '-B', str(script), *map(str, args)], check=True, cwd=cwd)


def run_shared(name, *args):
    run(ROOT/'scripts'/name, *args)


def assemble(p, args, registry):
    from compose_target import assemble as compose, identifier, recipe

    config = args.compose_config
    if args.preset:
        if not args.board:
            p.error('--preset requires --board')
        config = registry[args.board][0]/'targets'/f'{identifier(args.preset, "preset")}.json'
    target = recipe(config)
    if args.board and target.get('board', args.board) != args.board:
        p.error('Recipe board differs from --board')
    board = args.board or target.get('board')
    if board and board not in registry:
        p.error(f'Unknown board in recipe: {board}')
    if board and target['architecture'] != registry[board][1]['architecture']:
        p.error('Recipe architecture differs from selected board')
    kind = 'rootfs' if 'rootfs' in target else 'compose'
    if args.clean and (kind != 'rootfs' or not args.preset or args.output):
        p.error('--clean requires a rootfs preset with its default output')
    if args.device_input_root and kind != 'rootfs':
        p.error('--device-input-root applies only to a rootfs recipe')
    if any((args.distribution, args.profile, args.esp_tree, args.esp_size_mib is not None,
            args.esp_tools, args.source_cache, args.boot_inputs, args.build_config,
            args.kernel_profile)):
        p.error('Use the recipe and overlay options to assemble a recipe')

    paths = selected_paths(args, board)
    output = args.output
    if kind == 'rootfs':
        if not board:
            p.error('A rootfs recipe must select a board')
        output = output or paths.work/'artifacts/targets'/f'{target["id"]}-rootfs.tar.gz'
    elif args.preset:
        output = output or paths.work/'artifacts/targets'/f'{target["id"]}.tar'
    elif not (output or args.plan):
        p.error('--compose-config requires --output for a layer archive or use --plan')

    options = dict(board=board, plan=args.plan, app_overlays=args.app_overlay or (),
                   user_overlays=args.user_overlay or (), user_input_root=paths.user_inputs)
    if not args.plan:
        start_build(paths, target.get('distribution'))
    if kind == 'rootfs':
        from rootfs_target import assemble as rootfs
        result = rootfs(config, paths.packages, output, build_root=paths.work,
                        device_input_root=paths.device_inputs, clean=args.clean, **options)
    else:
        result = compose(config, paths.packages, output, **options)
    if args.plan:
        result.update(build_root=str(paths.work), package_root=str(paths.packages))
    return result


def userspace_profiles(p, args, config):
    distro = load_distribution(args.distribution or DEFAULT)
    if distro['architecture'] != config['architecture']:
        p.error('Distribution architecture differs from selected board')
    profiles = args.profile or ['desktop/server']
    for profile in profiles:
        if profile not in config.get('profiles', []):
            p.error(f'Unsupported userspace profile for {args.board}: {profile}')
        resolve_profile(profile, distro)
    return distro, tuple(dict.fromkeys(p.removeprefix('desktop/') for p in profiles))


def build_initramfs(p, args, config):
    import build
    import pack
    import verify

    board = args.board
    build.select_board(board)
    build.select_distribution(DEFAULT)
    manifest = build.kernel_directory()/'manifest.json'
    if not manifest.is_file():
        p.error('Import matching kernel/modules with scripts/pack.py import-kernel first')
    pack.kernel_identity(manifest)
    run_shared('build.py', 'tools', '--distribution', DEFAULT)
    run_shared('runtime_tools.py', '--board', board, '--distribution', DEFAULT)
    pack.initramfs(config.get('initramfs_early_modules', []))
    output = build.artifact_directory()
    image = output/'initramfs-arm64.cpio.lz4'
    result = {'initramfs': verify.verify_initramfs(image)}
    (output/f'{board}-selected-verification.json').write_text(json.dumps(result, indent=2)+'\n')
    (output/'SHA256SUMS').write_text(f'{result["initramfs"]["sha256"]}  {image.name}\n')
    return result


def build(p, args, registry):
    if not args.board or not args.target:
        p.error('Select a board and target, or use --preset with --board')
    if any((args.app_overlay, args.user_overlay, args.user_input_root, args.device_input_root,
            args.package_root, args.clean)):
        p.error('Layer and private input options require a preset or recipe')

    directory, config = registry[args.board]
    providers = board_targets(directory, config)
    if providers.keys() & {'rootfs', 'compose'}:
        p.error('rootfs and compose are reserved for recipes')
    requested = tuple(dict.fromkeys(args.target))
    native = set(requested) - providers.keys()
    if native & {'rootfs', 'compose'}:
        p.error('Select --preset NAME or --compose-config FILE for rootfs or compose')
    unknown = native - set(BUILTIN)
    if unknown:
        p.error(f'{args.board} has no target: {", ".join(sorted(unknown))}')
    supported = config.get('supported_targets', [])
    if native - set(supported):
        p.error(f'{args.board} does not support: {", ".join(sorted(native-set(supported)))}')
    if config['architecture'] != 'arm64' and native - {'esp'}:
        p.error(f'{args.board} must declare board builders for targets outside the ARM64 backend')

    boot = native & {'efi', 'uefi'}
    if not boot and (args.output or args.source_cache):
        p.error('--output and --source-cache require an EFI/UEFI target or recipe')
    if args.boot_inputs and not boot:
        p.error('--boot-inputs requires an EFI/UEFI target')
    if args.boot_inputs and not args.boot_inputs.is_file():
        p.error('--boot-inputs must name an existing JSON file')
    if args.distribution or args.profile:
        if 'userspace' not in native:
            p.error('--distribution and --profile apply only to --target userspace')
    if args.kernel_profile and 'kernel' not in native:
        p.error('--kernel-profile applies only to the ARM64 kernel target')
    if args.build_config and 'userspace' not in native and not (set(requested) & providers.keys()):
        p.error('--build-config requires userspace or a board declared target')
    if args.build_config and not args.build_config.is_file():
        p.error('--build-config must name an existing configuration file')
    if 'esp' in native:
        if not args.esp_tree or args.esp_size_mib is None:
            p.error('--target esp requires --esp-tree and --esp-size-mib')
        if not args.esp_tree.is_dir() or not 32 <= args.esp_size_mib <= 2048*1024:
            p.error('ESP tree must exist and capacity must be between 32 MiB and 2 TiB')
    elif any(v is not None for v in (args.esp_tree, args.esp_size_mib, args.esp_tools)):
        p.error('--esp-* options require --target esp')

    distribution, profiles = userspace_profiles(p, args, config) if 'userspace' in native else (None, ())
    paths = selected_paths(args, args.board)
    if boot:
        boot_work, boot_output, source_cache = boot_layout(
            paths.work, output=args.output, source_cache=args.source_cache)
    profile = args.kernel_profile or 'desktop'
    if 'kernel' in native:
        kernel_work, kernel_export = kernel_layout(paths.work, profile)
    # Standard stages have a dependency order; board stages run in request order.
    ordered = [name for name in BUILTIN if name in native]
    ordered.extend(name for name in requested if name in providers)
    if args.plan:
        plan = {'board': args.board, 'architecture': config['architecture'], 'targets': ordered,
                'profiles': list(profiles) or None, 'shared_build': str(paths.shared),
                'build_root': str(paths.work)}
        if boot:
            plan.update(boot_work=str(boot_work), boot_output=str(boot_output),
                        source_cache=str(source_cache))
            if args.boot_inputs:
                plan['boot_inputs'] = str(args.boot_inputs.resolve())
        if distribution:
            plan['distribution_build'] = str(distribution_layout(
                paths.shared, distribution['id'], distribution['architecture']))
        if 'kernel' in native:
            plan.update(kernel_work=str(kernel_work), kernel_export=str(kernel_export))
        if 'esp' in native:
            plan.update(esp_tree=str(args.esp_tree.resolve()), esp_size_mib=args.esp_size_mib)
        if providers:
            plan['board_builders'] = {name: str(providers[name]) for name in requested if name in providers}
        return plan

    start_build(paths, distribution['id'] if distribution else None)
    result = None
    for name in ordered:
        if name in providers:
            options = ['--target', name, '--build-root', paths.work, '--jobs', args.jobs]
            if args.build_config:
                options += ['--config', args.build_config.resolve()]
            run(providers[name], *options, cwd=directory)
        elif name == 'kernel':
            run_shared('kernel.py', '--board', args.board, '--profile', profile, '--jobs', args.jobs)
        elif name == 'kernel-runtime':
            run_shared('pack.py', 'kernel-runtime', '--board', args.board)
        elif name == 'userspace':
            for profile in profiles:
                options = ['--board', args.board, '--profile', profile]
                if args.build_config:
                    options += ['--config', args.build_config.resolve()]
                run_shared('overlay-build.py', *options)
        elif name in boot:
            stage = 'all' if len(boot) == 2 else name
            options = ['build', '--board', args.board, '--stage', stage,
                       '--build-root', paths.work, '--output', boot_output,
                       '--source-cache', source_cache, '--jobs', args.jobs]
            if args.boot_inputs:
                options += ['--inputs', args.boot_inputs.resolve()]
            run_shared('boot.py', *options)
            boot.clear()
        elif name == 'esp':
            options = ['--tree', args.esp_tree.resolve(), '--size-mib', args.esp_size_mib,
                       '--output', paths.work/'artifacts/esp.img']
            if args.esp_tools:
                options += ['--tools', args.esp_tools.resolve()]
            run_shared('esp.py', *options)
        elif name == 'initramfs':
            result = build_initramfs(p, args, config)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    try:
        registry = boards()
    except (OSError, ValueError) as error:
        p.error(str(error))
    p.add_argument('--list-boards', action='store_true')
    p.add_argument('--list-distributions', action='store_true')
    p.add_argument('--board', choices=sorted(registry))
    selector = p.add_mutually_exclusive_group()
    selector.add_argument('--target', nargs='+', metavar='TARGET',
                          help='board stages: '+', '.join(BUILTIN)+'; board.json can declare more')
    selector.add_argument('--preset', metavar='NAME', help='recipe in devices/BOARD/targets')
    selector.add_argument('--compose-config', type=Path, help='explicit layer or rootfs recipe')
    p.add_argument('--clean', action='store_true', help='replace a rootfs preset at its default output')
    p.add_argument('--distribution', choices=sorted(distributions()), help='userspace distribution')
    p.add_argument('--profile', nargs='+', help='userspace profiles')
    p.add_argument('--output', type=Path, help='EFI/UEFI artifact directory or recipe archive')
    p.add_argument('--build-root', type=Path, help='board work and artifacts, default: <shared>/boards/BOARD')
    p.add_argument('--package-root', type=Path, help='published layer pool, default: <shared>/packages')
    p.add_argument('--device-input-root', type=Path, help='private input directory for this device')
    p.add_argument('--user-input-root', type=Path, help='directory containing named private user inputs')
    p.add_argument('--source-cache', type=Path, help='EFI/UEFI source cache')
    p.add_argument('--app-overlay', action='append', metavar='GROUP')
    p.add_argument('--user-overlay', action='append', metavar='LAYER')
    p.add_argument('--esp-tree', type=Path, help='explicit ESP file tree')
    p.add_argument('--esp-size-mib', type=int)
    p.add_argument('--esp-tools', type=Path)
    p.add_argument('--jobs', type=int, default=4)
    p.add_argument('--boot-inputs', type=Path, help='board EFI/UEFI build inputs')
    p.add_argument('--kernel-profile', help='ARM64 kernel configuration, default: desktop')
    p.add_argument('--build-config', type=Path, help='userspace or board builder configuration')
    p.add_argument('--plan', action='store_true', help='show selected inputs and stages without building')
    args = p.parse_args()
    if args.list_distributions:
        for name in distributions():
            distro = load_distribution(name)
            print(f'{name}: {distro["name"]}; {distro["architecture"]}; {", ".join(distro["profiles"])}')
        return
    if args.list_boards:
        for name, (_, config) in registry.items():
            print(f'{name}: {config["architecture"]}; {", ".join(config.get("profiles", []))}')
        return
    if args.jobs < 1:
        p.error('--jobs must be positive')
    try:
        operation = assemble if (args.preset or args.compose_config) else build
        result = operation(p, args, registry)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        p.exit(1, f'{p.prog}: {error}\n')
    if result is not None:
        print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
