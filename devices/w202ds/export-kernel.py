#!/usr/bin/env python3
"""Export W202DS kernel and external modules from a selected build directory."""
import argparse
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile

sys.path.insert(0, str((Path(__file__).resolve().parent/'kernel/scripts').resolve()))
from kernel_state import sha256, verify_output


def export(kernel, output, profile):
    verified = verify_output(kernel.resolve(), check_freshness=True)
    if verified['state'].get('profile') != profile:
        raise ValueError('W202DS kernel configuration does not match the selected profile')
    build = verified['kdir']
    release = verified['kernelrelease']
    if not re.fullmatch(r'[A-Za-z0-9_+.-]+', release) or release in ('.', '..'):
        raise ValueError('Invalid W202DS kernel release')
    if output.is_symlink():
        raise ValueError('W202DS kernel export must be a regular directory')
    output = output.resolve()
    source = verified['root']
    if output == source or output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError('Kernel export and kernel build must use separate directories')
    if output.exists():
        record = json.loads((output/'identity.json').read_text())
        if record.get('board') != 'w202ds' or record.get('schema') != 1:
            raise ValueError('Cannot replace a directory without a W202DS kernel export identity')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.runtime-', dir=output.parent) as tmp:
        stage = Path(tmp)/'runtime'
        modules = stage/'modules'/release
        modules.mkdir(parents=True)
        order = []
        for relative in (build/'modules.order').read_text().splitlines():
            path = Path(relative).with_suffix('.ko')
            if path.is_absolute() or '..' in path.parts:
                raise ValueError('Unsafe modules.order path')
            target = modules/'kernel'/path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(build/path, target)
            order.append(f'kernel/{path}')
        receipts = sorted((source/'modules').glob('*/build.json'))
        if not receipts:
            raise ValueError('No W202DS board module build receipts')
        board_modules = modules/'updates/w202ds'
        board_modules.mkdir(parents=True)
        for receipt in receipts:
            record = json.loads(receipt.read_text())
            if not record.get('ok') or record['kernel_release'] != release:
                raise ValueError(f'Mismatched module receipt: {receipt}')
            module = receipt.parent/record['module']['path']
            if sha256(module) != record['module']['sha256']:
                raise ValueError(f'Module hash mismatch: {module}')
            for name, expected in record['kernel_baseline'].items():
                if sha256(build/name) != expected:
                    raise ValueError(f'Module built against a different kernel: {module}')
            for root, files in [(Path(record['source']), record['source_files']),
                                *record.get('shared_inputs', {}).items()]:
                for name, expected in files.items():
                    if sha256(Path(root)/name) != expected:
                        raise ValueError(f'Module build input changed: {Path(root)/name}')
            target = board_modules/module.name
            if target.exists():
                raise ValueError(f'Duplicate W202DS board module: {module.name}')
            shutil.copyfile(module, target)
        (board_modules/'kernel-release').write_text(release+'\n')
        (board_modules/'SHA256SUMS').write_text(''.join(
            f'{sha256(path)}  {path.name}\n' for path in sorted(board_modules.glob('*.ko'))))
        hashes = {}
        for module in sorted(modules.rglob('*.ko')):
            match = re.search(rb'vermagic=([^\0]+)', module.read_bytes())
            if not match or match[1].decode().split()[0] != release:
                raise ValueError(f'Module ABI mismatch: {module}')
            hashes[str(module.relative_to(modules))] = sha256(module)
        for name in ('modules.builtin', 'modules.builtin.modinfo'):
            shutil.copyfile(build/name, modules/name)
        (modules/'modules.order').write_text(''.join(f'{path}\n' for path in order))
        shutil.copyfile(build/'arch/arm64/boot/Image', stage/'Image')
        shutil.copyfile(build/'.config', stage/'config')
        identity = {'schema': 1, 'board': 'w202ds', 'release': release, 'profile': profile,
                    'standard_modules': len(order), 'board_modules': len(receipts),
                    'image_sha256': sha256(stage/'Image'), 'config_sha256': sha256(stage/'config'),
                    'module_hashes': hashes}
        (stage/'identity.json').write_text(json.dumps(identity, indent=2)+'\n')
        if output.exists():
            output.rename(Path(tmp)/'previous')
        try:
            stage.rename(output)
        except OSError:
            previous = Path(tmp)/'previous'
            if previous.exists():
                previous.rename(output)
            raise
    return identity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', required=True)
    parser.add_argument('--kernel-out', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(export(args.kernel_out, args.output, args.profile), indent=2))
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f'W202DS kernel export: {error}\n')


if __name__ == '__main__':
    main()
