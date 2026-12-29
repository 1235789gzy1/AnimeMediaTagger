from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import MediaContent, TaskItem
from ..services.auth import require_admin
from ..services.inference import inference_manager
from ..services.scanner import run_orphan_gc
from ..services.task_manager import task_manager

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


@router.get("/stats")
def get_task_stats(db: Session = Depends(get_db)):
    return {**task_manager.queue_stats(db), "device_info": inference_manager.get_device_info(db)}


@router.post("/pause")
def pause_queue():
    task_manager.set_paused(True)
    return {"ok": True, "paused": True}


@router.post("/resume")
def resume_queue():
    task_manager.set_paused(False)
    return {"ok": True, "paused": False}


@router.post("/retry-failed")
def retry_failed_tasks(db: Session = Depends(get_db)):
    rows = db.query(TaskItem).filter(TaskItem.status == "failed").all()
    for r in rows:
        r.status = "queued"
        r.attempts = 0
        r.leased_by = None
        r.error_message = None
    db.commit()
    return {"ok": True, "requeued": len(rows)}


@router.post("/enqueue-pending")
def enqueue_all_pending(priority: int = Query(50), db: Session = Depends(get_db)):
    """Enqueue any pending/untagged MediaContent items that aren't already in the queue."""
    pending = (
        db.query(MediaContent.content_hash)
        .filter(MediaContent.status == "pending", MediaContent.orphaned_at.is_(None))
        .all()
    )
    active_hashes = {
        r[0]
        for r in db.query(TaskItem.content_hash).filter(TaskItem.status.in_(["queued", "leased"])).all()
    }
    added = 0
    for (h,) in pending:
        if h not in active_hashes:
            db.add(TaskItem(content_hash=h, task_type="full_infer", priority=priority, status="queued"))
            added += 1
    db.commit()
    return {"ok": True, "enqueued": added}


@router.post("/gc-orphans", dependencies=[Depends(require_admin)])
def trigger_orphan_gc(force_all: bool = Query(False), db: Session = Depends(get_db)):
    return run_orphan_gc(db, force_all=force_all)
