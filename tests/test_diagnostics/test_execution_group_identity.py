"""Automatic group members are equivalent only with call-local identity evidence."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from realbench.data_model.diagnostics import DiagnosticEvidence, OperationEvidence
from realbench.diagnostics.execution.bindings import ReferenceBindings
from realbench.diagnostics.execution.checks import compare_args, hard_check
from realbench.diagnostics.execution.gaia2 import Gaia2ExecutionAdapter
from realbench.domains.gaia2.vendor.apps.messaging_v2 import (
    MessagingAppMode,
    MessagingAppV2,
)

TASK_ID = "0130_qlwh8i3a0fiqehqfbqw8wqqr7em8p4gc"
TOOL = "MessagingAppV2__create_group_conversation"
OWNER, ALICE, BOB, OTHER = "1000", "1001", "1002", "1003"


def member_check(actual, expected, identity=OWNER):
    return next(
        row
        for row in compare_args(
            TOOL,
            {"user_ids": actual},
            {"user_ids": expected},
            current_user_id=identity,
        )
        if row["parameter"] == "user_ids"
    )


def messaging_app(name):
    return MessagingAppV2(
        name=name,
        mode=MessagingAppMode.PHONE_NUMBER
        if name == "Messages"
        else MessagingAppMode.NAME,
        current_user_id=OWNER,
        current_user_name="Owner",
        id_to_name={OWNER: "Owner", ALICE: "Alice", BOB: "Bob", OTHER: "Other"},
    )


def group_trial(cases, *, app_name="Chats", expected=None, title=None):
    """Run the native tool and capture real before/after states, without APIs."""
    app = messaging_app(app_name)
    events = [
        SimpleNamespace(
            id="group",
            kind="reference",
            channel="tool",
            tool=f"{app_name}__create_group_conversation",
            arguments={
                "user_ids": expected if expected is not None else [ALICE, BOB],
                "title": title,
            },
            dependencies=[],
        )
    ]
    task = SimpleNamespace(
        id=TASK_ID,
        scenario=SimpleNamespace(
            events=events,
            stages=[SimpleNamespace(stage=0, event_ids=["group"])],
        ),
    )
    frames = {"initial": {app_name: deepcopy(app.get_state())}}
    operations = []
    for i, case in enumerate(cases):
        args = {"user_ids": [ALICE, BOB], "title": title} | case
        before, after = f"before-{i}", f"after-{i}"
        frames[before] = {app_name: deepcopy(app.get_state())}
        try:
            receipt = app.create_group_conversation(**args)
            error = False
        except Exception:
            receipt, error = None, True
        frames[after] = {app_name: deepcopy(app.get_state())}
        operations.append(
            OperationEvidence(
                call_id=f"call-{i}",
                name=events[0].tool,
                app=app_name,
                kind="WRITE",
                raw_arguments=deepcopy(args),
                arguments=deepcopy(args),
                result=receipt,
                error=error,
                started=i + 1,
                ended=i + 1.1,
                before_frame=before,
                after_frame=after,
            )
        )
    frames["final"] = {app_name: deepcopy(app.get_state())}
    evidence = DiagnosticEvidence(
        simulation_id="group-identity-test",
        task_id=TASK_ID,
        domain="gaia2",
        operations=operations,
        frames=frames,
        stages={"stages": [{"stage": 0, "started": {"time": 0}}]},
        source={
            "initial_frame": "initial",
            "final_frame": "final",
            "termination_reason": "user_stop",
        },
    )
    adapter = Gaia2ExecutionAdapter(
        {
            events[0].tool: {
                "write": True,
                "app": app_name,
                "defaults": {"title": None},
            }
        }
    )
    # Exact titles take the normal fast path. Other titles are judged false by
    # this local double so this test never makes a provider request.
    adapter.semantic = lambda *_args: False
    return adapter, task, evidence


@pytest.mark.parametrize("app_name", ["Messages", "Chats"])
@pytest.mark.parametrize("title", [None, "Friends"])
def test_native_tools_store_identical_members_and_title_with_or_without_self(
    app_name, title
):
    stored = []
    for members in [[ALICE, BOB], [ALICE, BOB, OWNER]]:
        app = messaging_app(app_name)
        receipt = app.create_group_conversation(members, title)
        record = app.get_state()["conversations"][receipt]
        stored.append((set(record["participant_ids"]), record["title"]))
    assert stored[0] == stored[1] == ({ALICE, BOB, OWNER}, title or "Alice, Bob")


@pytest.mark.parametrize(
    "actual,expected",
    [
        ([ALICE, BOB, OWNER], [ALICE, BOB]),
        ([ALICE, BOB], [ALICE, BOB, OWNER]),
        ([BOB, OWNER, ALICE, ALICE], [ALICE, BOB]),
    ],
)
def test_only_the_confirmed_automatic_member_is_ignored(actual, expected):
    originals = deepcopy((actual, expected))
    row = member_check(actual, expected)
    assert row["passed"] is True
    assert row["equivalence_rule"] == "automatic_group_member"
    assert row["current_user_id"] == OWNER
    assert OWNER not in row["comparison_actual"] + row["comparison_expected"]
    assert row["actual"] == actual and row["expected"] == expected
    assert (actual, expected) == originals


@pytest.mark.parametrize(
    "actual",
    [
        [ALICE, BOB, OTHER],
        [ALICE, OWNER],
        [ALICE, OTHER, OWNER],
        [ALICE, BOB, "Owner"],
        [ALICE, BOB, " 1000 "],
    ],
)
def test_wrong_missing_and_fuzzy_members_still_fail(actual):
    assert member_check(actual, [ALICE, BOB])["passed"] is False


@pytest.mark.parametrize("identity", [None, "", [], [OWNER], 1000, True, "other-owner"])
def test_unavailable_or_wrong_identity_cannot_grant_self_equivalence(identity):
    row = member_check([ALICE, BOB, OWNER], [ALICE, BOB], identity)
    assert row["passed"] is False


def test_group_normalization_does_not_bypass_tool_minimum_or_change_other_checks():
    assert member_check([ALICE], [ALICE, OWNER])["passed"] is False
    for actual in [None, "", False, {}, [ALICE, {}]]:
        assert member_check(actual, [ALICE, BOB])["passed"] is False
    row = next(
        row
        for row in compare_args(
            TOOL,
            {},
            {"user_ids": [ALICE, BOB]},
            current_user_id=OWNER,
        )
        if row["parameter"] == "user_ids"
    )
    assert row["passed"] is False
    row = next(
        row
        for row in compare_args(
            TOOL,
            {"user_ids": [ALICE, BOB, OWNER]},
            {},
            current_user_id=OWNER,
        )
        if row["parameter"] == "user_ids"
    )
    assert row["passed"] is None and row["reason"] == "missing_reference_parameter"
    assert (
        hard_check("unordered_list_checker", [ALICE, BOB, OWNER], [ALICE, BOB]) is False
    )
    for function in (
        "add_participant_to_conversation",
        "remove_participant_from_conversation",
    ):
        row = next(
            row
            for row in compare_args(
                f"MessagingAppV2__{function}",
                {"conversation_id": "group", "user_id": OWNER},
                {"conversation_id": "group", "user_id": ALICE},
                current_user_id=OWNER,
            )
            if row["parameter"] == "user_id"
        )
        assert row["passed"] is False and "equivalence_rule" not in row


@pytest.mark.parametrize("app_name", ["Messages", "Chats"])
@pytest.mark.parametrize("reference_has_owner", [False, True])
@pytest.mark.parametrize("title", [None, "Friends"])
def test_execution_adapter_uses_own_app_before_frame_and_preserves_raw_evidence(
    app_name, reference_has_owner, title
):
    expected = [ALICE, BOB] + ([OWNER] if reference_has_owner else [])
    actual = [ALICE, BOB] + ([] if reference_has_owner else [OWNER])
    adapter, task, evidence = group_trial(
        [{"user_ids": actual}], app_name=app_name, expected=expected, title=title
    )
    original = evidence.model_dump()
    result = adapter.evaluate(task, evidence, None)
    row = result["matching"]["checks"][0][0]
    assert result["total"]["score"] == 100
    assert result["dimensions"]["parameters"]["score"] == 1
    assert result["dimensions"]["effects"]["score"] == 1
    assert row["identity_evidence"] == {
        "source": "operation_before_frame",
        "frame": "before-0",
        "app": app_name,
    }
    assert row["actual"] == actual and row["expected"] == expected
    assert evidence.model_dump() == original


@pytest.mark.parametrize(
    "bad_before",
    [
        None,
        {},
        {"Messages": {"current_user_id": OWNER}},
        {"Chats": {}},
        {"Chats": {"current_user_id": [OWNER]}},
    ],
)
def test_adapter_never_substitutes_initial_final_contacts_or_another_app_identity(
    bad_before,
):
    adapter, task, evidence = group_trial([{"user_ids": [ALICE, BOB, OWNER]}])
    # Other snapshots still contain the real owner. None may replace missing
    # call-local evidence, and an unrelated contact name is not an app user ID.
    evidence.frames["initial"]["Contacts"] = {
        "contacts": {OWNER: {"is_user": True, "first_name": "Owner"}}
    }
    if bad_before is None:
        del evidence.frames["before-0"]
    else:
        evidence.frames["before-0"] = deepcopy(bad_before)
    result = adapter.evaluate(task, evidence, None)
    row = result["matching"]["checks"][0][0]
    assert row["passed"] is False and "equivalence_rule" not in row


def test_matching_selects_the_correct_member_list_using_the_same_equivalence():
    adapter, task, evidence = group_trial(
        [
            {"user_ids": [ALICE, OTHER]},
            {"user_ids": [ALICE, BOB, OWNER]},
        ]
    )
    result = adapter.evaluate(task, evidence, None)
    assert result["matching"]["pairs"] == {0: 1}
    assert result["matching"]["alternatives"][0] == [1]
    assert result["dimensions"]["parameters"]["score"] == 1
    assert result["dimensions"]["effects"]["score"] == 1
    assert result["dimensions"]["tools"]["precision"] == 0.5


def test_identity_is_taken_at_call_time_instead_of_initial_or_final_state():
    adapter, task, evidence = group_trial([{"user_ids": [ALICE, BOB, OWNER]}])
    for frame_name in ("initial", "final"):
        evidence.frames[frame_name]["Chats"]["current_user_id"] = OTHER
    result = adapter.evaluate(task, evidence, None)
    row = result["matching"]["checks"][0][0]
    assert row["passed"] is True and row["current_user_id"] == OWNER


def test_messages_and_chats_remain_distinct_tools_for_matching():
    adapter, task, evidence = group_trial([{"user_ids": [ALICE, BOB, OWNER]}])
    evidence.operations[0].name = "Messages__create_group_conversation"
    evidence.operations[0].app = "Messages"
    result = adapter.evaluate(task, evidence, None)
    assert result["matching"]["pairs"] == {}
    assert result["dimensions"]["parameters"]["score"] == 0
    assert result["dimensions"]["effects"]["score"] == 0


def test_failed_tool_wrong_stored_members_and_wrong_title_still_fail():
    adapter, task, evidence = group_trial(
        [{"user_ids": [ALICE]}], expected=[ALICE, OWNER]
    )
    assert evidence.operations[0].error is True
    result = adapter.evaluate(task, evidence, None)
    assert result["dimensions"]["parameters"]["score"] == 0
    assert result["dimensions"]["effects"]["score"] == 0
    adapter, task, evidence = group_trial([{"user_ids": [ALICE, BOB, OWNER]}])
    receipt = evidence.operations[0].result
    evidence.frames["after-0"]["Chats"]["conversations"][receipt][
        "participant_ids"
    ].append(OTHER)
    assert adapter.evaluate(task, evidence, None)["dimensions"]["effects"]["score"] == 0
    adapter, task, evidence = group_trial(
        [{"user_ids": [ALICE, BOB, OWNER], "title": "Wrong title"}], title="Friends"
    )
    result = adapter.evaluate(task, evidence, None)
    assert result["dimensions"]["parameters"]["score"] < 1
    assert result["dimensions"]["effects"]["score"] == 0


def test_bound_participant_ids_reuse_the_observed_identity_after_resolution():
    reference = [
        {"id": "lookup-owner", "tool": "ContactsApp__add_new_contact", "args": {}},
        {
            "id": "group",
            "tool": TOOL,
            "args": {"user_ids": [ALICE, BOB, "{{lookup-owner}}"]},
        },
    ]
    actual = [
        {"id": "lookup-call", "succeeded": True, "time": 1, "return_value": OWNER},
        {"id": "group-call", "time": 2, "args": {"user_ids": [ALICE, BOB]}},
    ]
    initial = compare_args(
        TOOL, actual[1]["args"], reference[1]["args"], current_user_id=OWNER
    )
    assert initial[0]["passed"] is None
    bindings = ReferenceBindings(reference, actual, {"alternatives": {0: [0], 1: [1]}})
    row = bindings.checks(reference[1], actual[1], initial)[0]
    assert row["passed"] is True
    assert row["reference_expected"] == [ALICE, BOB, "{{lookup-owner}}"]
    assert row["expected"] == [ALICE, BOB, OWNER]
    assert row["comparison_actual"] == row["comparison_expected"] == [ALICE, BOB]


def test_ambiguous_binding_is_never_resolved_by_removing_self():
    reference = [
        {"id": "lookup", "tool": "ContactsApp__add_new_contact", "args": {}},
        {"id": "group", "tool": TOOL, "args": {"user_ids": [ALICE, "{{lookup}}"]}},
    ]
    actual = [
        {"id": "lookup-call", "succeeded": True, "time": 1, "return_value": OWNER},
        {"id": "other-call", "succeeded": True, "time": 1, "return_value": BOB},
        {"id": "group-call", "time": 2, "args": {"user_ids": [ALICE, OWNER]}},
    ]
    initial = compare_args(
        TOOL, actual[2]["args"], reference[1]["args"], current_user_id=OWNER
    )
    bindings = ReferenceBindings(
        reference, actual, {"alternatives": {0: [0, 1], 1: [2]}}
    )
    assert bindings.checks(reference[1], actual[2], initial)[0]["passed"] is None
