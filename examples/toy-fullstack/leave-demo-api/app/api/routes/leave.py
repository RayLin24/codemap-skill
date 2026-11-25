from __future__ import annotations

from fastapi import APIRouter, Depends
from app.services.leave_service import LeaveService

router = APIRouter(prefix="/leaves", tags=["请假管理"])
service = LeaveService()


def get_current_user() -> dict:
    return {"username": "demo-user"}


def get_db():
    return None


@router.post("")
def create_leave(payload: dict, user: dict = Depends(get_current_user), db=Depends(get_db)):
    return service.submit_leave(db, user["username"], int(payload.get("days", 1)))


@router.get("/{leave_id}")
def get_leave_detail(leave_id: int, db=Depends(get_db)):
    return service.get_leave(db, leave_id)


@router.post("/{leave_id}/approve")
def approve_leave(leave_id: int, payload: dict, db=Depends(get_db)):
    return service.approve_leave(db, leave_id, bool(payload.get("approved", True)))
