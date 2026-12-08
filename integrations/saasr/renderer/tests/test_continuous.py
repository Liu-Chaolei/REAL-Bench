"""Scene preparation with fake linguistic TTS; no GPU or model dependency."""

import json

import numpy as np
import pytest
import yaml
from saasr_mini.continuous import load_scene, prepare_scene, synthesize_foreground


class FakeSpeech:
    def __init__(self):
        self.calls = []

    def synthesize(self, text, speaker_index, language, sample_rate, seed):
        self.calls.append((text, speaker_index, seed))
        n = np.arange(max(1600, len(text) * 160))
        return (0.15 * np.sin(n / (11 + speaker_index))).astype(np.float32)


@pytest.fixture
def scene_path(tmp_path):
    for name, index, lines in (
        ("main", 0, ["OLD MAIN TEXT MUST NOT BE USED"]),
        ("side", 1, ["Background A.", "Background B."]),
    ):
        (tmp_path / f"{name}.json").write_text(
            json.dumps(
                {
                    "scene_id": "continuous",
                    "topic": "fixture",
                    "language": "English",
                    "speakers": [{"speaker_index": index, "role": name}],
                    "utterances": [
                        {
                            "utterance_id": str(i),
                            "speaker_index": index,
                            "text": text,
                            "overlap_hint": "no_overlap",
                        }
                        for i, text in enumerate(lines)
                    ],
                }
            )
        )
    # Placeholders are not read by FakeSpeech.
    for name in ("main.wav", "side.wav"):
        (tmp_path / name).write_bytes(b"fake reference")
    path = tmp_path / "scene.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "seed": 42,
                "audio": {"sample_rate": 16000},
                "speech": {
                    "backend": "qwen3_tts_base",
                    "speaker_references": ["main.wav", "side.wav"],
                },
                "scenes": [
                    {
                        "id": "continuous",
                        "mainspeaker": True,
                        "speakers": 2,
                        "main_start_time_seconds": 0.3,
                        "recording_end_time_seconds": 0.5,
                        "maindialogue": {"id": "main", "dialogue": "main.json"},
                        "dialogues": [
                            {
                                "id": "side",
                                "dialogue": "side.json",
                                "start_time_seconds": 0.2,
                                "overlap_ratio": 0,
                                "max_simultaneous_speakers": 1,
                            }
                        ],
                        "snr_db": 12,
                        "speaker_refs": [0, 1],
                        "room": {
                            "dimensions_m": [5, 4, 3],
                            "microphone_position_m": [2, 2, 1],
                            "speaker_positions_m": [[2, 2, 1], [4, 2, 1]],
                            "rt60_seconds": 0.4,
                        },
                    }
                ],
            }
        )
    )
    return path


@pytest.fixture
def config(scene_path):
    return load_scene(scene_path)


def test_background_once_and_new_foreground_ignores_old_main_text(config, tmp_path):
    backend = FakeSpeech()
    scene = prepare_scene(config, backend, tmp_path / "prepared", seed=42)
    assert [c[0] for c in backend.calls] == ["Background A.", "Background B."]
    assert scene["period_samples"] > 8000  # Do not truncate to malformed old end time.
    first = synthesize_foreground(
        "New text.", config, backend, tmp_path / "first", language="English", seed=123
    )
    second = synthesize_foreground(
        "A much longer new text request.",
        config,
        backend,
        tmp_path / "second",
        language="English",
        seed=124,
    )
    assert first["speech_samples"] < second["speech_samples"]
    assert first["total_samples"] > first["speech_samples"]  # Includes RIR tail.
    assert [c[1] for c in backend.calls] == [1, 1, 0, 0]
    assert [c[2] for c in backend.calls[-2:]] == [123, 124]
    assert len(list((tmp_path / "prepared").glob("background_*.wav"))) == 1
    assert np.load(tmp_path / "prepared/background.npy").ndim == 1


def test_main_speaker_only_prepares_without_background_tts(scene_path, tmp_path):
    from saasr_mini.worker import Worker

    prepared = tmp_path / "prepared"
    worker = Worker()
    scene = worker.handle(
        {
            "op": "prepare",
            "scene_yaml": str(scene_path),
            "main_speaker_only": True,
            "model_dir": None,
            "device": "cpu",
            "scene_seed": 42,
            "output_dir": str(prepared),
        }
    )
    assert worker.backend is None
    assert scene["speaker_refs"] == [0]
    assert scene["dialogues"] == scene["turns"] == []
    assert not np.load(prepared / "background.npy").any()
    assert np.load(prepared / "noise.npy").any()
    assert np.load(prepared / "main_rir.npy").any()


def test_noise_source_shorter_than_scene_remains_a_loopable_source(config, tmp_path):
    from dataclasses import replace

    import soundfile as sf

    source = tmp_path / "noise.wav"
    sf.write(source, np.sin(np.arange(1600) / 7) * 0.1, 16000)
    config = replace(config, noise="dataset", noise_file=source, noise_dir=tmp_path)
    result = prepare_scene(config, FakeSpeech(), tmp_path / "prepared", seed=42)
    noise = np.load(tmp_path / "prepared/noise.npy")
    assert len(noise) == 1600 < result["period_samples"]
    assert np.count_nonzero(noise) > 1500


def test_tts_silence_and_nonfinite_waveforms_fail_explicitly(config, tmp_path):
    class Silent:
        def synthesize(self, *args):
            return np.zeros(1600)

    with pytest.raises(ValueError, match="no measurable active speech"):
        synthesize_foreground(
            "Test", config, Silent(), tmp_path, language="English", seed=42
        )

    class Invalid:
        def synthesize(self, *args):
            return np.array([np.nan])

    with pytest.raises(ValueError, match="finite"):
        synthesize_foreground(
            "Test", config, Invalid(), tmp_path, language="English", seed=42
        )
