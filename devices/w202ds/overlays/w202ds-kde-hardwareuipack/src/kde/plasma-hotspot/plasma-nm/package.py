#!/usr/bin/env python3
"""Replace the editor and network UI in a matching upstream Debian package."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


PLUGIN = 'plasma/kcms/systemsettings_qwidgets/kcm_networkmanagement.so'


def command(*args, read=False):
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE if read else None).stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-deb', type=Path, required=True)
    parser.add_argument('--source-dir', type=Path, required=True)
    parser.add_argument('--build-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--strip', default='aarch64-linux-gnu-strip')
    args = parser.parse_args()

    fields = command('dpkg-deb', '-f', args.base_deb, 'Package', 'Version', 'Architecture', read=True)
    fields = dict(line.split(': ', 1) for line in fields.splitlines())
    version = fields['Version']
    if fields['Package'] != 'plasma-nm' or fields['Architecture'] != 'arm64' or '+reimuks' in version:
        parser.error('expected the original Plasma NM Debian ARM64 package')
    release = re.fullmatch(r'(?:\d+:)?(\d+\.\d+\.\d+)[-+~].+', version)
    project = (args.source_dir/'CMakeLists.txt').read_text()
    if not release or not re.search(r'^set\(PROJECT_VERSION "' + re.escape(release.group(1)) + r'"\)$', project, re.M):
        parser.error('the compiled editor must match the installed Plasma NM release')
    if args.output.exists() or args.output.is_symlink():
        parser.error('use a new output file')
    args.output.parent.mkdir(parents=True, exist_ok=True)

    prefix = Path('usr/lib/aarch64-linux-gnu')
    replacements = {lib: prefix/lib for lib in ('libplasmanm_editor.so', 'libplasmanm_internal.so')}
    replacements[PLUGIN] = prefix/'qt6/plugins'/PLUGIN

    with tempfile.TemporaryDirectory(dir=args.output.parent, prefix='.plasma-nm-') as work:
        tree = Path(work)/'package'
        command('dpkg-deb', '-R', args.base_deb, tree)
        control = tree/'DEBIAN'
        updates = {}
        for built, destination in replacements.items():
            binary = args.build_dir/'bin'/built
            original = tree/destination
            if not original.is_file() or original.is_symlink() or original.read_bytes()[:20] != binary.read_bytes()[:20]:
                parser.error(f'incompatible ELF: {built}')
            dynamic = command('readelf', '-d', binary, read=True)
            if 'RPATH)' in dynamic or 'RUNPATH)' in dynamic:
                parser.error('build with -DCMAKE_SKIP_RPATH=ON')
            shutil.copyfile(binary, original)
            command(args.strip, '--strip-unneeded', original)
            updates[str(destination)] = hashlib.md5(original.read_bytes(), usedforsecurity=False).hexdigest()

        hashes = control/'md5sums'
        lines = []
        for line in hashes.read_text().splitlines():
            digest, path = line.split('  ', 1)
            lines.append(f"{updates.pop(path, digest)}  {path}")
        if updates:
            parser.error('base package has an unexpected file manifest')
        hashes.write_text('\n'.join(lines)+'\n')
        descriptor = control/'control'
        descriptor.write_text(descriptor.read_text().replace(f'Version: {version}\n', f'Version: {version}+reimuks1\n', 1))
        staged = Path(work)/'plasma-nm.deb'
        command('dpkg-deb', '--root-owner-group', '-Zxz', '-z3', '-b', tree, staged)
        staged.replace(args.output)


if __name__ == '__main__':
    main()
