"""Office mutations and draft reads. Draft actions never send mail or submit expenses."""

import copy
import math
import re
from datetime import datetime
from decimal import Decimal

from realbench.environment.tool import Tool

WRITE_TOOLS = frozenset(
    {
        "create_meeting",
        "cancel_meeting",
        "move_meeting",
        "create_document",
        "rename_document",
        "delete_document",
        "save_note",
        "update_note",
        "delete_note",
        "create_email_draft",
        "update_email_draft",
        "delete_email_draft",
        "create_expense_draft_item",
        "update_expense_draft_item",
        "delete_expense_draft_item",
    }
)


def draft_and_crud_tools(db):
    def create(table, prefix, **fields):
        rows = db.setdefault(table, [])
        used = {r["id"] for r in rows}
        i = len(used) + 1
        while f"{prefix}_{i:03}" in used:
            i += 1
        row = dict(id=f"{prefix}_{i:03}", **fields)
        rows.append(row)
        return {"ok": True, "record": copy.deepcopy(row)}

    def update(table, identifier, changes):
        for row in db.get(table, []):
            if (
                row["id"] == identifier
                and not row.get("deleted")
                and row.get("status") != "cancelled"
            ):
                row.update(changes)
                return {"ok": True, "record": copy.deepcopy(row)}
        return {"ok": False, "error": "目标记录不存在或已删除"}

    def valid_recipients(ids):
        known = {c["id"] for c in db["contacts"]} | {db["current_user"]["id"]}
        return set(ids) <= known and len(set(ids)) == len(ids)

    def create_meeting(
        title: str, start_time: str, duration_min: int, room: str, attendees: list[str]
    ) -> dict:
        """Schedule a meeting at local ISO datetime. Use contact IDs for attendees."""
        if not title.strip() or duration_min <= 0 or not valid_recipients(attendees):
            return {"ok": False, "error": "请核对标题、时长及参会人"}
        when = datetime.fromisoformat(start_time).isoformat()
        return create(
            "events",
            "evt",
            title=title,
            start_time=when,
            duration_min=duration_min,
            room=room,
            attendees=list(dict.fromkeys([db["current_user"]["id"], *attendees])),
            status="scheduled",
        )

    def cancel_meeting(event_id: str) -> dict:
        """Cancel one scheduled meeting occurrence by ID."""
        return update("events", event_id, {"status": "cancelled"})

    def create_document(title: str, summary: str = "") -> dict:
        """Create a document in the caller's workspace."""
        if not title.strip():
            return {"ok": False, "error": "缺少文档名"}
        return create(
            "docs",
            "doc",
            title=title,
            owner=db["current_user"]["id"],
            summary=summary,
            deleted=False,
        )

    def rename_document(document_id: str, title: str) -> dict:
        """Change the title of an existing document by ID."""
        if not title.strip():
            return {"ok": False, "error": "缺少文档名"}
        return update("docs", document_id, {"title": title})

    def list_notes() -> dict:
        """List personal notes with one-based positions and text."""
        return {
            "ok": True,
            "notes": [
                {"position": i, "text": t} for i, t in enumerate(db.get("notes", []), 1)
            ],
        }

    def change_note(position, expected_text, replacement):
        notes = db.get("notes", [])
        if not 1 <= position <= len(notes) or notes[position - 1] != expected_text:
            return {"ok": False, "error": "位置或原文不符，请重新读取备忘"}
        if replacement is None:
            notes.pop(position - 1)
        else:
            notes[position - 1] = replacement
        return {"ok": True, "position": position}

    def update_note(position: int, expected_text: str, text: str) -> dict:
        """Replace a personal note at its listed position after checking the original text."""
        return change_note(position, expected_text, text)

    def delete_note(position: int, expected_text: str) -> dict:
        """Delete a personal note at its listed position after checking the original text."""
        return change_note(position, expected_text, None)

    def list_email_drafts() -> dict:
        """List unsent email drafts with their IDs, recipients, subjects and bodies."""
        return {
            "ok": True,
            "drafts": copy.deepcopy(
                [r for r in db.get("drafts", []) if not r.get("deleted")]
            ),
        }

    def create_email_draft(subject: str, body: str, to_ids: list[str]) -> dict:
        """Create an unsent email draft addressed to contact IDs."""
        if not valid_recipients(to_ids):
            return {"ok": False, "error": "收件人无效"}
        return create(
            "drafts",
            "draft",
            subject=subject,
            body=body,
            to_ids=list(to_ids),
            deleted=False,
        )

    def update_email_draft(
        draft_id: str,
        subject: str | None = None,
        body: str | None = None,
        to_ids: list[str] | None = None,
    ) -> dict:
        """Edit the supplied fields of an unsent draft. Null leaves a field unchanged."""
        if to_ids is not None and not valid_recipients(to_ids):
            return {"ok": False, "error": "收件人无效"}
        changes = {
            k: v
            for k, v in dict(subject=subject, body=body, to_ids=to_ids).items()
            if v is not None
        }
        return update("drafts", draft_id, changes)

    def delete_email_draft(draft_id: str) -> dict:
        """Discard an unsent email draft by ID."""
        return update("drafts", draft_id, {"deleted": True})

    def valid_amount(amount):
        return (
            math.isfinite(amount)
            and amount > 0
            and Decimal(str(amount)).normalize().as_tuple().exponent >= -2
        )

    def list_expense_draft_items(month: str) -> dict:
        """List unsubmitted expense items for an ISO month (YYYY-MM)."""
        return {
            "ok": True,
            "items": copy.deepcopy(
                [
                    r
                    for r in db.get("expense_drafts", [])
                    if r["month"] == month and not r.get("deleted")
                ]
            ),
        }

    def create_expense_draft_item(month: str, category: str, amount: float) -> dict:
        """Add one expense to the caller's unsubmitted monthly draft, in yuan."""
        if (
            not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month)
            or not category.strip()
            or not valid_amount(amount)
        ):
            return {"ok": False, "error": "检查月份、类别及金额（最多两位小数）"}
        return create(
            "expense_drafts",
            "item",
            month=month,
            category=category,
            amount=amount,
            deleted=False,
        )

    def update_expense_draft_item(
        item_id: str, category: str | None = None, amount: float | None = None
    ) -> dict:
        """Edit the category or amount of one unsubmitted expense item by ID."""
        if (amount is not None and not valid_amount(amount)) or (
            category is not None and not category.strip()
        ):
            return {"ok": False, "error": "检查类别及金额"}
        return update(
            "expense_drafts",
            item_id,
            {
                k: v
                for k, v in dict(category=category, amount=amount).items()
                if v is not None
            },
        )

    def delete_expense_draft_item(item_id: str) -> dict:
        """Discard one expense item from an unsubmitted draft."""
        return update("expense_drafts", item_id, {"deleted": True})

    return {
        fn.__name__: Tool(fn)
        for fn in (
            create_meeting,
            cancel_meeting,
            create_document,
            rename_document,
            list_notes,
            update_note,
            delete_note,
            list_email_drafts,
            create_email_draft,
            update_email_draft,
            delete_email_draft,
            list_expense_draft_items,
            create_expense_draft_item,
            update_expense_draft_item,
            delete_expense_draft_item,
        )
    }
