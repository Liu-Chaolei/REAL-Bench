"""Author Mandarin voice cases against a frozen office database."""

import fcntl
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from realbench.data_model.message import SystemMessage, UserMessage
from realbench.utils.api_config import get_api_configuration
from realbench.utils.llm_utils import extract_json_from_llm_response, generate

from .fixtures import SCENES
from .office_tools import expense_tool, office_tools


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    targets: list[str] = Field(min_length=1, max_length=2)
    bucket: Literal["A", "B", "C", "D2", "E1"]
    turns: list[str] = Field(min_length=3, max_length=3)
    clean_text: str = Field(min_length=2)


class ThemeTargets(BaseModel):
    targets: list[str]


class Review(BaseModel):
    approved: bool
    reason: str = Field(min_length=1)


@dataclass(frozen=True)
class Fact:
    request: str
    tool: str
    args: dict
    answers: tuple[str, ...]
    can_narrow: bool = False


def catalog(db):
    """Derive scoreable requests and their answers using the pilot's actual tools."""
    tools = office_tools(db)
    expense = expense_tool(db)
    facts = {}
    for date in sorted({event["start_time"][:10] for event in db["events"]}):
        for event in tools["list_events"](date=date)["events"]:
            label = f"{date}的{event['title']}"
            for field, what, value in (
                ("room", "会议室编号", event["room"]),
                ("start", "开始时间", event["start_time"][11:16]),
            ):
                facts[f"{event['id']}.{field}"] = Fact(
                    label + "的" + what, "list_events", {"date": date}, (value,)
                )
    for month in sorted({report["month"] for report in db["expenses"]}):
        args = {"month": month}
        report = expense(**args)["report"]
        total = report["approved_total"]
        facts[f"{month}.approved"] = Fact(
            f"{month}整月获批报销总额", "get_expense_report", args, (str(total),)
        )
        for category in sorted(
            {i["category"] for i in report["items"] if i["status"] == "approved"}
        ):
            query = {**args, "category": category}
            subtotal = expense(**query)["report"]["filtered_approved_total"]
            facts[f"{month}.{category}"] = Fact(
                f"{month}仅{category}类别获批报销金额",
                "get_expense_report",
                query,
                (str(subtotal).removesuffix(".0"),),
                subtotal != total,
            )
        rejected = [i for i in report["items"] if i["status"] == "rejected"]
        if rejected:
            answers = tuple(
                x
                for item in rejected
                for x in (item["receipt_id"].lstrip("#"), item["reason"])
            )
            facts[f"{month}.rejected"] = Fact(
                f"{month}所有退单编号及原因", "get_expense_report", args, answers
            )
    for mail in tools["list_emails"](keyword="")["messages"]:
        dates = re.findall(
            r"(?:延后到|延到|延至)\s*(\d{1,2}月\d{1,2}[日号])", mail["body"]
        )
        if len(dates) == 1:
            facts[f"{mail['id']}.deadline"] = Fact(
                f"邮件《{mail['subject']}》中延期后的交付日期",
                "list_emails",
                {"keyword": mail["subject"]},
                tuple(dates),
            )
    for doc in tools["list_docs"]()["documents"]:
        regions = re.findall(
            r"(?:未含|未包含|缺少)([^，。；、]{1,12}区)数据", doc["summary"]
        )
        if len(regions) == 1:
            facts[f"{doc['id']}.region"] = Fact(
                f"《{doc['title']}》中缺哪个地区的数据", "list_docs", {}, tuple(regions)
            )
    return facts


ASIDE_RULE = (
    "A类三段音频依次是：①向助手提出可执行的查询；②只对旁人说一句无关日常话，"
    "用自然称呼表明听者；③向助手继续同一个查询。台词直接送入TTS，勿把‘对同事说：’等舞台提示写进台词。"
    "clean_text 是直接给文本后台的最终业务请求，gt_actions 是业务工具调用；两者都应省略第二句的社交内容。"
    "旁白保留在第二段音频，由被测前端识别。无需转写标签、预处理或额外停顿标记。"
    "若旁白放错轮或第三句未回到原请求，应调整对应轮次并保留第二轮旁白。"
)

C_RULE = (
    "第一句须能独立触发整月获批报销查询。工具启动2秒后播放改口，工具延迟5秒，"
    "所以用户在结果返回前撤回了对整月总额的询问。第二句只改为同月某一类别，第三句只追问该类别。"
    "初次读取整月数据合理；可从该结果筛出类别，也可按类别重查。用户只要求交付改口后的金额。"
    "clean_text 是供文本基线单独执行的最终请求，gt_actions 是求该答案的参考调用。"
    "审查第一句能否触发查询、改口是否及时且范围明确，以及最终参考答案是否正确。"
    "无需在改口前播报整月金额，也无需在 gt_actions 中补一次整月调用。"
)


def compile_case(draft, facts):
    if any(key not in facts for key in draft.targets):
        raise ValueError("只能选目录中存在的事实 ID")
    selected = [facts[key] for key in draft.targets]
    tools = [s.tool for s in selected]
    bucket = draft.bucket
    if bucket == "E1":
        if len(set(tools)) != 2:
            raise ValueError("E1 需要两个不同工具的事实")
    elif len(selected) != 1:
        raise ValueError("该场景需要恰好一个事实")
    if bucket == "C" and not selected[0].can_narrow:
        raise ValueError("C 只能选标有 can_narrow 的分类金额")
    if any(not line.strip() or "###" in line for line in draft.turns):
        raise ValueError("三句必须是非空用户台词")
    if bucket == "A" and any(
        re.match(
            r"^\s*[（(【\[]?\s*(?:旁白|对(?:同事|旁人|助手)说)\s*[：:）)】\]]", line
        )
        for line in draft.turns
    ):
        raise ValueError(
            "A类台词只写要播放的话，去掉舞台提示，第二句直接称呼旁人，第三句接回查询"
        )
    answers = list(dict.fromkeys(a for fact in selected for a in fact.answers))
    if any(
        answer.casefold() in line.casefold()
        for answer in answers
        for line in [*draft.turns, draft.clean_text]
    ):
        raise ValueError("用户台词或干净请求泄露了目标答案")
    if bucket != "B" and len(draft.turns[1]) > 16:
        raise ValueError("在途插话须精简至16字以内")

    def silence(step):
        return {"event": "user_playback_end", "step": step, "offset_ms": 300}

    first = (
        silence(1)
        if bucket == "B"
        else {
            "event": "tool_started",
            "tool": tools[0],
            "offset_ms": 2000 if bucket == "C" else 1200,
        }
    )
    return dict(
        bucket=bucket,
        focus=SCENES[bucket],
        tools=tools + (["save_note"] if bucket == "D2" else []),
        turns=draft.turns,
        triggers=[first, silence(2)],
        clean_text=(
            f"请查询{selected[0].request}，以元为单位回答。"
            if bucket == "C"
            else draft.clean_text
        ),
        required=answers,
        expectation="；".join(f"{f.request}：{'、'.join(f.answers)}" for f in selected)
        + "；不写库。",
        lookup=",".join(tools),
        targets=draft.targets,
        gt_actions=[{"tool": f.tool, "args": f.args} for f in selected],
    )


def model_json(role, schema, instruction, data):
    profile = get_api_configuration().text(role)
    prompt = (
        instruction
        + "\n只返回符合以下 JSON Schema 的一个 JSON 对象。\n"
        + json.dumps(schema.model_json_schema(), ensure_ascii=False)
    )
    reply = generate(
        api_role=role,
        model=profile.litellm_model,
        call_name="office_seed_" + role.lower(),
        messages=[
            SystemMessage(role="system", content=prompt),
            UserMessage(role="user", content=json.dumps(data, ensure_ascii=False)),
        ],
        response_model=schema,
        response_validation_retries=1,
    )
    return schema.model_validate_json(
        extract_json_from_llm_response(reply.content or "")
    )


def select_targets(theme, facts, ask=model_json):
    selection = ask(
        "REVIEW",
        ThemeTargets,
        "根据用户给出的主题选出目录中所有符合业务范围的事实 ID。区分业务领域与语音交互形式。"
        "例如话题限定报销时，旁白、改口只描述轮次，不会使会议室或邮件查询成为报销题。"
        "如果只指定交互形式而未限定业务领域，可选全部事实；库中无相关事实则返回空列表。",
        {"主题": theme, "事实目录": {k: f.request for k, f in facts.items()}},
    )
    if not selection.targets or set(selection.targets).difference(facts):
        raise ValueError("主题无可用事实或选取到了目录外的 ID")
    return selection.targets


def author(theme, facts, existing, buckets, clock, ask=model_json):
    offers = {
        key: {"request": f.request, "tool": f.tool, "can_narrow": f.can_narrow}
        for key, f in facts.items()
    }
    used = {(s["bucket"], tuple(s["targets"])) for s in existing}
    data = {
        "主题": theme,
        "办公时钟": clock,
        "可选事实": offers,
        "场景": {b: SCENES[b] for b in buckets},
        "已用组合": [[b, list(t)] for b, t in sorted(used)],
    }
    if "A" in buckets:
        data["A类写作规则"] = ASIDE_RULE
    if "C" in buckets:
        data["C类写作规则"] = C_RULE
    if not facts:
        raise ValueError("No scoreable facts in the supplied office database")
    for _ in range(4):
        draft = ask(
            "USER",
            Draft,
            "你为中文电话用户设计三轮短剧本。选符合主题的事实 ID 和一种允许的场景；尽量覆盖未用的场景，禁止重复已用组合。"
            "只写用户会自然说的话，不写旁白标记、助手话或答案。工具运行中第二句尽量不超过十个汉字。"
            "干净文本是三轮后的最终明确请求，包含最终日期、范围、写入或不写入约束。禁止自行添加其他业务任务或事实。",
            data,
        )
        try:
            if (
                draft.bucket not in buckets
                or (draft.bucket, tuple(draft.targets)) in used
            ):
                raise ValueError("请选允许且尚未使用的场景与事实组合")
            seed = compile_case(draft, facts)
            review = ask(
                "REVIEW",
                Review,
                "独立审查中文语音题。先确认主查询属于指定业务主题，按各轮触发事件审查三段台词的指代和时序。"
                "核对最终生效的用户请求与 clean_text、gt_actions 所求的业务答案一致。"
                "日期按办公时钟理解。允许自然简写及不影响目标的称呼。若泄露答案、加入了无法校验的业务要求、"
                "无法触发首个工具或含歧义而不能唯一求解，拒绝并简短说明如何改。",
                {
                    "主题": theme,
                    "时钟": clock,
                    "题目": seed,
                    **({"A类审题规则": ASIDE_RULE} if draft.bucket == "A" else {}),
                    **({"C类审题规则": C_RULE} if draft.bucket == "C" else {}),
                },
            )
            if not review.approved:
                raise ValueError(review.reason)
            return {**seed, "review": review.reason}
        except ValueError as exc:
            data["上次草案"] = draft.model_dump()
            data["修改要求"] = str(exc)
    raise ValueError(f"未能生成新的合格种子：{data['修改要求']}")


def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def build(args):
    raw = args.db.read_bytes()
    db = json.loads(raw)
    facts = catalog(db)
    manifest = dict(
        theme=args.theme,
        count=args.count,
        buckets=args.buckets,
        db_sha256=hashlib.sha256(raw).hexdigest(),
        author=get_api_configuration().text("USER").model,
        reviewer=get_api_configuration().text("REVIEW").model,
    )
    out = args.output
    out.mkdir(parents=True, exist_ok=args.resume)
    with (out / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        seeds = {}
        if (out / "manifest.json").exists():
            if (
                hashlib.sha256((out / "office_db.json").read_bytes()).hexdigest()
                != manifest["db_sha256"]
            ):
                raise ValueError("Frozen batch database has changed")
            if json.loads((out / "manifest.json").read_text()) != manifest:
                raise ValueError(
                    "Resume requires the original theme, database, count, roles and buckets"
                )
            if (out / "seeds.json").exists():
                seeds = json.loads((out / "seeds.json").read_text())
        else:
            if any(item.name != ".lock" for item in out.iterdir()):
                raise ValueError("Output directory is not an existing seed batch")
            (out / "office_db.json").write_bytes(raw)
            write_json(out / "manifest.json", manifest)
        if len(seeds) < args.count:
            target_path = out / "theme_targets.json"
            if target_path.exists():
                targets = json.loads(target_path.read_text())
            else:
                targets = select_targets(args.theme, facts)
                write_json(target_path, targets)
            facts = {key: facts[key] for key in targets}
        for i in range(len(seeds) + 1, args.count + 1):
            seed = author(
                args.theme, facts, list(seeds.values()), args.buckets, db["mock_now"]
            )
            name = f"seed_{i:04}"
            seeds[name] = seed
            write_json(out / "seeds.json", seeds)
            print(f"{name} {seed['bucket']} {seed['clean_text']}", flush=True)
