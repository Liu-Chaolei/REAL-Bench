"""Native Gaia2 conversion, isolated application state and business scoring."""

import json

import pytest

pytest.importorskip("termcolor")

from realbench.data_model.message import ToolCall
from realbench.domains.gaia2.importer import decode_arguments
from realbench.domains.gaia2.scoring import _equivalent, business_state


def test_optional_source_arguments_and_json_lists_are_decoded_safely():
    action = {
        "args": [
            {"name": "age", "value": "", "value_type": "Optional[int]"},
            {
                "name": "recipients",
                "value": '["a@example.com"]',
                "value_type": "list[str]",
            },
        ]
    }
    assert decode_arguments(action) == {"age": None, "recipients": ["a@example.com"]}
    with pytest.raises(ValueError):
        decode_arguments(
            {"args": [{"name": "active", "value": "not true", "value_type": "bool"}]}
        )


def test_generated_ids_preserve_relationships_and_entity_multiplicity():
    a, b, c = "a" * 32, "b" * 32, "c" * 32
    d, e, f = "d" * 32, "e" * 32, "f" * 32
    expected = {
        "contacts": {
            a: {"contact_id": a, "name": "Alice"},
            b: {"contact_id": b, "name": "Bob"},
        },
        "meeting": {"event_id": c, "attendee_id": a},
    }
    actual = {
        "contacts": {
            d: {"contact_id": d, "name": "Alice"},
            e: {"contact_id": e, "name": "Bob"},
        },
        "meeting": {"event_id": f, "attendee_id": d},
    }
    assert _equivalent(business_state(actual, set()), business_state(expected, set()))
    actual["meeting"]["attendee_id"] = e
    assert not _equivalent(
        business_state(actual, set()), business_state(expected, set())
    )


def test_generated_entity_mapping_backtracks_across_creation_order():
    a, b, c, d = "a" * 32, "b" * 32, "c" * 32, "d" * 32
    expected = {
        "records": {
            a: {"event_id": a, "name": "Alice"},
            b: {"event_id": b, "name": "Bob"},
        },
        "selected": a,
    }
    actual = {
        "records": {
            c: {"event_id": c, "name": "Bob"},
            d: {"event_id": d, "name": "Alice"},
        },
        "selected": d,
    }
    assert _equivalent(business_state(actual, set()), business_state(expected, set()))
    actual["selected"] = c
    assert not _equivalent(
        business_state(actual, set()), business_state(expected, set())
    )


@pytest.mark.parametrize(
    "collection, id_field", [("emails", "email_id"), ("events", "id")]
)
def test_large_record_lists_anchor_unique_stable_ids(monkeypatch, collection, id_field):
    """Unchanged records must not consume the generated-record backtracking budget."""
    from realbench import config

    monkeypatch.setattr(config, "DEFAULT_SCENARIO_STATE_MATCH_LIMIT", 200)
    historical = [
        {
            id_field: f"{index:032x}",
            "subject": f"Historical {index}",
            "content": f"Historical message {index}",
        }
        for index in range(64)
    ]
    expected_new = [
        {
            id_field: f"{index + 100:032x}",
            "subject": f"New {index}",
            "content": f"New message {index}",
        }
        for index in range(3)
    ]
    actual_new = [
        {
            id_field: f"{index + 200:032x}",
            "subject": f"New {index}",
            "content": f"New message {index}",
        }
        for index in reversed(range(3))
    ]
    initial_ids = {item[id_field] for item in historical}
    expected = {
        collection: historical + expected_new,
        "receipt": [expected_new[0][id_field]],
    }
    actual = {
        collection: list(reversed(historical)) + actual_new,
        "receipt": [actual_new[-1][id_field]],
    }

    assert _equivalent(
        business_state(actual, initial_ids),
        business_state(expected, initial_ids),
    )
    actual["receipt"] = [actual_new[0][id_field]]
    assert not _equivalent(
        business_state(actual, initial_ids),
        business_state(expected, initial_ids),
    )


def test_generated_ids_in_lists_can_remap_even_when_values_overlap():
    shared, actual_only, expected_only = (letter * 32 for letter in "abc")
    actual = {"selected": shared, "records": [shared, actual_only]}
    expected = {"selected": expected_only, "records": [shared, expected_only]}

    assert _equivalent(business_state(actual, set()), business_state(expected, set()))


def test_unchanged_record_with_generated_reference_still_checks_binding():
    record_id, shared, other = (letter * 32 for letter in "abc")
    record = {"id": record_id, "linked_id": shared}
    actual = {"records": [record], "selected": other}
    expected = {"records": [record], "selected": shared}

    assert not _equivalent(
        business_state(actual, {record_id}), business_state(expected, {record_id})
    )


def test_records_with_shared_stable_reference_still_allow_reordering():
    owner = "a" * 32
    actual = [{"owner_id": owner, "name": name} for name in ("Alice", "Bob")]
    expected = list(reversed(actual))

    assert _equivalent(
        business_state(actual, {owner}), business_state(expected, {owner})
    )


def test_explicit_labels_remain_literal_while_free_text_can_be_semantic(monkeypatch):
    from realbench.data_model.semantic_communication import CommunicateScoring
    from realbench.data_model.simulation import CommunicateCheck

    monkeypatch.setattr(
        "realbench.evaluator.evaluator_communicate.CommunicateEvaluator.evaluate_communicate_info",
        lambda *args, **kwargs: [
            CommunicateCheck(
                info="Work Party", met=True, justification="Equivalent meaning"
            )
        ],
    )
    scoring = CommunicateScoring()
    assert _equivalent(
        {"title": "Party at work"}, {"title": "Work Party"}, scoring=scoring
    )
    assert not _equivalent(
        {"title": "Party at work"},
        {"title": "Work Party"},
        scoring=scoring,
        literal_texts={"Work Party"},
    )


def test_voice_literal_matching_ignores_case_and_punctuation_but_keeps_words():
    assert _equivalent(
        {"subject": "properties list!"},
        {"subject": "Properties List"},
        literal_texts={"Properties List"},
        relaxed_literal_texts={"Properties List"},
    )
    assert not _equivalent(
        {"subject": "Property List"},
        {"subject": "Properties List"},
        literal_texts={"Properties List"},
        relaxed_literal_texts={"Properties List"},
    )
    assert not _equivalent(
        {"subject": "List Properties"},
        {"subject": "Properties List"},
        literal_texts={"Properties List"},
        relaxed_literal_texts={"Properties List"},
    )


def test_voice_literal_allowlist_covers_the_audited_sources():
    from realbench.domains.gaia2.scoring import _VOICE_RELAXED_LITERAL_SOURCES

    assert len(_VOICE_RELAXED_LITERAL_SOURCES) == 177
    assert "0052_snsq4rd73gytoo0wr75bgd2nyzra07z1" in (_VOICE_RELAXED_LITERAL_SOURCES)


def test_location_source_rules_keep_environment_fragments_exact():
    from realbench.domains.gaia2.location_rules import VOICE_LOCATION_RULES

    source = "0097_kxccpkni1h796gejnt95f5yz1jottv2j"
    expected = "Fort Worth Flats, 9012 W 7th St, Fort Worth"
    rules = VOICE_LOCATION_RULES[source]
    assert _equivalent(
        {"start_location": "Fort Worth Flats; 9012 W 7th St, Fort Worth"},
        {"start_location": expected},
        location_rules=rules,
    )
    assert not _equivalent(
        {"start_location": "fort worth flats, 9012 w 7th st, fort worth"},
        {"start_location": expected},
        location_rules=rules,
    )
    assert _equivalent(
        {"end_location": "meir 90 leuven belgium"},
        {"end_location": "Meir 90, Leuven, Belgium"},
        location_rules={"end_location": {"Meir 90, Leuven, Belgium": {"mode": "user"}}},
    )


def test_domain_uses_standard_registry_and_all_source_ids():
    from realbench.domains.gaia2.environment import get_tasks, get_tasks_split
    from realbench.domains.gaia2.utils import GAIA2_TASKS_PATH
    from realbench.registry import registry

    if not GAIA2_TASKS_PATH.exists():
        pytest.skip("Gaia2 data not imported")
    tasks = get_tasks()
    splits = get_tasks_split()
    expected = 1100 if "async" in splits else (1000 if "mind_change" in splits else 800)
    expected += sum(
        len(splits.get(kind, [])) for kind in ("addtask", "modify", "cancel")
    )
    assert len(tasks) == expected
    assert len(set(t.id for t in tasks)) == expected
    assert set(splits.get("all", splits["base"])) == {t.id for t in tasks}
    if "all" in splits:
        assert len(splits["base"]) == 800
    assert all(
        len(splits[name]) == 160
        for name in ["search", "execution", "ambiguity", "adaptability", "time"]
    )
    if expected >= 1000:
        assert len(splits["mind_change"]) == len(splits["repetition"]) == 100
    assert registry.get_env_constructor("gaia2")


def test_sealed_tasks_reject_changed_bytes_and_substituted_task_objects(tmp_path):
    import hashlib
    import json

    from realbench.data_model.tasks import Task, UserScenario
    from realbench.domains.gaia2.environment import get_tasks
    from realbench.domains.gaia2.utils import canonical_json, verify_task_artifact

    task = Task(id="frozen", user_scenario=UserScenario(instructions="Original task"))
    raw = canonical_json([task.model_dump(mode="json")])
    path = tmp_path / "tasks.json"
    path.write_bytes(raw)
    (tmp_path / "manifest.json").write_text(
        json.dumps({"verified": True, "tasks_sha256": hashlib.sha256(raw).hexdigest()})
    )
    assert get_tasks(root=tmp_path) == [task]
    verify_task_artifact(tmp_path, task)
    changed = task.model_copy(deep=True)
    changed.user_scenario.instructions = "A different objective"
    with pytest.raises(ValueError, match="sealed task definition"):
        verify_task_artifact(tmp_path, changed)
    path.write_bytes(raw + b"\n")
    assert get_tasks(root=tmp_path) == [task]
    with pytest.raises(ValueError, match="sealed manifest"):
        verify_task_artifact(tmp_path)


def test_five_parallel_trials_keep_application_rng_clock_and_state_isolated(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from realbench.data_model.scenario import ScenarioSpec
    from realbench.domains.gaia2.tools import Gaia2Tools
    from realbench.environment.environment import Environment
    from realbench.environment.scenario import ScenarioRuntime

    snapshot = [
        {
            "name": "Contacts",
            "class_name": "Contacts",
            "app_state": {"contacts": {}, "view_limit": 10},
        }
    ]
    barrier = Barrier(5)

    def trial(seed, synchronize):
        runtime = ScenarioRuntime(
            ScenarioSpec(
                start_time=1000 + seed,
                source_id=str(seed),
                source_sha256="0" * 64,
                snapshot="1" * 64,
                category="test",
                events=[],
            ),
            lambda *args: None,
        )
        tools = Gaia2Tools(snapshot, assets=tmp_path, clock=runtime, seed=seed)
        env = Environment("gaia2", "Isolation fixture", tools=tools)
        env.scenario_runtime = runtime
        try:
            if synchronize:
                barrier.wait(timeout=5)
            result = env.get_response(
                ToolCall(
                    id="same-call-id-in-each-trial",
                    name="Contacts__add_new_contact",
                    arguments={"first_name": f"Person{seed}", "last_name": "Test"},
                    requestor="assistant",
                )
            )
            assert not result.error, result.content
            identifier = result.content
            clock = tools.get_current_time()["current_timestamp"]
            contacts = tools.db.apps["Contacts"]["contacts"]
            assert len(contacts) == 1
            assert contacts[identifier]["first_name"] == f"Person{seed}"
            return identifier, clock
        finally:
            env.close()
            tools.close()

    expected = [trial(seed, False) for seed in range(5)]
    with ThreadPoolExecutor(max_workers=5) as pool:
        actual = list(pool.map(lambda seed: trial(seed, True), range(5)))
    assert actual == expected
    assert [clock for _, clock in actual] == [1000 + seed for seed in range(5)]


def test_real_application_tools_mutate_only_the_selected_trial(tmp_path):
    from realbench.domains.gaia2.tools import Gaia2Tools

    snapshot = [
        {
            "name": "Contacts",
            "class_name": "Contacts",
            "app_state": {
                "contacts": {
                    "original": {
                        "contact_id": "original",
                        "first_name": "Alice",
                        "last_name": "Example",
                        "is_user": True,
                        "age": 30,
                    }
                },
                "view_limit": 10,
            },
        }
    ]
    first = Gaia2Tools(snapshot, assets=tmp_path)
    second = Gaia2Tools(snapshot, assets=tmp_path)
    try:
        from realbench.environment.environment import Environment

        environment = Environment("gaia2", "Fixture policy", tools=first)
        result = environment.get_response(
            ToolCall(
                id="edit",
                name="Contacts__edit_contact",
                arguments={"contact_id": "original", "updates": {"age": 31}},
                requestor="assistant",
            )
        )
        assert not result.error
        assert first.db.apps["Contacts"]["contacts"]["original"]["age"] == 31
        assert second.db.apps["Contacts"]["contacts"]["original"]["age"] == 30
        assert "assert_scenario_goal" not in first.get_tools()
    finally:
        first.close()
        second.close()


def test_conversation_tools_expose_attachment_names_and_preserve_downloads():
    from realbench.domains.gaia2.environment import get_environment, get_tasks

    task = next(
        task
        for task in get_tasks(include_interaction_variants=False)
        if task.id == "0117_21kzyhlzscui6zvrqouyc1n2xuyhkbal"
    )
    environment = get_environment(task=task)
    try:
        filesystem = environment.tools.apps["Files"]
        filename = "attachment-tool-test.pdf"
        attachment = b"%PDF-1.7\n\xff\n%%EOF\n"
        with filesystem.open(f"/Downloads/{filename}", "wb") as stream:
            stream.write(attachment)

        def call(app, operation, **arguments):
            name = f"{app}__{operation}"
            result = environment.get_response(
                ToolCall(
                    name=name,
                    arguments=arguments,
                    requestor="assistant",
                )
            )
            assert not result.error, result.content
            return result.content

        recipients = {
            "Messages": "+32435123456",
            "Chats": "0e7c0fe1-22b1-4dfa-966a-c24075de1428",
        }
        for app, user_id in recipients.items():
            conversation_id = call(
                app,
                "send_message",
                user_id=user_id,
                content="Here is the attachment.",
                attachment_path=f"/Downloads/{filename}",
            )
            recent = json.loads(call(app, "list_recent_conversations", limit=1))
            by_participant = json.loads(
                call(
                    app, "list_conversations_by_participant", user_id=user_id, offset=5
                )
            )
            conversation = json.loads(
                call(app, "read_conversation", conversation_id=conversation_id, limit=1)
            )
            message = conversation["messages"][0]
            assert message["content"] == "Here is the attachment."
            assert message["attachment_name"] == filename
            assert "attachment" not in message
            for results in (recent, by_participant):
                matching = next(
                    entry
                    for entry in results
                    if entry["conversation_id"] == conversation_id
                )
                assert matching["messages"][0] == message

            saved_result = {
                **conversation,
                "messages": [{**message, "attachment": "historical base64 payload"}],
            }
            assert environment.tools.replay_result_equal(
                f"{app}__read_conversation", conversation, saved_result
            )
            saved_result["messages"][0]["attachment_name"] = "other.pdf"
            assert not environment.tools.replay_result_equal(
                f"{app}__read_conversation", conversation, saved_result
            )

            downloaded = call(
                app,
                "download_attachment",
                conversation_id=conversation_id,
                message_id=message["message_id"],
                download_path="/Documents/",
            )
            with filesystem.open(downloaded, "rb") as stream:
                assert stream.read() == attachment
    finally:
        environment.close()
