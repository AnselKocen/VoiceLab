#!/usr/bin/env python3
"""Exercise actual neural inference with upstream example audio, no microphone."""
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault('HF_HOME', str(ROOT / '.runtime/huggingface'))
os.environ.setdefault('PYTORCH_ENABLE_MPS_FALLBACK', '1')
sys.path.insert(0, str(ROOT / 'backend'))
from engine import AudioSession, SeedEngine


def main():
    import soundfile as sf
    import numpy as np
    def notify(**state):
        print(json.dumps(state, ensure_ascii=False), flush=True)
    source = ROOT / '.runtime/seed-vc/examples/source/source_s1.wav'
    target = ROOT / '.runtime/seed-vc/examples/reference/s2p1.wav'
    test_dir = ROOT / '.runtime/smoke'
    test_dir.mkdir(exist_ok=True)
    wav, sr = sf.read(source)
    sf.write(test_dir / 'source.wav', wav[:int(sr * 3)], sr)
    engine = SeedEngine(notify)
    start = time.perf_counter()
    print(engine.load(str(target)), flush=True)
    loaded = time.perf_counter()
    session = AudioSession(engine, notify)
    preset = dict(steps=4, cfg=.7, block_ms=400, crossfade_ms=40, context_ms=500, gate_db=-60, gain_db=0)
    result = session.preview(dict(preset=preset, source_path=str(test_dir / 'source.wav'), output_path=str(test_dir / 'converted.wav')))
    warm_start = time.perf_counter()
    warm_result = session.preview(dict(preset=preset, source_path=str(test_dir / 'source.wav'), output_path=str(test_dir / 'converted-warm.wav')))
    warm_seconds = time.perf_counter() - warm_start
    converted, output_sr = sf.read(result['output_path'])
    elapsed = warm_start - loaded
    assert np.isfinite(converted).all() and np.max(np.abs(converted)) > .001, 'Neural output is silent or invalid'
    report = dict(device=engine.device_name, load_seconds=loaded - start, conversion_seconds=elapsed,
                  audio_seconds=len(converted) / output_sr, real_time_factor=elapsed / (len(converted) / output_sr),
                  warm_conversion_seconds=warm_seconds, warm_real_time_factor=warm_seconds / (len(converted) / output_sr),
                  output_peak=float(np.max(np.abs(converted))), output_rms=float(np.sqrt(np.mean(converted ** 2))), **result)
    (test_dir / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    main()
