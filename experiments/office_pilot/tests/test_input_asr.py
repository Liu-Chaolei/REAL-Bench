import json

from office_pilot.input_asr import report


def test_scores_actual_complete_tts_against_only_native_input(tmp_path):
    case = tmp_path / "case"
    case.mkdir()
    (case / "run.json").write_text(
        json.dumps(dict(simulation="gpt-live-client", turns_sent=1))
    )
    events = [
        dict(event="user_start", step=1, utterance="只看高铁！"),
        dict(event="user_end", step=1),
    ]
    (case / "events.jsonl").write_text("\n".join(map(json.dumps, events)))
    native = dict(
        type="session.input_transcript.delta", start_ms=0, delta="只看高", event_id="a"
    )
    trace = [
        dict(type="session.started"),
        native,
        native,
        dict(type="response.output_audio_transcript.delta", delta="铁"),
        dict(type="session.closed"),
    ]

    def protocol(rows):
        (case / "protocol.jsonl").write_text(
            "\n".join(json.dumps(dict(direction="received", event=r)) for r in rows)
        )

    def score():
        return report(tmp_path, tmp_path / "score.json", ["case", "missing"])

    protocol(trace)
    result = score()
    assert result["calls"]["case"]["hypothesis"] == "只看高"
    assert result["cer"]["rate"] == 0.25
    assert result["cer"]["scored_calls"] == 1
    protocol([trace[0], trace[-1]])
    assert score()["cer"]["deletions"] == 4
    protocol(trace[:-1])
    assert score()["cer"]["rate"] is None
    protocol(trace)
    (case / "events.jsonl").write_text(json.dumps(events[0]))
    assert score()["calls"]["case"]["unavailable"] == "incomplete_caller_audio"


def test_micro_wer_pools_counts_over_unequal_calls(tmp_path, monkeypatch):
    from office_pilot import input_asr

    def scored(directory):
        if directory.name == "missing":
            raise ValueError("missing input")
        ref, hyp = (
            (["甲"], []) if directory.name == "short" else (["乙"] * 9, ["乙"] * 9)
        )
        edits = input_asr.error_rate(ref, hyp)
        return {"wer": edits, "cer": edits}

    monkeypatch.setattr(input_asr, "score_caller", scored)
    result = report(tmp_path, tmp_path / "scores.json", ["short", "long", "missing"])
    assert result["micro_wer"] == result["wer"]["rate"] == result["micro_cer"] == 0.1
    assert result["wer"]["reference_units"] == 10
    assert (result["wer"]["scored_calls"], result["selected_calls"]) == (2, 3)
    empty = report(tmp_path, tmp_path / "scores.json", ["missing"])
    assert empty["micro_wer"] is None
