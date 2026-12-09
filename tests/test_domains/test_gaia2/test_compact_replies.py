"""Compact reply assertions follow mandatory points in the fixed catalog."""

from realbench.data_model.scenario import ScenarioAction, ScenarioSpec, ScenarioStage
from realbench.data_model.tasks import Task, UserScenario
from realbench.diagnostics.intent.io import digest
from realbench.diagnostics.state.fixed_graph import reference_key
from realbench.domains.gaia2 import compact_replies


def test_compact_reply_stages_include_required_clarification_status_and_confirmation(
    monkeypatch, tmp_path
):
    task_id = "0560_b4hefr9ivg78e9msvd3mjwojab3gfcxi"
    requests = [
        ScenarioAction(
            id=f"request-{stage}",
            kind="user",
            tool="AgentUserInterface__send_message_to_agent",
            arguments={"content": f"Stage {stage} request"},
        )
        for stage in range(3)
    ]
    task = Task(
        id=task_id,
        scenario=ScenarioSpec(
            start_time=1000,
            source_id=task_id,
            source_sha256="0" * 64,
            snapshot="1" * 64,
            category="ambiguity",
            events=requests,
            stages=[
                ScenarioStage(
                    stage=index,
                    request=request.arguments["content"],
                    event_ids=[request.id],
                    criteria={},
                )
                for index, request in enumerate(requests)
            ],
        ),
        user_scenario=UserScenario(instructions="Handle the request"),
    )
    kinds = [
        ["result"],
        ["clarification", "status"],
        ["required_confirmation", "result"],
    ]
    stages = []
    for index, stage_kinds in enumerate(kinds):
        points = [
            {
                "id": f"answer-{index}-{point_index}",
                "kind": kind,
                "necessity": "optional"
                if index == 2 and point_index == 1
                else "required",
                "proposition": "Answer the stage request.",
            }
            for point_index, kind in enumerate(stage_kinds)
        ]
        stages.append(
            {
                "stage": index,
                "request": f"Stage {index} request",
                "request_event_id": requests[index].id,
                "inventory": {"nuggets": points},
                "reference_answers": {
                    point["id"]: f"Answer {index}-{point_index}"
                    for point_index, point in enumerate(points)
                },
                "reference_replies": [
                    {"event_id": f"reply-{index}", "text": f"Answer {index}"}
                ],
            }
        )
    catalog_row = {
        "reference_key": digest([task.scenario.snapshot, reference_key(task)]),
        "stages": stages,
    }
    catalog = {
        "source": {"tasks_sha256": "compact-tasks-digest"},
        "tasks": {task_id: catalog_row},
    }
    monkeypatch.setattr(compact_replies, "load_catalog", lambda _: catalog)
    manifest = {
        "revision": compact_replies.COMPACT_REVISION,
        "files": {"tasks.json": "compact-tasks-digest"},
        "presets": {"compact": {"selection": [task_id]}},
    }

    selected = compact_replies.load_reply_stages(
        task, tmp_path / "realbench/domains/gaia2", manifest
    )

    assert [stage.stage for stage in selected] == [0, 1, 2]
    assert [len(stage.required) for stage in selected] == [1, 2, 1]
    assert all(
        answer["answer"] != "Answer 2-1"
        for stage in selected
        for answer in stage.required.values()
    )
