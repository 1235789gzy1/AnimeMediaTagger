from __future__ import annotations

import threading
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..database import SessionLocal, get_db
from ..models import FileLocation, MediaContent, ScanRoot, Volume
from ..schemas import MountDeviceRequest, NotifyPathRequest, ScanRootCreate, ScanRootUpdate, ScanTriggerRequest, UnmountDeviceRequest
from ..services.auth import require_admin
from ..services.dedup import is_path_protected
from ..services.devices import browse_directory, list_block_devices, mount_external_device, unmount_external_device
from ..services.ocr import ocr_engine
from ..services.runtime_settings import get_setting
from ..services.scanner import ingest_single_file, normalize_path, prune_untracked_locations, refresh_volume_online_status, run_scan_roots, scan_state
from ..services.watcher import watcher_manager

router = APIRouter(prefix="/api/scan", tags=["scan_and_devices"])
_ocr_job = {"running": False, "processed": 0, "total": 0, "matched": 0, "message": ""}


@router.get("/roots")
def list_scan_roots(
    library_type: str = Query("all", description="anime | meme | all"),
    db: Session = Depends(get_db),
):
    refresh_volume_online_status(db)
    q = db.query(ScanRoot)
    lt = (library_type or "all").strip().lower()
    if lt in ("anime", "meme"):
        q = q.filter(ScanRoot.library_type == lt)
    roots = q.order_by(ScanRoot.included.desc(), ScanRoot.id.asc()).all()
    vols = {v.id: v for v in db.query(Volume).all()}
    out = []
    for r in roots:
        v = vols.get(r.volume_id) if r.volume_id else None
        out.append(
            {
                "id": r.id,
                "path": r.path,
                "label": r.label or Path(r.path).name,
                "library_type": getattr(r, "library_type", "anime") or "anime",
                "included": r.included,
                "is_protected": r.is_protected,
                "scan_subdirs": r.scan_subdirs,
                "participate_dedup": r.participate_dedup,
                "watch_enabled": r.watch_enabled,
                "ocr_enabled": bool(getattr(r, "ocr_enabled", False)),
                "ignore_patterns": r.ignore_patterns,
                "exists": Path(r.path).exists(),
                "volume_name": v.name if v else "",
                "volume_online": v.is_online if v else Path(r.path).exists(),
            }
        )
    return {"roots": out, "volumes": [
        {
            "id": v.id,
            "name": v.name,
            "mount_point": v.mount_point,
            "fs_type": v.fs_type,
            "is_removable": v.is_removable,
            "is_online": v.is_online,
            "last_seen_at": v.last_seen_at.isoformat() if v.last_seen_at else "",
        }
        for v in vols.values()
    ]}


@router.post("/roots", dependencies=[Depends(require_admin)])
def create_scan_root(req: ScanRootCreate, db: Session = Depends(get_db)):
    norm_p = normalize_path(req.path.strip())
    lib_type = "meme" if (req.library_type or "").strip().lower() == "meme" else "anime"
    existing = db.query(ScanRoot).filter(ScanRoot.path.in_([req.path.strip(), norm_p])).first()
    if existing:
        if (existing.library_type or "anime") != lib_type:
            other = "表情包库" if existing.library_type == "meme" else "主图库"
            raise HTTPException(400, f"该目录已在「{other}」中注册，请先从{other}移除再添加")
        raise HTTPException(400, "该目录已在扫描列表中")
    root = ScanRoot(
        path=norm_p,
        label=req.label.strip() or Path(norm_p).name,
        library_type=lib_type,
        included=req.included,
        is_protected=req.is_protected,
        scan_subdirs=req.scan_subdirs,
        participate_dedup=req.participate_dedup,
        watch_enabled=req.watch_enabled,
        ocr_enabled=True if lib_type == "meme" else req.ocr_enabled,
        ignore_patterns=req.ignore_patterns,
    )
    db.add(root)
    db.commit()
    db.refresh(root)
    if not root.included:
        prune_untracked_locations(db, target_prefix=root.path)
    watcher_manager.reload_watches()
    return {"ok": True, "id": root.id, "library_type": lib_type}


@router.patch("/roots/{root_id}", dependencies=[Depends(require_admin)])
def update_scan_root(root_id: int, req: ScanRootUpdate, db: Session = Depends(get_db)):
    root = db.get(ScanRoot, root_id)
    if not root:
        raise HTTPException(404, "扫描目录不存在")
    for field, val in req.model_dump(exclude_none=True).items():
        setattr(root, field, val)
    db.commit()
    if not root.included:
        prune_untracked_locations(db, target_prefix=root.path)
    watcher_manager.reload_watches()
    return {"ok": True}


@router.delete("/roots/{root_id}", dependencies=[Depends(require_admin)])
def delete_scan_root(root_id: int, db: Session = Depends(get_db)):
    root = db.get(ScanRoot, root_id)
    if not root:
        raise HTTPException(404, "扫描目录不存在")
    removed_path = root.path
    db.delete(root)
    db.commit()
    removed_locs = prune_untracked_locations(db, target_prefix=removed_path)
    watcher_manager.reload_watches()
    return {"ok": True, "removed_locations": removed_locs}


@router.delete("/volumes/{volume_id}", dependencies=[Depends(require_admin)])
def remove_volume_records(
    volume_id: int,
    purge_immediately: bool = Query(False, description="True=立即彻底删除该卷独有的 Tag/向量/缩略图/哈希缓存；False=进入孤立保留窗口"),
    db: Session = Depends(get_db),
):
    """Remove a volume's records, optionally purging all of its exclusive tags, vectors, thumbnails & hashes immediately."""
    vol = db.get(Volume, volume_id)
    if not vol:
        raise HTTPException(404, "存储卷不存在")
    locs = db.query(FileLocation).filter(FileLocation.volume_id == volume_id).all()
    hashes = {l.content_hash for l in locs}
    for l in locs:
        db.delete(l)
    # Also detach any ScanRoot pointing to this volume
    db.query(ScanRoot).filter(ScanRoot.volume_id == volume_id).update({"volume_id": None})
    db.delete(vol)
    db.flush()

    from ..services.scanner import _mark_orphaned_if_unreferenced, run_orphan_gc

    for h in hashes:
        _mark_orphaned_if_unreferenced(db, h)
    db.commit()

    purged = 0
    if purge_immediately:
        gc_res = run_orphan_gc(db, force_all=True)
        purged = int(gc_res.get("purged", 0))
    return {"ok": True, "removed_locations": len(locs), "purged_contents": purged}


@router.post("/start")
def start_scan(req: ScanTriggerRequest):
    spec = {
        "root_ids": req.root_ids,
        "enqueue_untagged": req.enqueue_untagged,
        "priority": req.priority,
        "library_type": req.library_type,
    }
    if scan_state.is_scanning:
        added, qlen = scan_state.enqueue_scan(spec)
        if added:
            return {"ok": True, "queued": True, "message": f"当前有扫描任务正在运行，已加入扫描队列（待执行 {qlen} 项），完成后自动开始！"}
        return {"ok": True, "queued": True, "message": "该扫描任务已在队列中等待执行"}
    t = threading.Thread(
        target=run_scan_roots,
        kwargs=spec,
        daemon=True,
    )
    t.start()
    return {"ok": True, "queued": False, "message": "扫描任务已启动"}


@router.get("/status")
def get_scan_status(library_type: str = Query("all", description="anime | meme | all")):
    snap = scan_state.snapshot(scope=library_type)
    # Hide main library watched_paths from meme frontend for strict privacy isolation
    if (library_type or "").strip().lower() == "meme":
        return snap
    return {**snap, "watcher": watcher_manager.status()}


@router.post("/notify")
def notify_new_files(req: NotifyPathRequest, db: Session = Depends(get_db)):
    """Webhook endpoint for external user-written Apps or upload scripts to immediately ingest new files."""
    results = []
    for p in req.paths:
        res = ingest_single_file(db, p, enqueue_if_untagged=True, priority=req.priority)
        results.append({"path": p, **res})
    return {"ok": True, "results": results}


@router.get("/browse")
def api_browse_directory(path: str = Query("")):
    return browse_directory(path)


@router.get("/devices")
def api_list_devices():
    return list_block_devices()


@router.post("/devices/mount", dependencies=[Depends(require_admin)])
def api_mount_device(req: MountDeviceRequest, db: Session = Depends(get_db)):
    res = mount_external_device(req.device_path, req.mount_name, req.read_only)
    if res.get("ok"):
        refresh_volume_online_status(db)
    return res


@router.post("/devices/unmount", dependencies=[Depends(require_admin)])
def api_unmount_device(req: UnmountDeviceRequest, db: Session = Depends(get_db)):
    res = unmount_external_device(req.mount_point)
    if res.get("ok"):
        refresh_volume_online_status(db)
    return res


@router.get("/ocr-status")
def get_ocr_status(db: Session = Depends(get_db)):
    from sqlalchemy import func
    from ..models import TaskItem

    pending = (
        db.query(func.count(TaskItem.id))
        .filter(TaskItem.task_type == "ocr", TaskItem.status.in_(["queued", "leased"]))
        .scalar()
        or 0
    )
    if pending > 0:
        done_cnt = (
            db.query(func.count(TaskItem.id))
            .filter(TaskItem.task_type == "ocr", TaskItem.status == "done")
            .scalar()
            or 0
        )
        return {
            "running": True,
            "processed": int(done_cnt),
            "total": int(done_cnt + pending),
            "matched": int(_ocr_job.get("matched", 0)),
            "message": f"OCR 识字任务已派发至局域网 GPU Worker 队列（剩余 {pending} 张）...",
        }
    return dict(_ocr_job)


@router.post("/run-ocr", dependencies=[Depends(require_admin)])
def trigger_ocr_backfill(
    dir_prefix: str = Query("", description="指定目录运行 OCR；留空则扫描所有已开启 ocr_enabled 的目录"),
    library_type: str = Query("", description="可选按 anime | meme 过滤 OCR 目录"),
    force_rescan: bool = Query(False),
    db: Session = Depends(get_db),
):
    from sqlalchemy import or_
    from ..models import TaskItem

    target_dirs: list[str] = []
    if dir_prefix.strip():
        target_dirs = [normalize_path(dir_prefix.strip())]
    else:
        rq = db.query(ScanRoot).filter(ScanRoot.included == True, ScanRoot.ocr_enabled == True)
        if library_type.strip().lower() in ("anime", "meme"):
            rq = rq.filter(ScanRoot.library_type == library_type.strip().lower())
        roots = rq.all()
        target_dirs = [normalize_path(r.path) for r in roots]

    if not target_dirs:
        raise HTTPException(400, "请先在扫描列表中为表情包/搞笑目录开启「OCR 识字」开关，或指定一个目录。")

    # Filter directly in SQL by target_dirs prefixes to avoid loading 280k+ unrelated rows!
    dir_clauses = [FileLocation.file_path.ilike(f"{d}%") for d in target_dirs]
    q = (
        db.query(MediaContent.content_hash)
        .join(FileLocation, FileLocation.content_hash == MediaContent.content_hash)
        .filter(
            FileLocation.is_deleted == False,
            MediaContent.status != "incomplete",
            or_(*dir_clauses),
        )
        .distinct()
    )
    if not force_rescan:
        q = q.filter(or_(MediaContent.ocr_text.is_(None), MediaContent.ocr_text == ""))

    target_hashes = [h for (h,) in q.all()]
    existing_q = {
        h
        for (h,) in db.query(TaskItem.content_hash)
        .filter(TaskItem.task_type == "ocr", TaskItem.status.in_(["queued", "leased"]))
        .all()
    }
    to_add = [h for h in target_hashes if h not in existing_q]
    for i in range(0, len(to_add), 2000):
        batch_rows = [
            TaskItem(
                content_hash=h,
                task_type="ocr",
                model_id="rapidocr-v4",
                priority=65,
                status="queued",
            )
            for h in to_add[i : i + 2000]
        ]
        db.bulk_save_objects(batch_rows)
        db.commit()

    return {
        "ok": True,
        "queued": len(to_add),
        "message": f"已将 {len(to_add)} 张图片的 OCR 识字任务加入队列，交由局域网 GPU 节点高速处理（NAS 零 CPU 占用）！",
    }
