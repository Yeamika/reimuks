#!/usr/bin/env python3
"""Publish the Polaris kernel export as a Reimuks kernel identity."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', required=True)
    parser.add_argument('--kernel-out', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    exporter = Path(__file__).resolve().parent/'kernel/scripts/runtime-export.py'
    kernel, output = args.kernel_out.resolve(), args.output.resolve()
    try:
        if args.output.is_symlink() or output.is_relative_to(kernel) or kernel.is_relative_to(output):
            raise ValueError('Kernel build and runtime export need separate directories')
        if output.exists():
            previous = json.loads((output/'identity.json').read_text())
            if (previous.get('schema'), previous.get('board')) != (1, 'polaris'):
                raise ValueError('Cannot replace a directory without a Polaris kernel identity')
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.runtime-', dir=output.parent) as temporary:
            stage = Path(temporary)/'runtime'
            subprocess.run([sys.executable, '-B', str(exporter), '--profile', args.profile,
                            '--kernel-out', str(kernel), '--output', str(stage)], check=True)
            receipt = stage/'identity.json'
            identity = json.loads(receipt.read_text())
            if identity.get('board') != 'polaris' or identity.get('profile') != args.profile:
                raise ValueError('Export does not match the selected Polaris kernel profile')
            identity['schema'] = 1
            receipt.write_text(json.dumps(identity, indent=2)+'\n')
            backup = Path(temporary)/'previous'
            if output.exists():
                output.rename(backup)
            try:
                stage.rename(output)
            except OSError:
                if backup.exists():
                    backup.rename(output)
                raise
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Polaris kernel export: {error}\n')


if __name__ == '__main__':
    main()
