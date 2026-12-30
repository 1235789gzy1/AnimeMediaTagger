from __future__ import annotations

import os
import signal
import threading
import time
from pathlib import Path
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import FileLocation, MediaContent, MediaTag, TagAlias, Volume
from ..schemas import SettingsUpdateRequest
from ..services.auth import require_admin
from ..services.inference import inference_manager
from ..services.runtime_settings import get_all_settings, get_setting, update_settings
from ..services.scanner import refresh_volume_online_status
from ..services.tag_dict import search_builtin_dictionary
from ..services.vector_store import vector_store

router = APIRouter(prefix="/api/settings", tags=["settings"])


class TagAliasCreate(BaseModel):
    tag_en: str
    alias_zh: str
    category: str = "character"


@router.get("")
def read_settings(db: Session = Depends(get_db)):
    return {"values": get_all_settings(db)}


@router.put("", dependencies=[Depends(require_admin)])
def save_settings(req: SettingsUpdateRequest, db: Session = Depends(get_db)):
    updated = update_settings(db, req.values)
    if any(k in req.values for k in ("local_infer_device", "local_cpu_threads", "local_gpu_mem_limit_mb")):
        inference_manager.clear_sessions()
    return {"ok": True, "values": updated}


@router.get("/tag-aliases")
def list_tag_aliases(q: str = Query(""), limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db)):
    query = db.query(TagAlias).filter(TagAlias.is_custom == True)
    if q.strip():
        s = f"%{q.strip()}%"
        query = query.filter((TagAlias.alias_zh.ilike(s)) | (TagAlias.tag_en.ilike(s)))
    custom_rows = query.order_by(TagAlias.id.desc()).limit(limit).all()
    items = [
        {
            "id": r.id,
            "tag_en": r.tag_en,
            "alias_zh": r.alias_zh,
            "category": r.category,
            "is_custom": True,
        }
        for r in custom_rows
    ]
    if len(items) < limit:
        seen = {x["tag_en"] for x in items}
        for b in search_builtin_dictionary(q, limit=limit - len(items) + 20):
            if b["tag_en"] not in seen:
                items.append(b)
                if len(items) >= limit:
                    break
    return {"aliases": items}


@router.post("/tag-aliases", dependencies=[Depends(require_admin)])
def add_tag_alias(req: TagAliasCreate, db: Session = Depends(get_db)):
    row = TagAlias(
        tag_en=req.tag_en.strip().lower().replace(" ", "_"),
        alias_zh=req.alias_zh.strip(),
        category=req.category.strip() or "character",
        is_custom=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"ok": True, "id": row.id}


@router.delete("/tag-aliases/{alias_id}", dependencies=[Depends(require_admin)])
def delete_tag_alias(alias_id: int, db: Session = Depends(get_db)):
    row = db.get(TagAlias, alias_id)
    if row:
        db.delete(row)
        db.commit()
    return {"ok": True}


@router.get("/meme-config")
def get_meme_frontend_config(db: Session = Depends(get_db)):
    """Public config endpoint for standalone frontend-meme (returns isolated meme folders & OCR-enabled roots)."""
    from ..models import ScanRoot

    meme_roots = (
        db.query(ScanRoot)
        .filter(ScanRoot.included == True, ScanRoot.library_type == "meme")
        .order_by(ScanRoot.id.asc())
        .all()
    )
    ocr_roots = [
        r.path
        for r in db.query(ScanRoot).filter(ScanRoot.included == True, ScanRoot.ocr_enabled == True).all()
    ]
    return {"meme_dirs": [r.path for r in meme_roots], "ocr_roots": ocr_roots}


_THUMB_STATS_CACHE: dict[str, tuple[float, int, int]] = {}
_THUMB_SCAN_RUNNING: set[str] = set()


def _bg_scan_thumb_dir(thumb_dir_str: str) -> None:
    try:
        count = 0
        total_bytes = 0
        if os.path.isdir(thumb_dir_str):
            stack = [thumb_dir_str]
            while stack:
                cur = stack.pop()
                try:
                    with os.scandir(cur) as it:
                        for entry in it:
                            try:
                                if entry.is_dir(follow_symlinks=False):
                                    stack.append(entry.path)
                                elif entry.name.endswith(".webp"):
                                    count += 1
                                    total_bytes += entry.stat(follow_symlinks=False).st_size
                            except OSError:
                                continue
                except OSError:
                    continue
        _THUMB_STATS_CACHE[thumb_dir_str] = (time.monotonic(), count, total_bytes)
    finally:
        _THUMB_SCAN_RUNNING.discard(thumb_dir_str)


def _get_thumb_stats_nonblocking(thumb_dir: Path, force: bool = False) -> tuple[int, int, bool]:
    """Return cached thumbnail count/bytes instantaneously and refresh 270k+ files asynchronously in background."""
    key = str(thumb_dir)
    now = time.monotonic()
    cached = _THUMB_STATS_CACHE.get(key)
    stale = force or not cached or (now - cached[0]) >= 600.0
    if stale and key not in _THUMB_SCAN_RUNNING:
        _THUMB_SCAN_RUNNING.add(key)
        threading.Thread(target=_bg_scan_thumb_dir, args=(key,), daemon=True, name="amt-thumb-stats").start()
    if cached:
        return cached[1], cached[2], (key in _THUMB_SCAN_RUNNING)
    return -1, 0, True


@router.get("/storage-stats")
def get_storage_stats(refresh: bool = False, db: Session = Depends(get_db)):
    """Inspect Tag / Vector / Thumbnail cache footprint and per-volume breakdown for cleanup."""
    from sqlalchemy import text

    refresh_volume_online_status(db)
    total_contents = db.query(func.count(MediaContent.content_hash)).scalar() or 0
    orphaned_contents = db.query(func.count(MediaContent.content_hash)).filter(MediaContent.orphaned_at.is_not(None)).scalar() or 0
    total_locations = db.query(func.count(FileLocation.id)).filter(FileLocation.is_deleted == False).scalar() or 0
    total_vectors = db.query(func.count(MediaContent.content_hash)).filter(MediaContent.embedding_blob.is_not(None)).scalar() or 0

    # Fast O(1) approximate count for 10M+ media_tags on PostgreSQL (0.2ms instead of 2s full scan)
    total_tags = 0
    try:
        if db.bind and db.bind.dialect.name == "postgresql":
            est = db.execute(text("SELECT reltuples::bigint FROM pg_class WHERE relname = 'media_tags'")).scalar()
            if est and int(est) > 0:
                total_tags = int(est)
    except Exception:
        total_tags = 0
    if total_tags <= 0:
        total_tags = db.query(func.count(MediaTag.id)).scalar() or 0

    cache_dir = Path(get_setting(db, "cache_dir"))
    thumb_dir = cache_dir / "thumbs"
    thumb_count, thumb_bytes, thumb_scanning = _get_thumb_stats_nonblocking(thumb_dir, force=refresh)

    vols = db.query(Volume).order_by(Volume.is_online.desc(), Volume.id.asc()).all()
    vol_list = []
    for v in vols:
        fc = (
            db.query(func.count(FileLocation.id))
            .filter(FileLocation.volume_id == v.id, FileLocation.is_deleted == False)
            .scalar()
            or 0
        )
        vol_list.append(
            {
                "id": v.id,
                "name": v.name,
                "mount_point": v.mount_point,
                "fs_type": v.fs_type,
                "is_removable": v.is_removable,
                "is_online": v.is_online,
                "file_count": int(fc),
                "last_seen_at": v.last_seen_at.isoformat() if v.last_seen_at else "",
            }
        )

    return {
        "total_contents": int(total_contents),
        "orphaned_contents": int(orphaned_contents),
        "total_locations": int(total_locations),
        "total_tags": int(total_tags),
        "total_vectors": int(total_vectors),
        "vector_backend": vector_store.backend_name,
        "thumb_count": thumb_count,
        "thumb_bytes": thumb_bytes,
        "cache_dir": str(cache_dir),
        "volumes": vol_list,
    }


@router.post("/restart-backend", dependencies=[Depends(require_admin)])
def restart_backend():
    """Gracefully terminate the backend process so Docker (restart: unless-stopped) restarts it cleanly."""
    def _delayed_sigterm():
        time.sleep(0.4)
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=_delayed_sigterm, daemon=True, name="amt-graceful-restart").start()
    return {"ok": True, "message": "后端正在安全卸载外接盘并重启，预计 2~3 秒后恢复..."}
