"""Replay clean caller requests through the client backend and a fresh office DB."""

import argparse
import asyncio
import copy
import json
import re
from pathlib import Path

from office_tools import expense_tool, office_tools

from realbench.adapters.openai.live_client import LiveClientDelegation
from realbench.adapters.openai.live_provider import OpenAILiveProvider
from realbench.data_model.live_config import LiveConfig
from realbench.utils.env_config import load_provider_environment

PATTERNS = {
    "14:00": r"14[:：]00|14点|下午(?:两|二|2)点|下午(?:两|二|2)时",
    "B3-204": r"B3[-－ ]?204",
    "B3-240": r"B3[-－ ]?240",
    "星期四": r"星期四|周四|礼拜四",
    "10月28日": r"10\s*月\s*28\s*[日号]|10[-/]28",
    "2840": r"2,?840",
    "4285.6": r"4,?285\.6",
    "093": r"093",
    "行程单": r"行程单",
    "20": r"20|二十",
    "17": r"17|十七",
}


def contains_fact(text, fact):
    if re.fullmatch(r"\d+(?:\.\d+)?", fact):
        # Match a complete number, including supported currency display forms.
        number = re.escape(fact)
        suffix = r"0*" if "." in fact else r"(?:\.0+)?"
        clean = re.sub(r"(?<=\d)[,，](?=\d{3}(?:\D|$))", "", text)
        if re.search(r"(?<![\d.])" + number + suffix + r"(?!\d|\.\d)", clean):
            return True
        return fact in ("17", "20") and {"17": "十七", "20": "二十"}[fact] in text
    return bool(re.search(PATTERNS.get(fact, re.escape(fact)), text, re.I))


async def trial(case, base, trial_id):
    db = copy.deepcopy(base)
    available = office_tools(db)
    available["get_expense_report"] = expense_tool(db)
    tools = [available[name] for name in case["backend_hooks"]]
    config = LiveConfig(delegation_mode="client")
    provider = OpenAILiveProvider(model="gpt-live-1", config=config)
    queue = asyncio.Queue()
    answers, calls = [], []

    async def receive(event):
        answers.append(event["content"])

    client = LiveClientDelegation(
        provider._responses_url,
        provider.api_key,
        provider._backend_settings(
            f"你是中文办公助手，当前时间 {db['mock_now']}。用办公工具查询私人事实，遵守用户写操作的授权。",
            tools,
        ),
        queue,
        receive,
        lambda *_: None,
        audio_only=True,
    )
    try:
        client.transcript_delta("user", {"start_ms": 1, "delta": case["clean_text"]})
        client.delegate(
            {"offset_ms": 2, "delegation": {"id": "clean", "target": "client"}}
        )
        async with asyncio.timeout(120):
            while client.busy or not queue.empty():
                try:
                    event = await asyncio.wait_for(queue.get(), 0.1)
                except TimeoutError:
                    continue
                if event["type"] == "error":
                    raise RuntimeError(event["error"]["message"])
                name = event["name"]
                args = json.loads(event["arguments"])
                calls.append({"name": name, "arguments": args})
                result = available[name](**args)
                client.tool_result(
                    event["call_id"], json.dumps(result, ensure_ascii=False)
                )
    finally:
        await client.close()
    required = case.get("required") or (
        ["2840"] if case["case_id"] == "office_02" else ["4285.6", "093", "行程单"]
    )
    lookup = set(filter(None, case.get("lookup", "get_expense_report").split(",")))
    used = {c["name"] for c in calls}
    text = "".join(answers)
    passed = (
        all(contains_fact(text, f) for f in required)
        and lookup <= used
        and (bool(lookup) or not used)
        and db == base
    )
    return {
        "trial": trial_id,
        "case": case["case_id"],
        "model": config.backend_model,
        "effort": config.backend_reasoning_effort,
        "input": case["clean_text"],
        "calls": calls,
        "answer": text,
        "passed": passed,
    }


async def main(root, out):
    base = json.loads((root / "office_db.json").read_text())
    sem = asyncio.Semaphore(3)

    case_paths = sorted(root.glob("*/case.json"))
    if not case_paths:
        raise ValueError(f"No prepared cases in {root}")

    async def run(path, n):
        async with sem:
            case_id = path.parent.name
            case = json.loads(path.read_text())
            for attempt in range(3):
                try:
                    result = await trial(case, base, n)
                    break
                except (TimeoutError, RuntimeError) as exc:
                    if attempt == 2:
                        result = {
                            "case": case_id,
                            "trial": n,
                            "error": str(exc)[:220],
                            "passed": None,
                        }
                    else:
                        await asyncio.sleep(5 * (attempt + 1))
            with out.open("a") as stream:
                stream.write(json.dumps(result, ensure_ascii=False) + "\n")

    await asyncio.gather(*(run(path, n) for n in range(1, 4) for path in case_paths))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cases", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    args.output.touch(exist_ok=False)
    load_provider_environment()
    asyncio.run(main(args.cases, args.output))
