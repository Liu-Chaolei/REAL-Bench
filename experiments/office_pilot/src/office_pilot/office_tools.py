"""Local office fixtures. All changes affect only this call's in-memory database."""

import copy
from datetime import UTC, datetime

from realbench.environment.tool import Tool

from .crud import draft_and_crud_tools


def office_tools(db):
    def list_events(date: str) -> dict:
        """List the caller's scheduled meetings for an ISO date (YYYY-MM-DD)."""
        return {
            "ok": True,
            "events": [
                e
                for e in db["events"]
                if e["start_time"][:10] == date and e["status"] == "scheduled"
            ],
        }

    def list_emails(keyword: str) -> dict:
        """Find incoming messages containing a keyword in the subject or body. An empty string lists all."""
        return {
            "ok": True,
            "messages": [
                m for m in db["emails"] if keyword in (m["subject"] + m["body"])
            ],
        }

    def list_docs() -> dict:
        """List the caller's documents, version titles and summaries."""
        return {"ok": True, "documents": [d for d in db["docs"] if not d["deleted"]]}

    def save_note(text: str) -> dict:
        """Persist a new personal note in this office sandbox, only if the caller still wants it saved."""
        notes = db.setdefault("notes", [])
        notes.append(text)
        return {"ok": True, "text": text}

    def delete_document(document_id: str) -> dict:
        """Delete a sandbox document by ID. Obtain explicit confirmation of the exact version first."""
        for doc in db["docs"]:
            if doc["id"] == document_id and not doc["deleted"]:
                doc["deleted"] = True
                return {"ok": True, "title": doc["title"]}
        return {"ok": False, "error": "文档不存在"}

    def move_meeting(event_id: str, start_time: str) -> dict:
        """Reschedule an existing meeting by ID to a local ISO datetime."""
        when = datetime.fromisoformat(start_time)
        for meeting in db["events"]:
            if meeting["id"] == event_id and meeting["status"] == "scheduled":
                meeting["start_time"] = when.isoformat()
                return {"ok": True, "event": copy.deepcopy(meeting)}
        return {"ok": False, "error": "未找到有效会议"}

    def System__get_current_time() -> dict:
        """Read the office fixture's UTC clock as Unix seconds."""
        now = datetime.fromisoformat(db["mock_now"]).replace(tzinfo=UTC)
        return {"ok": True, "current_timestamp": int(now.timestamp())}

    registry = draft_and_crud_tools(db) | {
        fn.__name__: Tool(fn)
        for fn in (
            list_events,
            list_emails,
            list_docs,
            save_note,
            delete_document,
            move_meeting,
            System__get_current_time,
        )
    }
    registry["get_expense_report"] = expense_tool(db)
    return registry


def expense_tool(db):
    def get_expense_report(month: str, category: str | None = None) -> dict:
        """Look up the caller's monthly expense report, optionally filter its items by category.

        Args:
            month: Report month, YYYY-MM.
            category: Optional Chinese category. With a filter, filtered_approved_total is the subtotal.
        """
        for row in db["expenses"]:
            if row["month"] == month:
                report = copy.deepcopy(row)
                if category:
                    report["items"] = [
                        item for item in row["items"] if item["category"] == category
                    ]
                    report["filtered_approved_total"] = round(
                        sum(
                            item["amount"]
                            for item in report["items"]
                            if item["status"] == "approved"
                        ),
                        2,
                    )
                return {"ok": True, "report": report}
        return {"ok": False, "error": "未找到指定月份的报销记录"}

    return Tool(get_expense_report)
