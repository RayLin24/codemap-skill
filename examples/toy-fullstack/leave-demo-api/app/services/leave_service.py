from __future__ import annotations

import httpx
from app.repositories.leave_repo import LeaveRepository

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"

MAX_SINGLE_LEAVE_DAYS = 15


class LeaveService:
    def __init__(self) -> None:
        self.repo = LeaveRepository()

    def submit_leave(self, db, employee: str, days: int) -> dict:
        if days <= 0 or days > MAX_SINGLE_LEAVE_DAYS:
            raise ValueError("invalid leave days")
        req_id = self.repo.insert_request(db, employee, days, STATUS_PENDING)
        return {"id": req_id, "status": STATUS_PENDING}

    def get_leave(self, db, leave_id: int) -> dict | None:
        return self.repo.find_by_id(db, leave_id)

    def approve_leave(self, db, leave_id: int, approved: bool) -> dict:
        row = self.repo.find_by_id(db, leave_id)
        if not row:
            raise LookupError("leave request not found")
        if row.get("status") != STATUS_PENDING:
            raise RuntimeError("already processed")
        next_status = STATUS_APPROVED if approved else STATUS_REJECTED
        self.repo.update_status(db, leave_id, next_status)
        self._notify_result(leave_id, next_status)
        return {"id": leave_id, "status": next_status}

    def _notify_result(self, leave_id: int, status: str) -> None:
        httpx.post("https://notify.example.invalid/webhook", json={"id": leave_id, "status": status})
