"""Reject unsupported selections before downloads or output creation."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SelectionTest(unittest.TestCase):
    def cli(self, *args):
        return subprocess.run([sys.executable,str(ROOT/'reimuks.py'),*args],capture_output=True,text=True)

    def test_list(self):
        result=self.cli('--list-boards')
        self.assertEqual(result.returncode,0)
        self.assertIn('desktop/server, desktop/kde',result.stdout)

    def test_unsupported_profiles_do_not_start_build(self):
        with tempfile.TemporaryDirectory() as temp:
            output=Path(temp)/'must-not-exist'
            for profile in ['server','desktop/niri']:
                result=self.cli('--board','w202ds','--target','uefi','userspace',
                                '--profile',profile,'--output',str(output))
                self.assertEqual(result.returncode,2)
                self.assertIn('Unsupported userspace profile',result.stderr)
                self.assertFalse(output.exists())

    def test_unknown_board_and_invalid_jobs(self):
        self.assertEqual(self.cli('--board','unknown','--target','uefi').returncode,2)
        result=self.cli('--board','w202ds','--target','efi','--jobs','0')
        self.assertEqual(result.returncode,2)
        self.assertIn('jobs',result.stderr)

    def test_rootfs_options_are_rejected_for_other_targets(self):
        for target in ('uefi', 'efi', 'initramfs'):
            for option in (('--distribution', 'debian/trixie'), ('--profile', 'desktop/kde')):
                result = self.cli('--board', 'w202ds', '--target', target, *option)
                self.assertEqual(result.returncode, 2)
                self.assertIn('apply only to --target userspace', result.stderr)

    def test_explicit_boot_storage_cannot_overlap_work(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)/'board'
            result = self.cli('--board', 'w202ds', '--target', 'efi', '--plan',
                              '--build-root', str(root), '--source-cache', str(root/'boot'))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('must use separate directories', result.stderr)
            self.assertFalse(root.exists())

    def test_kernel_runtime_rejects_an_import_for_another_board(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            kernel = root/'kernel'
            kernel.mkdir()
            (kernel/'manifest.json').write_text(json.dumps({
                'schema': 1, 'board': 'polaris', 'release': '7.1.0-rc1-polaris-desktop'}))
            result = self.cli('--board', 'w202ds', '--target', 'kernel-runtime',
                              '--build-root', str(root))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Kernel identity does not match selected board', result.stderr)
            self.assertFalse((root/'artifacts').exists())

    def test_board_declares_an_armhf_builder_without_the_phone_backend(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            shutil.copy2(ROOT/'reimuks.py', repo)
            for name in ('scripts', 'distributions'):
                shutil.copytree(ROOT/name, repo/name, ignore=shutil.ignore_patterns('__pycache__'))
            board = repo/'devices/rk-test'
            board.mkdir(parents=True)
            (board/'board.json').write_text(json.dumps({
                'schema': 1, 'board': board.name, 'architecture': 'armhf',
                'build_targets': {'firmware': 'build.py'}}))
            (board/'build.py').write_text(
                'import argparse\nfrom pathlib import Path\n'
                'p = argparse.ArgumentParser()\n'
                'p.add_argument("--build-root", required=True, type=Path)\n'
                'p.add_argument("--target", required=True, choices=["firmware"])\n'
                'p.add_argument("--config", required=True, type=Path)\n'
                'p.add_argument("--jobs", required=True, type=int)\n'
                'a = p.parse_args()\n'
                '(a.build_root/"armhf-firmware").write_bytes(a.config.read_bytes())\n')
            config, output = repo/'bsp.json', repo/'output'
            config.write_text('selected BSP')
            command = [sys.executable, '-B', str(repo/'reimuks.py'), '--board', board.name,
                       '--target', 'firmware', '--build-root', str(output),
                       '--build-config', str(config), '--jobs', '2']
            plan = subprocess.run([*command, '--plan'], text=True, capture_output=True, check=True)
            self.assertEqual(json.loads(plan.stdout)['architecture'], 'armhf')
            self.assertFalse(output.exists())
            subprocess.run(command, text=True, capture_output=True, check=True)
            self.assertEqual((output/'armhf-firmware').read_text(), 'selected BSP')


if __name__ == '__main__': unittest.main()
