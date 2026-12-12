#!/usr/bin/env python3
"""Publish the KDE adapter with the tested Plasma hotspot editor."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import unquote

LAYER = Path(__file__).resolve().parent
sys.path.insert(0, str(LAYER.parents[3]/'scripts'))
sys.path.append(str(LAYER.parent/'w202ds-hardwarepack2'))
from build import digest
from compose_target import existing_file, package
from debian_overlay import record_deb, reuse_package
from distributions import DEFAULT, load_distribution
from kernel_runtime import revise
from output_paths import shared_root
from overlay_package import staging


BOARD = 'w202ds'
ADAPTER = 'debian-kde-adapter'
REQUIRES = ['kernel', 'distribution', 'hardwarepack2', 'desktop-kde', 'kde-ui']
KERNEL_RUNTIME = 'reimuks-w202ds-kernel-runtime.deb'


def bundle(pool, seed, output, distribution, architecture):
    scope = dict(board=BOARD, distribution=distribution, architecture=architecture)
    pool, seed = pool.resolve(), seed.resolve()
    prefix = f'{BOARD}/{distribution}/{architecture}'
    base, files = package(existing_file(pool, f'adapters/{prefix}/kde/package.json'),
                          scope, dict.fromkeys(REQUIRES))
    if base['id'] != ADAPTER or base.get('requires') != REQUIRES or KERNEL_RUNTIME not in files:
        raise ValueError('Expected the base W202DS KDE adapter')
    extra, additions = package(existing_file(seed, 'package.json'), scope, {})
    if extra['id'] != 'w202ds-kde-network-inputs' or set(additions) != {'plasma-nm.deb', 'nftables.deb'}:
        raise ValueError('Expected the cached KDE network packages')
    entries = {name: record_deb(seed, name) for name in additions}
    for name, fields in entries.items():
        if (fields['package'] != name.removesuffix('.deb') or fields['architecture'] != architecture
                or fields['sha256'] != extra['files'][name]):
            raise ValueError(f'Invalid KDE network package: {name}')
    desktop = existing_file(pool, f'de/{distribution}/{architecture}/kde/desktop-kde-{architecture}.manifest.json')
    versions = {unquote(name.rsplit('_', 2)[1]) for name in json.loads(desktop.read_text())['archives']
                if name.startswith('plasma-nm_')}
    plasma = entries['plasma-nm.deb']['version']
    if not plasma.endswith('+reimuks1') or versions != {plasma.removesuffix('+reimuks1')}:
        raise ValueError('The Plasma NM rebuild must match the KDE installer version')

    with staging(output) as (_, export):
        records = {}
        for name, path in files.items():
            if not name.endswith('.deb'):
                continue  # The original adapter descriptors describe only its seed packages.
            if digest(path) != base['files'][name]:
                raise ValueError(f'Invalid base KDE package: {name}')
            if name == KERNEL_RUNTIME:
                revise(path, export/name)
            else:
                reuse_package(path, export/name)
            records[name] = digest(export/name)
        for name, path in additions.items():
            reuse_package(path, export/name)
            records[name] = extra['files'][name]
        (export/'package.json').write_text(json.dumps(dict(schema=1, id=ADAPTER, **scope,
                                                            requires=REQUIRES, files=records), indent=2)+'\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--distribution', default=os.environ.get('REIMUKS_DISTRIBUTION', DEFAULT))
    parser.add_argument('--architecture', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seed', type=Path, help='Cached Plasma NM rebuild and Debian nftables package')
    args = parser.parse_args()
    os.umask(0o022)
    try:
        if load_distribution(args.distribution)['architecture'] != args.architecture:
            raise ValueError('Distribution and KDE architecture differ')
        shared = shared_root()
        pool = Path(os.environ.get('REIMUKS_PACKAGE_ROOT', shared/'packages'))
        seed = args.seed or shared/'adapter-inputs'/BOARD/args.distribution/args.architecture/'kde-network'
        bundle(pool, seed, args.output, args.distribution, args.architecture)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
