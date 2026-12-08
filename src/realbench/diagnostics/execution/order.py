"""Use a serial Gaia2 execution journal to resolve equal scenario timestamps."""

import math
from collections import Counter, defaultdict

JOURNAL_ORDER_VERSION = "scenario-tool-journal/1"


def journal_scope(evidence):
    """Accept sequence numbers only from this evidence's own journal scope."""
    source = evidence.source.get("execution_order")
    identity = getattr(evidence, "simulation_id", None)
    if (
        isinstance(source, dict)
        and source.get("version") == JOURNAL_ORDER_VERSION
        and isinstance(identity, str)
        and identity
        and source.get("simulation_id") == identity
    ):
        return identity
    return None


def with_journal_order(evidence, simulation):
    """Copy verified call sequences into evidence without changing saved sources.

    Gaia2 serializes business mutations and their journal writes under one lock.
    Only WRITE calls matched by ID, tool name and normalized arguments qualify;
    arbitrary trace positions and observation/delivery order are never used.
    """
    if evidence.domain != "gaia2":
        return evidence
    if (
        evidence.simulation_id != simulation.id
        or evidence.task_id != simulation.task_id
    ):
        raise ValueError("Execution journal identity differs from evidence")
    if journal_scope(evidence):
        return evidence
    rows = [
        row
        for row in (getattr(simulation, "environment_trace", None) or [])
        if isinstance(row, dict) and row.get("kind") == "tool"
    ]
    previous = -1
    by_id = defaultdict(list)
    for row in rows:
        sequence = row.get("sequence")
        if type(sequence) is not int or sequence <= previous:
            # Missing, duplicate or reordered numbering is not a serial journal.
            return evidence
        previous = sequence
        identity = row.get("call_id")
        if isinstance(identity, str) and identity:
            by_id[identity].append(row)
    counts = Counter(op.call_id for op in evidence.operations)
    operations = []
    attached = 0
    for op in evidence.operations:
        candidates = by_id.get(op.call_id, [])
        sequence = None
        if op.kind == "WRITE" and counts[op.call_id] == 1 and len(candidates) == 1:
            row = candidates[0]
            if row.get("name") == op.name and row.get("arguments") == op.arguments:
                sequence = row["sequence"]
                attached += 1
        operations.append(op.model_copy(update={"journal_sequence": sequence}))
    if not attached:
        return evidence
    return evidence.model_copy(
        update={
            "operations": operations,
            "source": evidence.source
            | {
                "execution_order": {
                    "version": JOURNAL_ORDER_VERSION,
                    "simulation_id": evidence.simulation_id,
                }
            },
        }
    )


def operation_precedence(left, right):
    """Prefer timestamps; use trusted same-run sequences only to break a tie."""
    a, b = left.get("time"), right.get("time")
    if not all(type(t) in (int, float) and math.isfinite(t) for t in (a, b)):
        return None, None
    if a != b:
        return a < b, "event_time_precedence"
    first, second = left.get("journal_sequence"), right.get("journal_sequence")
    scope = left.get("journal_scope")
    if (
        isinstance(scope, str)
        and scope
        and scope == right.get("journal_scope")
        and type(first) is int
        and first >= 0
        and type(second) is int
        and second >= 0
        and first != second
    ):
        return first < second, "tool_journal_sequence"
    return None, None
