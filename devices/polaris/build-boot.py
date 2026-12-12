#!/usr/bin/env python3
"""Build Polaris EFI/UEFI with all generated files in the selected workspace."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

BOARD = Path(__file__).resolve().parent


def build(args):
    config = json.loads(args.inputs.read_text()) if args.inputs else {}
    if args.inputs and (config.get('schema') != 1 or config.get('board') != 'polaris'):
        raise ValueError('Polaris boot inputs require schema=1 and board=polaris')

    def source(name, default=None):
        value = config.get(name)
        return (args.inputs.resolve().parent/value).resolve() if value else default

    platform = source('platform', args.source_cache.resolve()/'edk2-sdm845')
    if not platform.is_dir():
        raise ValueError(f'Missing Polaris platform: {platform}; pass --boot-inputs with a platform path')
    entry = config.get('entry', 'menu')
    if entry not in ('pocketjs', 'menu', 'recovery'):
        raise ValueError(f'Invalid Polaris boot entry: {entry!r}')
    script = BOARD/'boot/pocketjs4edk2_uefi/build.py'
    if not script.is_file():
        raise ValueError('Initialize the Polaris boot source project first')

    output = args.output.resolve()
    output.mkdir(parents=True)
    work = output/'compile'
    result = output/'result'
    if entry == 'pocketjs' and args.stage != 'efi':
        cache = args.source_cache.resolve()/'runtime'
        cache.mkdir(parents=True, exist_ok=True)
        work.mkdir()
        (work/'runtime-source-cache').symlink_to(cache, target_is_directory=True)
    command = [sys.executable, '-B', str(script), '--stage', args.stage,
               '--jobs', str(args.jobs), '--workdir', str(work),
               '--output', str(result), '--entry', entry, '--platform', str(platform)]
    if edk2 := source('edk2'):
        command += ['--edk2', str(edk2)]
    subprocess.run(command, check=True)
    for artifact in result.iterdir():
        artifact.rename(output/artifact.name)
    result.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--source-cache', type=Path, required=True)
    parser.add_argument('--stage', choices=['all', 'uefi', 'efi'], required=True)
    parser.add_argument('--jobs', type=int, required=True)
    parser.add_argument('--inputs', type=Path)
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Polaris boot: {error}\n')


if __name__ == '__main__':
    main()
