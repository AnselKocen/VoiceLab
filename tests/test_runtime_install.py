"""Runtime decisions can be verified without downloading or installing anything."""
import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest import mock

from scripts import install_runtime as installer


class RuntimeInstallTests(unittest.TestCase):
    def test_cpu_ordinary_cuda_and_blackwell_select_matched_torch_builds(self):
        cpu = installer.select_windows_torch([])
        self.assertEqual(cpu['index'], 'cpu')
        ordinary = installer.select_windows_torch([dict(name='RTX 4070', compute_capability=8.9)])
        self.assertEqual(ordinary['index'], 'cu124')
        modern = installer.select_windows_torch([dict(name='RTX 5090', compute_capability=12.0)])
        self.assertEqual((modern['index'], modern['torch'], modern['torchvision']), ('cu128', '2.7.1', '0.22.1'))
        self.assertEqual(modern['torch'], modern['torchaudio'])
        self.assertEqual(installer.select_windows_torch([dict(name='RTX 5080')])['index'], 'cu128')
        self.assertEqual(installer.select_windows_torch([dict(name='RTX 5000 Ada Generation')])['index'], 'cu124')

    def test_windows_audio_requirements_cannot_pin_cuda_build_back_to_mac_torch(self):
        text = '# pins\ntorch==2.6.0\ntorchaudio==2.6.0\ntorchvision==0.21.0\nnumpy==1.26.4\ntransformers==4.46.3\n'
        filtered = installer.filtered_windows_requirements(text)
        self.assertNotIn('torch==', filtered)
        self.assertNotIn('torchaudio==', filtered)
        self.assertNotIn('torchvision==', filtered)
        self.assertIn('numpy==1.26.4', filtered)
        self.assertIn('transformers==4.46.3', filtered)

    def fixture(self, root):
        (root / 'requirements-engine.txt').write_text('torch==2.6.0\n')
        (root / 'desktop').mkdir()
        (root / 'desktop/requirements.txt').write_text('PySide6==6.8.3\n')
        python = installer.python_path(root, 'darwin')
        python.parent.mkdir(parents=True)
        python.write_text('simulated python')
        for filename in installer.SOURCE_FILES:
            target = root / '.runtime/seed-vc' / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('source')
        (root / '.runtime/seed-vc-revision').write_text(installer.REVISION)
        assets = root / 'backend/assets'
        assets.mkdir(parents=True)
        (assets / 'silero_vad.jit').write_bytes(b'test-model')
        (assets / 'LICENSE-silero-vad.txt').write_text('MIT')
        (assets / 'silero-vad-source.json').write_text(json.dumps(dict(model_file='silero_vad.jit', sha256=hashlib.sha256(b'test-model').hexdigest())))
        marker = root / '.runtime/ready.json'
        marker.write_text(json.dumps(installer.expected_marker(root, 'darwin')))
        return marker

    def test_read_only_check_accepts_the_existing_mac_marker_without_migration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = self.fixture(root)
            before = (marker.read_bytes(), marker.stat().st_mtime_ns)
            probe = mock.Mock(return_value=dict(backend='Apple Metal'))
            report = installer.inspect_runtime(root, 'darwin', probe=probe)
            self.assertTrue(report['ready'])
            self.assertEqual((marker.read_bytes(), marker.stat().st_mtime_ns), before)
            probe.assert_called_once()

    def test_marker_alone_does_not_hide_missing_source_or_corrupt_vad(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            (root / '.runtime/seed-vc/modules/flow_matching.py').unlink()
            (root / 'backend/assets/silero_vad.jit').write_bytes(b'corrupt')
            probe = mock.Mock()
            report = installer.inspect_runtime(root, 'darwin', probe=probe)
            self.assertFalse(report['ready'])
            self.assertTrue(any('源码文件不完整' in reason for reason in report['reasons']))
            self.assertTrue(any('人声检测模型' in reason for reason in report['reasons']))
            probe.assert_not_called()

    def test_failed_library_or_gpu_probe_is_repair_required_without_rewriting_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = self.fixture(root)
            before = marker.read_bytes()
            report = installer.inspect_runtime(root, 'darwin', probe=mock.Mock(side_effect=RuntimeError('CUDA kernel unsupported')))
            self.assertFalse(report['ready'])
            self.assertIn('CUDA kernel unsupported', report['reasons'])
            self.assertEqual(marker.read_bytes(), before)

    def test_untrusted_source_archive_cannot_escape_installation_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = io.BytesIO()
            with tarfile.open(fileobj=archive, mode='w:gz') as output:
                info = tarfile.TarInfo('seed-vc-' + installer.REVISION + '/../outside.py')
                info.size = 4
                output.addfile(info, io.BytesIO(b'bad!'))
            with self.assertRaisesRegex(RuntimeError, '路径无效'):
                installer.extract_source(archive.getvalue(), root / 'upstream')
            self.assertFalse((root / 'outside.py').exists())


if __name__ == '__main__':
    unittest.main()
