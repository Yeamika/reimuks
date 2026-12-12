#!/usr/bin/env python3
"""Build a board's kernel/modules through its own public build entry."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from boards import boards
from output_paths import build_root, kernel_layout, shared_root, temporary_environment

ROOT = Path(__file__).resolve().parents[1]


def tool_environment(work):
    cache = shared_root()
    env = temporary_environment(work)
    compiler = cache / 'compiler'
    host = cache / 'tools/host'
    wrapped = cache / 'boot-tools/bin'
    if (wrapped/'cc').is_file() and (cache/'boot-tools/cross-runtime/cc1').is_file():
        # Prepared wrappers load cached tools with their own runtime. Keep the
        # raw Debian bin/lib trees out of native apt, dpkg and compiler calls:
        # the build host can have an older libc than the cached toolchain.
        env['PATH'] = str(wrapped) + os.pathsep + env.get('PATH', '')
        env.pop('LD_LIBRARY_PATH', None)
        env['HOSTCC'] = str(wrapped/'cc')
        env['HOSTCXX'] = str(wrapped/'c++')
        return env
    bins = [host / 'bin', host / 'usr/bin', host / 'sbin',
            cache / 'boot-tools/bin', cache / 'tools/native/bin', compiler / 'root/usr/bin']
    env['PATH'] = os.pathsep.join(str(p) for p in bins if p.is_dir()) + os.pathsep + env.get('PATH', '')
    libraries = [compiler / 'runtime', host / 'lib/x86_64-linux-gnu', host / 'usr/lib/x86_64-linux-gnu']
    env['LD_LIBRARY_PATH'] = os.pathsep.join(str(p) for p in libraries if p.is_dir())
    gccs = [p for p in (compiler / 'root/usr/bin').glob('x86_64-linux-gnu-gcc-*')
            if p.name.rsplit('-', 1)[-1].isdigit()]
    if gccs:
        gcc = sorted(gccs)[-1]
        version = gcc.name.rsplit('-', 1)[-1]
        prefix = compiler / 'root'
        env['HOSTCC'] = f'{gcc} --sysroot={prefix} -B{prefix}/usr/bin/ -B{prefix}/usr/lib/gcc/x86_64-linux-gnu/{version}/'
    if host.is_dir():
        env['HOSTCFLAGS'] = f'-O2 -I{host}/usr/include -I{host}/usr/include/x86_64-linux-gnu'
        env['HOSTLDFLAGS'] = f'-L{host}/usr/lib/x86_64-linux-gnu'
        env['BISON_PKGDATADIR'] = str(host / 'usr/share/bison')
        env['M4'] = str(host / 'usr/bin/m4')
    perl_paths = [p for p in (compiler / 'root/usr/lib').glob('*/perl-base') if p.is_dir()]
    if perl_paths:
        env['PERL5LIB'] = os.pathsep.join(map(str, perl_paths))
    return env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    registry = boards()
    parser.add_argument('--board', choices=registry, required=True)
    parser.add_argument('--profile', default='desktop')
    parser.add_argument('--jobs', type=int, default=4)
    args = parser.parse_args()
    board, config = registry[args.board]
    if args.jobs < 1:
        parser.error('--jobs must be positive')
    if 'kernel' not in config.get('supported_targets', []):
        parser.error('The board does not use the standard kernel builder')
    source = (board/'kernel').resolve()
    try:
        builder = entrypoint(board, config['kernel_builder'], (source,))
        exporter = entrypoint(board, config['kernel_exporter'], (source, board.resolve()))
        build_kernel(args, config, builder, exporter, source)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'kernel: {error}\n')


def entrypoint(board, reference, allowed_roots):
    relative = Path(reference)
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError(f'Invalid kernel entrypoint: {reference}')
    script = (board/relative).resolve()
    if not script.is_file() or not any(script.is_relative_to(root) for root in allowed_roots):
        raise ValueError(f'Kernel entrypoint is missing or outside its project: {reference}')
    return script


def build_kernel(args, config, builder, exporter, source):
    work = build_root(args.board)
    kernel, runtime = kernel_layout(work, args.profile)
    cache = work/'kernel-sources'
    env = tool_environment(work)
    command = [sys.executable, str(builder), '--profile', args.profile,
               '--kernel-out', str(kernel), '--jobs', str(args.jobs)]
    if config.get('kernel_builder_has_workdir'):
        command += ['--workdir', str(cache)]
    kernel.parent.mkdir(parents=True, exist_ok=True)
    with (work/'kernel.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        subprocess.run([*command, 'all'], cwd=source, env=env, check=True)
        subprocess.run([sys.executable, str(exporter), '--profile', args.profile,
                        '--kernel-out', str(kernel), '--output', str(runtime)],
                       cwd=source, env=env, check=True)
        meta = json.loads((runtime/'identity.json').read_text())
        if (meta.get('schema'), meta.get('board'), meta.get('profile')) != (1, args.board, args.profile):
            raise ValueError('Exported kernel identity does not match the selected board and profile')
        release = meta['release']
        if Path(release).name != release or release in ('', '.', '..'):
            raise ValueError('Invalid exported kernel release')
        subprocess.run([sys.executable, str(ROOT/'scripts/pack.py'), 'import-kernel',
                        '--board', args.board, '--image', str(runtime/'Image'),
                        '--config', str(runtime/'config'), '--identity', str(runtime/'identity.json'),
                        '--modules', str(runtime/'modules'/release)], cwd=ROOT, env=env, check=True)


if __name__ == '__main__':
    main()
