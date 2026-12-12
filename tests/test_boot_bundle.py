"""Check the files and metadata consumed by the W202DS LinuxBoot loader."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]


class BootBundleTest(unittest.TestCase):
    def test_w202ds_uses_separate_payloads_with_verified_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = bytearray(128)
            image[56:60] = b'ARM\x64'
            struct.pack_into('<QQQ', image, 8, 0x80000, len(image), 10)
            initramfs = b'\x02\x21\x4c\x18initramfs'
            dtb = struct.pack('>10I', 0xd00dfeed, 40, *([0]*8))
            uuid = '01234567-89ab-cdef-0123-456789abcdef'
            files = dict(image=image, initrd=initramfs, dtb=dtb)
            output = root/'esp'
            command = [sys.executable, '-B', str(ROOT/'scripts/boot_bundle.py'),
                       '--profile', 'server', '--output', str(output),
                       '--root-partuuid', uuid]
            for name, data in files.items():
                path = root/name
                path.write_bytes(data)
                command += ['--'+name, str(path)]
            subprocess.run(command, check=True, capture_output=True, text=True)
            directory = output/'EFI/DebianServer'
            self.assertEqual((directory/'Image').read_bytes(), image)
            self.assertEqual((directory/'initramfs.cpio.lz4').read_bytes(), initramfs)
            self.assertEqual((directory/'board.dtb').read_bytes(), dtb)
            config = dict(line.split('=', 1) for line in (directory/'linuxboot.conf').read_text().splitlines())
            self.assertEqual(config['root-partuuid'], uuid)
            self.assertEqual(config['kernel'], '/EFI/DebianServer/Image')
            meta = (output/config['metadata'].lstrip('/')).read_bytes()
            self.assertEqual(struct.unpack('<8s6I', meta),
                             (b'W202LX01', *(len(data) for data in files.values()),
                              *(zlib.crc32(data) for data in files.values())))
            record = json.loads((output/'manifest.json').read_text())
            self.assertEqual(record['format'], 'linuxboot.conf')
            self.assertEqual(record['files'], {
                path.relative_to(output).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in directory.iterdir()})
            self.assertFalse((directory/'boot.img').exists())
