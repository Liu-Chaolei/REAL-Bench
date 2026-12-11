"""Stage 5 preserves real backend boundaries and replays the frozen office cases."""

import json
import wave

import pytest
from office_pilot.evidence import backend_boundary, read
from office_pilot.fixtures import DATA_DIR
from office_pilot.score import score

from realbench.diagnostics.model import DiagnosticJsonModel
from realbench.diagnostics.suite import load_evidence


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


@pytest.mark.parametrize("legacy", [True, False])
def test_backend_receipt_with_joined_and_empty_delegation(tmp_path, legacy):
    records = []

    def add(direction, **event):
        records.append(
            dict(timestamp=100 + len(records), direction=direction, event=event)
        )

    add("client_backend_configuration")
    parts = []
    for i, text in enumerate(["查全部", "只算高铁", ""]):
        messages = [{"role": "user", "content": text}] if text else []
        add(
            "client_delegation",
            delegation_id=str(i),
            input=messages,
            offset_ms=1000 * i,
        )
        if messages:
            parts.append(dict(delegation_id=str(i), messages=messages))
    add("client_delegation_joined", previous_id="0", delegation_id="1")
    if not legacy:
        add("client_backend_request", request_sequence=1, inputs=parts)
    write_rows(tmp_path / "protocol.jsonl", records)
    run = {"simulation": "gpt-live-client", "clock_epoch": 100}
    assert backend_boundary(tmp_path, run)[0] == "unavailable"
    add(
        "client_backend",
        delegation_id="1",
        response_id="response-1",
        **({} if legacy else dict(request_sequence=1, new_delegation_ids=["0", "1"])),
    )
    write_rows(tmp_path / "protocol.jsonl", records)
    status, _, inputs, receipts = backend_boundary(tmp_path, run)
    assert status == "complete"
    assert [r.content for r in inputs] == [item["messages"] for item in parts]
    assert receipts == {"0": "response-1", "1": "response-1"}
    assert [r.time for r in inputs] == ([0, 1] if legacy else [5, 5])


def test_score_recordings_and_account_for_missing_trial(tmp_path, monkeypatch):
    cases = DATA_DIR / "travel-duo"
    name = "seed_0002"
    case = read(cases / name / "case.json")
    live = tmp_path / "live"
    call = live / name
    call.mkdir(parents=True)
    db = read(cases / "office_db.json")
    (call / "final_db.json").write_text(json.dumps(db))
    (call / "run.json").write_text(
        json.dumps(
            dict(
                case=name,
                simulation="gpt-live-responses",
                duration_ms=7000,
                stop="simulated_user_hangup",
            )
        )
    )
    events = []
    for index, at in enumerate([0, 3000, 4100], 1):
        events.extend(
            [
                dict(
                    event="user_start",
                    step=index,
                    at_ms=at,
                    utterance=case["user_script"][index - 1]["utterance"],
                    source="timed_fixture" if index > 1 else "online_llm_tts",
                ),
                dict(event="user_end", step=index, audio_end_ms=at + 600),
            ]
        )
    events.extend(
        [
            dict(
                event="tool_start",
                call_id="one",
                at_ms=1000,
                name="get_expense_report",
                arguments={"month": "2026-09"},
            ),
            dict(
                event="tool_end",
                call_id="one",
                at_ms=6000,
                ok=True,
                result={"ok": True, "report": db["expenses"][0]},
            ),
        ]
    )
    write_rows(call / "events.jsonl", events)
    (call / "played_asr.json").write_text(
        json.dumps(
            dict(segments=[dict(start_ms=6100, end_ms=6500, text="高铁获批2840元")])
        )
    )
    with wave.open(str(call / "call.wav"), "wb") as stream:
        stream.setparams((2, 2, 8000, 0, "NONE", ""))
        stream.writeframes(b"\x18\x40\x18\x40" * 56000)

    def verdict(self, prompt, schema, *, validate):
        raw = json.dumps(
            dict(
                correct=True,
                obsolete_scope_spoken=False,
                wrong_answer_corrected=False,
                explanation="实际播放正确",
                playback_ids=["played-0"],
            )
        )
        validate(raw)
        return raw

    monkeypatch.setattr(DiagnosticJsonModel, "complete_sync", verdict)
    metrics = tmp_path / "metrics.yaml"
    metrics.write_text("measures: [voice, execution, persistent_task]\n")
    out = tmp_path / "scores"
    result = score(cases, live, out, metrics)
    assert (result["passed"], result["missing"], result["pass_at_1"]) == (1, 1, 1)
    assert result["diagnostics"]["metrics"]["outcome"]["env_assertion"] == 1
    ev = load_evidence(out / name / "evidence")
    assert ev.backend_status == "unavailable"
    assert ev.operations[0].arguments == {"month": "2026-09"}
    assert ev.user_inputs[1].purpose == "correction"
    (call / "played_asr.json").unlink()
    result = score(cases, live, out, metrics, [name])
    assert result["pass_at_1"] is None and result["missing"] == 1


@pytest.mark.parametrize(
    ("correct", "citation", "expected_reason"),
    [
        (True, "played-1", None),
        (False, "played-1", None),
        (None, None, "insufficient_playback_evidence"),
        (True, "played-0", "delivery_judge_failed"),
    ],
)
def test_partial_playback_uses_only_transcribed_evidence(
    correct, citation, expected_reason
):
    from types import SimpleNamespace

    from office_pilot.score import assess_delivery

    def reply(id, text, at):
        return SimpleNamespace(
            id=id,
            role="assistant_context",
            complete=bool(text),
            started=at,
            ended=at + 0.2,
            text=text,
        )

    evidence = SimpleNamespace(
        source={"played_asr_recorded": True},
        user_inputs=[
            reply("played-0", "", 1),
            reply("played-1", "报销总额为4285.60元。", 3),
        ],
    )
    case = {
        "bucket": "A",
        "clean_text": "查询整月获批报销总额",
        "required": ["4285.60"],
    }

    def complete(prompt, schema, validate):
        assert "missing_segments" in prompt
        raw = json.dumps(
            dict(
                correct=correct,
                obsolete_scope_spoken=False,
                wrong_answer_corrected=False,
                explanation="test",
                playback_ids=[citation] if citation else [],
            )
        )
        validate(raw)
        return raw

    judge = SimpleNamespace(complete_sync=complete)
    verdict, detail = assess_delivery(case, evidence, judge)
    assert detail["missing_segments"] == [dict(id="played-0", start=1, end=1.2)]
    assert detail.get("reason") == expected_reason
    assert verdict is (None if expected_reason else correct)
    evidence.user_inputs = evidence.user_inputs[:1]
    assert assess_delivery(case, evidence, None)[0] is None
