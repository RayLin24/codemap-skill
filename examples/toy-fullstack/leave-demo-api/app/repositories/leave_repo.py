from __future__ import annotations

TABLE = "leave_requests"


class LeaveRepository:
    def find_by_id(self, db, leave_id: int) -> dict | None:
        sql = "SELECT id, employee, days, status FROM leave_requests WHERE id = :id"
        return db.fetch_one(sql, {"id": leave_id})

    def insert_request(self, db, employee: str, days: int, status: str) -> int:
        sql = "INSERT INTO leave_requests (employee, days, status) VALUES (:employee, :days, :status)"
        return db.execute(sql, {"employee": employee, "days": days, "status": status})

    def update_status(self, db, leave_id: int, status: str) -> None:
        sql = "UPDATE leave_requests SET status = :status WHERE id = :id"
        db.execute(sql, {"id": leave_id, "status": status})
