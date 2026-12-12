"""Revise a verified W202DS kernel runtime without changing its seed archive."""
import hashlib
from pathlib import Path
import subprocess
import tempfile

from build import digest
from debian_overlay import reuse_package


REGULATORY = 'usr/libexec/w202-nm-regulatory'
PATCH = Path(__file__).parent/'src/wifi-regulatory/restart.patch'
ORIGINAL = 'af841af47204321b92013e1b60493798443e8a3da63dd4e4ff09196fd7b2b3e3'
FIXED = '8121c9e6764c2262db78c9ca1df2f71c850544f2002755a9907468da36770f74'


def revise(source, destination):
    with tempfile.TemporaryDirectory(prefix='.kernel-runtime-', dir=destination.parent) as work:
        tree = Path(work)/'deb'
        subprocess.run(['dpkg-deb', '-R', source, tree], check=True)
        script = tree/REGULATORY
        if not script.is_file() or script.is_symlink():
            raise ValueError(f'{source}: missing regular regulatory helper')
        previous = digest(script)
        if previous == FIXED:
            reuse_package(source, destination)
            return
        if previous != ORIGINAL:
            raise ValueError(f'{source}: unknown regulatory helper; refresh the W202DS runtime patch')
        with PATCH.open('rb') as patch:
            subprocess.run(['patch', '--batch', '--forward', '--fuzz=0', '-p1'],
                           cwd=tree, stdin=patch, check=True)
        if digest(script) != FIXED:
            raise ValueError('Regulatory helper does not match the tested version')
        subprocess.run(['sh', '-n', script], check=True)
        control = tree/'DEBIAN/control'
        version = subprocess.check_output(['dpkg-deb', '-f', source, 'Version'], text=True).strip()
        fields = control.read_text()
        control.write_text(fields.replace(f'Version: {version}\n', f'Version: {version}+ap1\n', 1))
        checksums = tree/'DEBIAN/md5sums'
        if checksums.is_file():
            checksum = hashlib.md5(script.read_bytes(), usedforsecurity=False).hexdigest()
            lines = checksums.read_text().splitlines()
            checksums.write_text(''.join(f'{checksum}  {REGULATORY}\n' if name == REGULATORY
                                         else f'{value}  {name}\n'
                                         for value, name in (line.split('  ', 1) for line in lines)))
        subprocess.run(['dpkg-deb', '--root-owner-group', '-Zxz', '-z3', '-b', tree, destination], check=True)
