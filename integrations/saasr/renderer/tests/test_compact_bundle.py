"""Verify the distributed compact scenes with the real parser and file hashes."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from saasr_mini.continuous import load_scene
from saasr_mini.pipeline import load_dialogue

INTEGRATION = Path(__file__).resolve().parents[2]
ROOT = INTEGRATION.parents[1]
SCENES = INTEGRATION / "scenes/compact"
INDEX = json.loads((SCENES / "index.json").read_text())
MANIFEST = json.loads((SCENES / "manifest.json").read_text())


def test_compact_selection_and_distributed_bytes():
    benchmark = ROOT / "data/tau2/benchmarks/compact.json"
    compact = json.loads(benchmark.read_text())
    expected = {
        "gaia2/" + task_id
        for group in compact["task_groups"].values()
        for task_id in group["task_ids"]
    }
    assert len(INDEX) == MANIFEST["task_count"] == 100
    assert set(INDEX) == expected
    assert (
        hashlib.sha256(benchmark.read_bytes()).hexdigest()
        == MANIFEST["benchmark_sha256"]
    )
    records = {r["task_id"]: r for r in compact["conditions"]["task_records"]}
    for key, relative in INDEX.items():
        assert (
            Path(relative).parent.name
            == records[key.split("/", 1)[1]]["source_task_id"]
        )
    for relative, identity in MANIFEST["files"].items():
        path = SCENES / relative
        assert path.resolve().is_relative_to(SCENES)
        assert not path.is_symlink()
        data = path.read_bytes()
        assert len(data) == identity["size"], relative
        assert hashlib.sha256(data).hexdigest() == identity["sha256"], relative


@pytest.mark.parametrize("task_key", sorted(INDEX))
def test_each_task_loads_with_all_used_resources(task_key):
    path = SCENES / INDEX[task_key]
    config = load_scene(path, device="cuda:0")
    scene = config.scenes[0]
    assert config.sample_rate == 16000
    assert config.noise_file.is_file()
    assert config.noise_file.is_relative_to(SCENES)
    for reference in config.speech.speaker_references:
        if reference is not None:
            assert reference.is_file()
            assert reference.is_relative_to(SCENES)
    for group in [scene.main_dialogue, *scene.dialogues]:
        assert group.dialogue.is_relative_to(SCENES)
        dialogue = load_dialogue(group.dialogue, scene.speakers)
        assert dialogue.scene_id == scene.scene_id


def test_installed_worker_handshake_without_gpu():
    request = json.dumps({"id": "published-worker", "op": "hello"}) + "\n"
    result = subprocess.run(
        [sys.executable, "-m", "saasr_mini.worker"],
        input=request,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    reply = json.loads(result.stdout)
    assert reply["id"] == "published-worker"
    assert reply["result"]["protocol"] == 1
    assert len(reply["result"]["source_sha256"]) == 64
