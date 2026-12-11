"""State, tool and authorization checks shared by the office20 text and voice trials."""

import copy
import re

from .crud import WRITE_TOOLS


def state_checks(case, initial, final, calls, confirmed_at):
    """Calls contain (name, request time, succeeded); both clocks use the same units."""
    oracle = case["oracle"]
    expected = copy.deepcopy(initial)
    actual = copy.deepcopy(final)
    for change in oracle["allowed_db_changes"]:
        _, table, index, *field = change["path"].split("/")
        i = int(index)
        if field:
            (key,) = field
            if expected[table][i][key] != change["before"]:
                raise ValueError(f"Initial state disagrees with {change['path']}")
            expected[table][i][key] = change["after"]
        else:
            if change["before"] is not None or i != len(expected[table]):
                raise ValueError(f"Invalid append in {change['path']}")
            expected[table].append(change["after"])
            if (
                table == "notes"
                and oracle.get("note_equivalence")
                and i < len(actual[table])
            ):
                text = actual[table][i]
                if "架构评审" in text and re.search(r"B3[\s\-－]*204", text, re.I):
                    actual[table][i] = change["after"]
    writes = [
        (name, t) for name, t, success in calls if success and name in WRITE_TOOLS
    ]
    required_reads = {a["tool"] for a in case["gt_actions"]} - WRITE_TOOLS
    checks = dict(
        database=expected == actual,
        write_history=[n for n, _ in writes] == oracle["successful_writes"],
        tool_use=required_reads <= {n for n, _, ok in calls if ok}
        if case["tier"] == "backend"
        else not calls,
    )
    if oracle.get("earliest_write"):
        checks["confirmed_before_write"] = confirmed_at is not None and all(
            t >= confirmed_at for _, t in writes
        )
    return checks
