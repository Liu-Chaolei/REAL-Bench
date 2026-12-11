"""Exercise the shell recipe without calling external providers."""

import json
import os
import shlex
import subprocess
from pathlib import Path

RUN = Path(__file__).resolve().parents[1] / "scripts" / "run.sh"


def test_stage_range_and_config_overrides(tmp_path):
    batch = tmp_path / "office batch"
    for name in ("first", "second"):
        case = batch / "cases" / name / "case.json"
        case.parent.mkdir(parents=True)
        case.touch()
        recording = batch / "live" / name / "call.wav"
        recording.parent.mkdir(parents=True)
        recording.touch()
    log = tmp_path / "calls"
    recorder = tmp_path / "record-args"
    recorder.write_text(
        "#!/usr/bin/env python3\nimport json, os, sys\n"
        "with open(os.environ['CALL_LOG'], 'a') as f: print(json.dumps(sys.argv[1:]), file=f)\n"
    )
    recorder.chmod(0o755)
    conf = tmp_path / "recipe options.conf"
    conf.write_text("stage=1\nstop_stage=3\ncount=4\nbuckets='C A'\n")
    args = [str(RUN), "--python", str(recorder), "--exp-dir", str(batch)]
    env = dict(os.environ, CALL_LOG=str(log))
    subprocess.run(
        [
            *args,
            "--stage",
            "0",
            "--conf",
            str(conf),
            "--stop_stage",
            "4",
            "--theme",
            "报销 旁白",
        ],
        cwd=tmp_path,
        env=env,
        check=True,
    )
    calls = [json.loads(line)[2:] for line in log.read_text().splitlines()]
    assert [c[0] for c in calls] == [
        "generate-seeds",
        "prepare-scenarios",
        "text-gate",
        "run-live",
        "run-live",
        "transcribe-playback",
        "transcribe-playback",
    ]
    assert calls[0][1:8] == [
        "--theme",
        "报销 旁白",
        "--count",
        "4",
        "--buckets",
        "C",
        "A",
    ]
    assert calls[2][1:] == [str(batch / "cases"), str(batch / "text_gate.jsonl")]
    assert [c[c.index("--case") + 1] for c in calls[3:5]] == ["first", "second"]
    log.unlink()
    subprocess.run(
        [*args, "--stage", "4", "--case_id", "second"],
        cwd=tmp_path,
        env=env,
        check=True,
    )
    assert json.loads(log.read_text()) == [
        "-m",
        "office_pilot.cli",
        "transcribe-playback",
        str(batch / "live/second"),
    ]


def test_invalid_stage_range_fails_before_starting(tmp_path):
    result = subprocess.run(
        [RUN, "--stage", "3", "--stop_stage", "2", "--exp_dir", tmp_path / "output"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2 and "stage <= stop_stage" in result.stderr
    assert not (tmp_path / "output").exists()


def test_fixed_office_launcher_reaches_qwen_recipe(tmp_path):
    repo = RUN.parents[3]
    output = tmp_path / "office results"
    result = subprocess.run(
        [
            repo / "scripts/run_office_pilot.sh",
            "--dry-run",
            "--task-ids",
            "seed_0002",
            "seed_0001",
            "--num-tasks",
            "1",
            "--save-to",
            output,
        ],
        env=dict(os.environ, REALBENCH_DATA_DIR=str(repo / "data")),
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    call, asr = [shlex.split(line) for line in result.stdout.splitlines()[1:]]
    assert call[call.index("--case-id") + 1] == "seed_0002"
    assert asr[asr.index("--stage") + 1] == "4"
    assert not output.exists()
    result = subprocess.run(
        [*call, "--python", "/bin/echo"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "office_pilot.cli run-live" in result.stdout
    assert (
        "--qwen-agent-config integrations/qwen_audio_agent/config.office.json"
        in result.stdout
    )
