"""Rootfs packaging must work without imported kernel artifacts."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import pack


class RootfsIndependence(unittest.TestCase):
    def test_distribution_pack_without_board_or_kernel(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / 'server/rootfs'
            source_work = base / 'server/work'
            work = base / 'pack/base'
            output = base / 'artifacts'
            (root / 'etc').mkdir(parents=True)
            root.chmod(0o775)
            (root / 'etc').chmod(0o775)
            (root / 'etc/shadow').write_text('root:!:0:0:99999:7:::\n')
            source_work.mkdir()
            (source_work / 'configured').touch()
            (source_work / 'clean-rootfs-v1').touch()
            (source_work / 'dpkg-audit.txt').touch()
            (source_work / 'packages.tsv').write_text('')
            shadow = (root / 'etc/shadow').stat()
            (source_work / 'fakeroot.state').write_text(
                f'dev={shadow.st_dev:x},ino={shadow.st_ino},mode=100640,uid=0,gid=42,nlink=1,rdev=0\n')

            def archive(*args):
                staged = work/'package-rootfs'
                self.assertEqual(staged.stat().st_mode & 0o777, 0o755)
                self.assertEqual((staged/'etc').stat().st_mode & 0o777, 0o755)
                script = (work / 'archive.sh').read_text()
                self.assertNotIn('depmod', script)
                self.assertIn('--exclude=./usr/lib/modules', script)
                self.assertIn('--exclude=./boot/Image-*', script)
                (output / 'desktop-base-arm64-rootfs.tar.gz.part').write_bytes(b'archive')

            with patch.object(pack.backend, 'kernel_directory', side_effect=AssertionError('kernel dependency')), \
                 patch.object(pack.backend, 'check_rootfs'), \
                 patch.object(pack.backend, 'configure_locale'), \
                 patch.object(pack.backend, 'profile_directory', return_value=base / 'server'), \
                 patch.object(pack.backend, 'shared_distribution', return_value=base), \
                 patch.object(pack.backend, 'board_directory', side_effect=AssertionError('board dependency')), \
                 patch.object(pack, 'verify_startup', return_value={'hardware_tested': False}), \
                 patch.object(pack, 'compress_rootfs', side_effect=archive):
                pack.distribution_rootfs()
                # A removed integration file from the previous pack must not
                # survive in either the configured source or the next package.
                stale = work/'package-rootfs/obsolete-board-file'
                stale.parent.mkdir(parents=True)
                stale.write_text('previous package')
                pack.distribution_rootfs()
                self.assertFalse(stale.exists())
            self.assertFalse((root/'usr/lib/reimuks/distribution.json').exists())
            manifest = json.loads((output / 'base.manifest.json').read_text())
            self.assertTrue(manifest['kernel_independent'])
            self.assertNotIn('kernel', manifest)
            self.assertFalse((output / 'desktop-base-arm64-rootfs.tar.gz.part').exists())


if __name__ == '__main__':
    unittest.main()
