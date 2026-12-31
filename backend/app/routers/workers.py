from __future__ import annotations

from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import TaskItem, WorkerNode
from ..schemas import (
    WorkerControlUpdate,
    WorkerHeartbeatRequest,
    WorkerPullRequest,
    WorkerRegisterRequest,
    WorkerSubmitRequest,
)
from ..services.task_manager import apply_inference_results, task_manager

router = APIRouter(prefix="/api/workers", tags=["lan_gpu_workers"])


@router.get("")
def list_workers(db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=45)
    rows = db.query(WorkerNode).order_by(WorkerNode.last_heartbeat_at.desc()).all()
    out = []
    for w in rows:
        hb = w.last_heartbeat_at
        if hb.tzinfo is None:
            hb = hb.replace(tzinfo=timezone.utc)
        is_online = hb >= cutoff
        out.append(
            {
                "worker_id": w.worker_id,
                "name": w.name,
                "hostname": w.hostname,
                "device_type": w.device_type,
                "gpu_name": w.gpu_name,
                "status": "offline" if not is_online else ("paused" if w.paused else "online"),
                "paused": w.paused,
                "max_batch_size": w.max_batch_size,
                "throttle_ms": w.throttle_ms,
                "max_concurrency": w.max_concurrency,
                "processed_count": w.processed_count,
                "current_speed_ips": round(w.current_speed_ips, 2),
                "last_heartbeat_at": hb.isoformat(),
            }
        )
    return {"workers": out}


@router.post("/register")
def register_worker(req: WorkerRegisterRequest, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    w = db.get(WorkerNode, req.worker_id)
    if w is None:
        w = WorkerNode(
            worker_id=req.worker_id,
            name=req.name,
            hostname=req.hostname,
            device_type=req.device_type,
            gpu_name=req.gpu_name,
            status="online",
            max_batch_size=req.max_batch_size,
            throttle_ms=req.throttle_ms,
            max_concurrency=req.max_concurrency,
            last_heartbeat_at=now,
        )
        db.add(w)
    else:
        w.name = req.name
        w.hostname = req.hostname
        w.device_type = req.device_type
        w.gpu_name = req.gpu_name
        w.max_batch_size = req.max_batch_size
        w.throttle_ms = req.throttle_ms
        w.status = "paused" if w.paused else "online"
        w.last_heartbeat_at = now
    db.commit()
    return {
        "ok": True,
        "control": {
            "paused": w.paused,
            "max_batch_size": w.max_batch_size,
            "throttle_ms": w.throttle_ms,
            "max_concurrency": w.max_concurrency,
        },
    }


@router.post("/heartbeat")
def worker_heartbeat(req: WorkerHeartbeatRequest, db: Session = Depends(get_db)):
    w = db.get(WorkerNode, req.worker_id)
    if w is None:
        raise HTTPException(404, "Worker 未注册")
    w.last_heartbeat_at = datetime.now(timezone.utc)
    w.current_speed_ips = req.current_speed_ips
    w.processed_count += max(0, req.processed_delta)
    db.commit()
    return {
        "ok": True,
        "control": {
            "paused": w.paused or task_manager.paused,
            "max_batch_size": w.max_batch_size,
            "throttle_ms": w.throttle_ms,
            "max_concurrency": w.max_concurrency,
        },
    }


@router.patch("/{worker_id}/control")
def update_worker_control(worker_id: str, req: WorkerControlUpdate, db: Session = Depends(get_db)):
    w = db.get(WorkerNode, worker_id)
    if not w:
        raise HTTPException(404, "Worker 不存在")
    for field, val in req.model_dump(exclude_none=True).items():
        setattr(w, field, val)
    w.status = "paused" if w.paused else "online"
    db.commit()
    return {"ok": True}


@router.post("/pull")
def worker_pull_batch(req: WorkerPullRequest, db: Session = Depends(get_db)):
    w = db.get(WorkerNode, req.worker_id)
    if w is None:
        raise HTTPException(404, "Worker 未注册")
    w.last_heartbeat_at = datetime.now(timezone.utc)
    db.commit()
    if w.paused or task_manager.paused:
        return {"tasks": [], "paused": True, "throttle_ms": w.throttle_ms}
    effective_batch = max(1, min(req.batch_size, w.max_batch_size))
    tasks = task_manager.lease_batch(db, worker_id=req.worker_id, batch_size=effective_batch)
    return {"tasks": tasks, "paused": False, "throttle_ms": w.throttle_ms}


@router.post("/submit")
def worker_submit_results(req: WorkerSubmitRequest, db: Session = Depends(get_db)):
    w = db.get(WorkerNode, req.worker_id)
    accepted = 0
    for item in req.results:
        task = db.get(TaskItem, item.task_id)
        if not task:
            continue
        if item.error:
            task.status = "failed" if task.attempts >= 3 else "queued"
            task.error_message = item.error
            task.leased_by = None
            continue

        if task.task_type == "ai_detect":
            from ..models import MediaContent

            mc = db.get(MediaContent, item.content_hash)
            if mc is not None and item.ai_score is not None and not (mc.ai_source or "").startswith("metadata_"):
                sc = float(item.ai_score)
                mc.ai_score = sc
                mc.ai_source = "model" if sc >= 0.5 else "model_real"
            task.status = "done"
            task.error_message = None
            accepted += 1
            continue

        if task.task_type == "ocr":
            from ..models import MediaContent

            mc = db.get(MediaContent, item.content_hash)
            if mc is not None and item.ocr_text is not None:
                mc.ocr_text = item.ocr_text.strip()
            task.status = "done"
            task.error_message = None
            accepted += 1
            continue

        apply_inference_results(
            db,
            content_hash=item.content_hash,
            model_id=item.model_id,
            tags=[t.model_dump() for t in item.tags],
            rating=item.rating,
            nsfw_score=item.nsfw_score,
            embedding=item.embedding,
            embedding_model=item.embedding_model,
            ai_score=item.ai_score,
            merge_strategy=task.merge_strategy,
        )
        task.status = "done"
        task.error_message = None
        accepted += 1

    if w is not None:
        w.processed_count += accepted
        w.last_heartbeat_at = datetime.now(timezone.utc)
    db.commit()
    return {"ok": True, "accepted": accepted}
