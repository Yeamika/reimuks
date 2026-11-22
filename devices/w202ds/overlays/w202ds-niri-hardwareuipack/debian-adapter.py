#!/usr/bin/env python3
"""Add the W202DS Niri adaptation to the shared Debian hardware packages."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
LAYER = Path(__file__).resolve().parent
sys.path.insert(0, str(LAYER.parents[3]/'scripts'))
from build import digest
from compose_target import existing_file, package, produce_package
from debian_overlay import adapt, reuse_package, shared_powerkey
from distributions import DEFAULT, load_distribution
from output_paths import shared_root
from overlay_package import staging


BOARD = 'w202ds'
COMMON = ['kernel', 'distribution', 'hardwarepack2']
NIRI = ['kernel', 'desktop-niri']


def bundle(pool, output, distribution, architecture):
    pool = pool.resolve()
    target = dict(board=BOARD, distribution=distribution, architecture=architecture)
    hardware = f'adapters/{BOARD}/{distribution}/{architecture}/hardware/package.json'
    candidate = pool/hardware
    if not (candidate.exists() or candidate.is_symlink()):
        producer = LAYER.parent/'w202ds-hardwarepack2/debian-adapter.py'
        produce_package(producer, target, candidate.parent, pool)
    common, files = package(existing_file(pool, hardware), target, dict.fromkeys(COMMON))
    if common['id'] != 'debian-hardware-adapter' or common.get('requires') != COMMON:
        raise ValueError('Expected the common W202DS Debian hardware adapter')
    receipt = existing_file(pool, f'overlays/{BOARD}/{architecture}/niri-ui/package.json')
    niri, _ = package(receipt, target, dict.fromkeys(NIRI))
    if niri['id'] != 'niri-ui' or niri.get('requires') != NIRI:
        raise ValueError('Expected the W202DS Niri adaptation')
    powerkey = existing_file(pool, f'overlays/services/{architecture}/powerkey/package.json')
    power, _ = package(powerkey, target, dict.fromkeys(['distribution']))
    if power['id'] != 'powerkey' or power.get('requires') != ['distribution']:
        raise ValueError('Expected the shared power-key service')

    with staging(output) as (_, export):
        records = dict(common['files'])
        for name, path in files.items():
            if not name.endswith('.deb') or digest(path) != records[name]:
                raise ValueError(f'Invalid common hardware package: {name}')
            reuse_package(path, export/name)
        packages = [
            shared_powerkey(powerkey, export, architecture),
            adapt(receipt, export, name='reimuks-w202ds-niri', kind='niri-adaptation',
                  architecture='all',
                  depends=['niri', 'kbd', 'libpam-systemd', 'login', 'fuzzel', 'reimuks-powerkey']),
        ]
        records.update((item['file'], item['sha256']) for item in packages)
        (export/'package.json').write_text(json.dumps(dict(
            schema=1, id='debian-niri-adapter', **target,
            requires=[*COMMON, 'desktop-niri', 'niri-ui', 'powerkey'], files=records), indent=2)+'\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--distribution', default=os.environ.get('REIMUKS_DISTRIBUTION', DEFAULT))
    parser.add_argument('--architecture', required=True, choices=['arm64'])
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o022)
    try:
        if load_distribution(args.distribution)['architecture'] != args.architecture:
            raise ValueError('Distribution and hardware architecture differ')
        pool = Path(os.environ.get('REIMUKS_PACKAGE_ROOT', shared_root()/'packages'))
        bundle(pool, args.output, args.distribution, args.architecture)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
