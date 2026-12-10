"""Build the ten-case office pilot from its frozen database and speech fixtures."""

import argparse
import hashlib
import json
import re
import shutil
import time
import wave
from pathlib import Path

from realbench.config import DEFAULT_QWEN_TTS_MODEL, DEFAULT_QWEN_TTS_VOICE
from realbench.user.office_pilot_caller import OnlineCaller
from realbench.voice.qwen_tts import QwenTTSError, synthesize_qwen


def prepare(source, dest, resume=False, seed_batch=None):
    if seed_batch is None:
        source = source or Path("data/results/office-pilot-v1")
        db = source / "office_db.json"
        seeds = json.loads(Path(__file__).with_name("scenarios.json").read_text())
        voice = json.loads((source / "office_02/case.json").read_text())["tts"]
    else:
        manifest = json.loads((seed_batch / "manifest.json").read_text())
        db = seed_batch / "office_db.json"
        raw = (seed_batch / "seeds.json").read_bytes()
        seeds = json.loads(raw)
        if (
            len(seeds) != manifest["count"]
            or hashlib.sha256(db.read_bytes()).hexdigest() != manifest["db_sha256"]
        ):
            raise ValueError("Incomplete seed batch or changed office database")
        if any(not re.fullmatch(r"seed_[0-9]+", name) for name in seeds):
            raise ValueError("Invalid generated case ID")
        voice = {
            "model": DEFAULT_QWEN_TTS_MODEL,
            "caller_voice": DEFAULT_QWEN_TTS_VOICE,
            "hz": 16000,
        }
        identity = dict(
            manifest, seeds_sha256=hashlib.sha256(raw).hexdigest(), tts=voice
        )
    dest.mkdir(parents=True, exist_ok=resume)
    prepared_manifest = dest / "seed_batch.json"
    if seed_batch is not None:
        if (
            resume
            and any(dest.iterdir())
            and (
                not prepared_manifest.exists()
                or json.loads(prepared_manifest.read_text()) != identity
            )
        ):
            raise ValueError("Cannot reuse audio prepared from a different seed batch")
        prepared_manifest.write_text(
            json.dumps(identity, ensure_ascii=False, indent=2) + "\n"
        )
    else:
        if prepared_manifest.exists():
            raise ValueError("Output belongs to a generated seed batch")
        for name in ("office_02", "office_04"):
            shutil.copytree(source / name, dest / name, dirs_exist_ok=resume)
        shutil.copy2(source / "text_gate.json", dest / "text_gate.json")
    shutil.copy2(db, dest / "office_db.json")

    def build(item):
        name, seed = item
        path = dest / name
        if resume and (path / "case.json").exists():
            return
        path.mkdir(exist_ok=resume)
        script = []
        caller = OnlineCaller(voice["caller_voice"])
        try:
            for i, line in enumerate(seed["turns"]):
                step = {
                    "step": i + 1,
                    "utterance": line,
                    "trigger": seed["triggers"][i - 1]
                    if i
                    else {"event": "session_start"},
                }
                if i:
                    filename = f"user_{i + 1}.wav"
                    wav = path / filename
                    if not (resume and wav.exists()):
                        for attempt in range(5):
                            try:
                                audio = synthesize_qwen(line, caller.tts)
                                break
                            except QwenTTSError as exc:
                                if exc.status_code != 429 or attempt == 4:
                                    raise
                                time.sleep(8 * (attempt + 1))
                        with wave.open(str(wav.with_suffix(".tmp")), "wb") as stream:
                            stream.setparams(
                                (1, 2, audio.format.sample_rate, 0, "NONE", "")
                            )
                            stream.writeframes(audio.data)
                        wav.with_suffix(".tmp").replace(wav)
                    with wave.open(str(wav)) as stream:
                        step.update(
                            wav=filename,
                            duration_ms=round(
                                stream.getnframes() * 1000 / stream.getframerate()
                            ),
                        )
                    if seed_batch and step["trigger"]["event"] == "tool_started":
                        end_ms = step["trigger"]["offset_ms"] + step["duration_ms"]
                        if end_ms + 200 >= 5000:
                            raise ValueError(
                                f"{name}: timed line too long for the simulated tool window ({end_ms} ms)"
                            )
                script.append(step)
        finally:
            caller.close()
        case = {k: v for k, v in seed.items() if k not in ("turns", "triggers")}
        case.update(
            case_id=name,
            db="../office_db.json",
            tts=voice,
            user_script=script,
            backend_hooks={tool: {"delay_ms": 5000} for tool in seed["tools"]},
        )
        (path / "case.json").write_text(
            json.dumps(case, ensure_ascii=False, indent=2) + "\n"
        )
        print(name, flush=True)

    for item in seeds.items():
        build(item)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--source", type=Path)
    inputs.add_argument("--seed-batch", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    prepare(args.source, args.output, args.resume, args.seed_batch)
