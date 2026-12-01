"""Personal installer voices rebuild local paths and preserve tuning."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import wave

from backend.storage import Store


class PortableVoiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pack = self.root / 'pack'
        self.pack.mkdir()
        self.audio = self.pack / 'voice.wav'
        with wave.open(str(self.audio), 'wb') as audio:
            audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(16000)
            audio.writeframes(b'\0\0' * 1600)
        self.store = Store(self.root / 'new-machine')
        self.preset = dict(name='个人30步', steps=30, cfg=1, block_ms=1000,
                           crossfade_ms=100, context_ms=2000, gate_db=-70, gain_db=0)

    def tearDown(self):
        self.temp.cleanup()

    def manifest(self, presets):
        data = dict(pack_id='personal-test-v1', voices=[dict(name='个人声音', file='voice.wav',
                    sha256=hashlib.sha256(self.audio.read_bytes()).hexdigest(), presets=presets)])
        (self.pack / 'sources.json').write_text(json.dumps(data), encoding='utf-8')

    def test_presets_link_to_new_local_reference_and_reinstall_preserves_edits(self):
        self.manifest([dict(self.preset, id='old-id', voice_id='old-voice', reference_path='/old/mac/path.wav')])
        installed = self.store.install_bundled_pack(self.pack)
        voice = self.store.voice(installed[0])
        preset = self.store.snapshot()['presets'][0]
        self.assertEqual(Path(voice['reference_path']).parent, self.store.voices_dir)
        self.assertNotEqual(voice['id'], 'old-voice')
        self.assertEqual(preset['voice_id'], voice['id'])
        for key, value in self.preset.items():
            self.assertEqual(preset[key], value)
        self.assertNotIn('reference_path', preset)
        edited = self.store.save_preset(dict(preset, context_ms=1500))
        self.assertEqual(self.store.install_bundled_pack(self.pack), [])
        self.assertEqual(self.store.preset(edited['id'])['context_ms'], 1500)

    def test_invalid_portable_preset_cannot_partially_install_voice_files(self):
        self.manifest([self.preset, dict(self.preset, cfg=2)])
        with self.assertRaises(ValueError):
            self.store.install_bundled_pack(self.pack)
        self.assertEqual(self.store.snapshot()['voices'], [])
        self.assertEqual(list(self.store.voices_dir.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
