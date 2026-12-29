from __future__ import annotations

import os
import uuid
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from PIL import Image
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import FileLocation, MediaContent
from ..schemas import BatchDeleteRequest, DedupQueryRequest, SelectionAssistantRequest
from ..services.auth import require_admin
from ..services.dedup import (
    find_duplicate_groups,
    generate_diff_heatmap_png,
    get_protected_roots,
    is_path_protected,
    run_selection_assistant,
)
from ..services.inference import inference_manager
from ..services.runtime_settings import get_setting
from ..services.scanner import _mark_orphaned_if_unreferenced
from ..services.vector_store import vector_store

router = APIRouter(prefix="/api/dedup", tags=["dedup"])


@router.post("/rebuild-embeddings")
def rebuild_embeddings(
    model_id: str = Query(""),
    dir_prefix: str = Query(""),
    db: Session = Depends(get_db),
):
    """Recompute visual embeddings for all (or folder-filtered) media directly from SSD WebP thumbnails."""
    cache_dir = Path(get_setting(db, "cache_dir"))
    q = db.query(MediaContent).filter(MediaContent.orphaned_at.is_(None), MediaContent.status != "incomplete")
    if dir_prefix.strip():
        from ..services.scanner import normalize_path

        norm_d = normalize_path(dir_prefix.strip())
        q = (
            q.join(FileLocation, FileLocation.content_hash == MediaContent.content_hash)
            .filter(FileLocation.is_deleted == False, FileLocation.dir_path.ilike(f"{norm_d}%"))
            .distinct()
        )
    rows = q.all()
    updated = 0
    model_used = ""
    chosen = model_id.strip() or None
    for mc in rows:
        if not mc.thumb_path:
            continue
        tp = cache_dir / mc.thumb_path
        if not tp.exists():
            continue
        try:
            with Image.open(tp) as tim:
                vec, model_used = inference_manager.infer_embedding(db, [tim.convert("RGB")], model_id=chosen)
                vector_store.upsert(db, mc.content_hash, vec, model_used)
                updated += 1
        except Exception:
            continue
    db.commit()
    return {"ok": True, "updated": updated, "embedder": model_used}


@router.post("/groups")
def query_dedup_groups(req: DedupQueryRequest, db: Session = Depends(get_db)):
    groups = find_duplicate_groups(db, req)
    total_files = sum(len(g["items"]) for g in groups)
    total_bytes = sum(it["file_size"] for g in groups for it in g["items"])
    return {
        "group_count": len(groups),
        "total_files": total_files,
        "total_bytes": total_bytes,
        "groups": groups,
    }


@router.post("/selection-assistant")
def selection_assistant(req: SelectionAssistantRequest, db: Session = Depends(get_db)):
    return run_selection_assistant(db, req)


@router.get("/diff-heatmap")
def diff_heatmap(
    loc_a: int = Query(...),
    loc_b: int = Query(...),
    mode: str = Query("pixel", description="pixel | structural"),
    db: Session = Depends(get_db),
):
    fa = db.get(FileLocation, loc_a)
    fb = db.get(FileLocation, loc_b)
    if not fa or not fb:
        raise HTTPException(404, "对比图片不存在")
    if not Path(fa.file_path).exists() or not Path(fb.file_path).exists():
        raise HTTPException(404, "源文件缺失或离线")
    try:
        png_bytes = generate_diff_heatmap_png(fa.file_path, fb.file_path, mode=mode)
    except Exception as exc:
        raise HTTPException(400, f"生成差异热点图失败: {exc}") from exc
    return Response(content=png_bytes, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


@router.post("/delete", dependencies=[Depends(require_admin)])
def batch_delete_duplicates(req: BatchDeleteRequest, db: Session = Depends(get_db)):
    """
    Delete marked duplicate files from disk & remove FileLocation.
    Enforces protected ScanRoots unless force_protected=True.
    Orphaned MediaContent enters the 30-day retention window automatically.
    """
    protected_roots = get_protected_roots(db)
    locs = db.query(FileLocation).filter(FileLocation.id.in_(req.location_ids), FileLocation.is_deleted == False).all()

    deleted = 0
    skipped_protected: list[str] = []
    errors: list[str] = []
    touched_hashes: set[str] = set()

    for loc in locs:
        if not req.force_protected and is_path_protected(loc.file_path, protected_roots):
            skipped_protected.append(loc.file_path)
            continue

        if req.delete_from_disk:
            p = Path(loc.file_path)
            try:
                if p.exists():
                    p.unlink()
            except OSError as exc:
                errors.append(f"{loc.file_path}: {exc}")
                continue

        touched_hashes.add(loc.content_hash)
        db.delete(loc)
        deleted += 1

    db.flush()
    for h in touched_hashes:
        _mark_orphaned_if_unreferenced(db, h)
    db.commit()

    return {
        "ok": True,
        "deleted": deleted,
        "skipped_protected": skipped_protected,
        "errors": errors,
    }


class SwapNamesRequest(BaseModel):
    loc_a: int
    loc_b: int
    keep_own_ext: bool = True


@router.post("/swap-names", dependencies=[Depends(require_admin)])
def swap_two_filenames(req: SwapNamesRequest, db: Session = Depends(get_db)):
    """
    Atomically swap the filenames of two files (even in the same folder!).
    When keep_own_ext=True (default), preserves each file's actual format extension (e.g. .png vs .jpg)
    while swapping their stems so file extensions never mismatch image formats!
    """
    if req.loc_a == req.loc_b:
        raise HTTPException(400, "请选择两张不同的图片")
    la = db.get(FileLocation, req.loc_a)
    lb = db.get(FileLocation, req.loc_b)
    if not la or not lb or la.is_deleted or lb.is_deleted:
        raise HTTPException(404, "待互换的文件记录不存在")

    pa = Path(la.file_path)
    pb = Path(lb.file_path)
    if not pa.exists() or not pb.exists():
        raise HTTPException(404, "源文件离线或不存在，无法互换")

    if req.keep_own_ext:
        new_name_a = f"{pb.stem}{pa.suffix}"
        new_name_b = f"{pa.stem}{pb.suffix}"
    else:
        new_name_a = pb.name
        new_name_b = pa.name

    dst_a = pa.with_name(new_name_a)
    dst_b = pb.with_name(new_name_b)

    if dst_a == pa and dst_b == pb:
        return {"ok": True, "a": {"location_id": la.id, "filename": la.filename}, "b": {"location_id": lb.id, "filename": lb.filename}}

    # Check collisions against unrelated third files
    existing_paths = {str(pa).lower(), str(pb).lower()} if os.name == "nt" else {str(pa), str(pb)}
    for dst in (dst_a, dst_b):
        key = str(dst).lower() if os.name == "nt" else str(dst)
        if dst.exists() and key not in existing_paths:
            raise HTTPException(409, f"目标路径已存在其他文件: {dst.name}")

    # Safe 3-step rename through a temp filename in pa's directory
    tmp_a = pa.with_name(f".__amt_swap_{uuid.uuid4().hex[:10]}{pa.suffix}")
    try:
        os.replace(str(pa), str(tmp_a))
        try:
            os.replace(str(pb), str(dst_b))
            os.replace(str(tmp_a), str(dst_a))
        except Exception:
            # Rollback pa if step 2/3 failed
            if tmp_a.exists() and not pa.exists():
                os.replace(str(tmp_a), str(pa))
            raise
    except OSError as exc:
        raise HTTPException(500, f"互换文件名失败: {exc}") from exc

    ra = dst_a.resolve()
    rb = dst_b.resolve()
    # Temporarily avoid unique constraint collision on FileLocation.file_path during flush
    la.file_path = f"__swap_tmp_{uuid.uuid4().hex}"
    db.flush()

    lb.file_path = str(rb)
    lb.dir_path = str(rb.parent)
    lb.filename = rb.name
    lb.ext = rb.suffix.lower().lstrip(".")
    db.flush()

    la.file_path = str(ra)
    la.dir_path = str(ra.parent)
    la.filename = ra.name
    la.ext = ra.suffix.lower().lstrip(".")
    db.commit()

    return {
        "ok": True,
        "a": {"location_id": la.id, "filename": la.filename, "file_path": la.file_path, "ext": la.ext},
        "b": {"location_id": lb.id, "filename": lb.filename, "file_path": lb.file_path, "ext": lb.ext},
    }
