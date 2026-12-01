"""The EXE payload cannot accidentally include the developer's local data."""
import importlib.util
from pathlib import Path
import tempfile
import unittest


SPEC = importlib.util.spec_from_file_location('installer_builder', Path(__file__).resolve().parents[1] / 'scripts/build-windows-installer.py')
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


class InstallerBundleChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.stage = Path(self.temp.name)
        for name in ('启动声线工坊-Windows.bat', 'scripts/setup-windows.ps1',
                     'scripts/install_runtime.py', 'desktop/windows_app.py',
                     'backend/server.py', 'backend/engine.py', 'backend/assets/silero_vad.jit',
                     'scripts/windows-bootstrap-manifest.json'):
            path = self.stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'fixture')

    def test_missing_bootstrap_manifest_rejects_incomplete_installation(self):
        (self.stage / 'scripts/windows-bootstrap-manifest.json').unlink()
        with self.assertRaisesRegex(ValueError, '安装文件缺失'):
            BUILDER.validate_stage(self.stage)

    def test_local_credentials_or_runtime_are_never_packaged(self):
        for name in ('.deploy_ed25519', '.deployment.local.json', '.env', '.env.production',
                     'private.pem', 'private.key', '.data/library.json', '.venv/pyvenv.cfg'):
            with self.subTest(path=name):
                path = self.stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'not-for-distribution')
                with self.assertRaisesRegex(ValueError, '本机数据或凭据'):
                    BUILDER.validate_stage(self.stage)
                path.unlink()
                if name.startswith('.data/') or name.startswith('.venv/'):
                    path.parent.rmdir()

    def test_manifest_is_not_hashed_into_its_own_next_build(self):
        (self.stage / 'installer-files.json').write_text('old build metadata')
        files = BUILDER.validate_stage(self.stage)
        self.assertEqual(len(files), 8)
        self.assertNotIn('installer-files.json', [entry['path'] for entry in files])


if __name__ == '__main__':
    unittest.main()
