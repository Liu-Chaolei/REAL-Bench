"""Regression checks for office seed grounding, review and resumption."""

import json
from types import SimpleNamespace

import pytest
from office_pilot import generate_seeds as seed_module
from office_pilot.fixtures import DATA_DIR


def test_truth_comes_from_frozen_tool_results():
    db = json.loads((DATA_DIR / "office_db.json").read_text())
    report = db["expenses"][0]
    hotel = next(i for i in report["items"] if i["category"] == "酒店")
    hotel["amount"] += 50
    report["approved_total"] += 50
    facts = seed_module.catalog(db)
    assert facts["2026-09.酒店"].answers == ("1495.6",)
    draft = seed_module.Draft(
        targets=["2026-09.酒店"],
        bucket="C",
        turns=["九月获批多少？", "只算酒店。", "一共多少？"],
        clean_text="不要查整月的总额，只查九月酒店获批金额",
    )
    seed = seed_module.compile_case(draft, facts)
    assert seed["required"] == ["1495.6"]
    assert seed["clean_text"] == "请查询2026-09仅酒店类别获批报销金额，以元为单位回答。"
    assert seed["gt_actions"][0]["args"] == {"month": "2026-09", "category": "酒店"}
    assert seed["triggers"][0] == {
        "event": "tool_started",
        "tool": "get_expense_report",
        "offset_ms": 2000,
    }
    draft.turns[1] = "是不是1495.6？"
    with pytest.raises(ValueError, match="泄露"):
        seed_module.compile_case(draft, facts)


def test_duplicate_and_rejected_draft_are_replaced():
    facts = seed_module.catalog(json.loads((DATA_DIR / "office_db.json").read_text()))
    turns = ["帮我查查九月获批金额。", "仅算酒店。", "酒店获批金额多少？"]
    draft = seed_module.Draft(
        targets=["2026-09.酒店"],
        bucket="C",
        turns=turns,
        clean_text="查询九月酒店获批金额",
    )
    inputs = iter(
        [
            draft.model_copy(update={"targets": ["2026-09.高铁"]}),
            draft,
            seed_module.Review(approved=False, reason="明确年份"),
            draft,
            seed_module.Review(approved=True, reason="已核对"),
        ]
    )
    roles = []

    def ask(role, schema, instruction, data):
        if role == "USER":
            assert data["C类写作规则"] == seed_module.C_RULE
        else:
            assert data["C类审题规则"] == seed_module.C_RULE
            assert data["题目"]["turns"] == turns
            assert len(data["题目"]["gt_actions"]) == 1
        roles.append(role)
        return next(inputs)

    seed = seed_module.author(
        "报销",
        facts,
        [{"bucket": "C", "targets": ["2026-09.高铁"]}],
        ["C"],
        "2026-10-15",
        ask,
    )
    assert roles == ["USER", "USER", "REVIEW", "USER", "REVIEW"]
    assert seed["review"] == "已核对" and seed["targets"] == ["2026-09.酒店"]


def test_resume_after_interrupted_batch_and_reject_database_change(
    tmp_path, monkeypatch
):
    args = SimpleNamespace(
        db=DATA_DIR / "office_db.json",
        theme="报销",
        count=2,
        buckets=["A"],
        output=tmp_path / "batch",
        resume=False,
    )
    monkeypatch.setattr(
        seed_module,
        "get_api_configuration",
        lambda: SimpleNamespace(text=lambda role: SimpleNamespace(model=role)),
    )
    results = iter(
        [
            {
                "bucket": "A",
                "targets": ["2026-09.高铁"],
                "clean_text": "查询高铁获批金额",
            },
            RuntimeError("offline"),
            {
                "bucket": "A",
                "targets": ["2026-09.酒店"],
                "clean_text": "查询酒店获批金额",
            },
        ]
    )

    def author(*_):
        result = next(results)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(seed_module, "select_targets", lambda theme, facts: list(facts))
    monkeypatch.setattr(seed_module, "author", author)
    with pytest.raises(RuntimeError, match="offline"):
        seed_module.build(args)
    saved = json.loads((args.output / "seeds.json").read_text())
    args.resume = True
    seed_module.build(args)
    assert json.loads((args.output / "seeds.json").read_text()) == {
        **saved,
        "seed_0002": {
            "bucket": "A",
            "targets": ["2026-09.酒店"],
            "clean_text": "查询酒店获批金额",
        },
    }
    (args.output / "office_db.json").write_text("{}")
    with pytest.raises(ValueError, match="database has changed"):
        seed_module.build(args)


def test_aside_is_spoken_but_excluded_from_clean_query():
    facts = seed_module.catalog(json.loads((DATA_DIR / "office_db.json").read_text()))
    draft = seed_module.Draft(
        bucket="A",
        targets=["2026-09.酒店"],
        turns=[
            "查一下九月酒店报销批了多少。",
            "小周，水杯给你。",
            "酒店报销金额查到了吗？",
        ],
        clean_text="查询九月酒店获批报销金额",
    )

    def ask(role, schema, instruction, data):
        if role == "USER":
            assert data["A类写作规则"] == seed_module.ASIDE_RULE
            return draft
        assert data["A类审题规则"] == seed_module.ASIDE_RULE
        assert data["题目"]["clean_text"] == draft.clean_text
        assert data["题目"]["turns"][1] == draft.turns[1]
        assert len(data["题目"]["gt_actions"]) == 1
        return seed_module.Review(approved=True, reason="第二轮旁白，第三轮继续查询")

    seed_module.author("报销", facts, [], ["A"], "2026-10-15", ask)
    draft.turns[2] = "对同事说：收到。"
    with pytest.raises(ValueError, match="舞台提示"):
        seed_module.compile_case(draft, facts)
