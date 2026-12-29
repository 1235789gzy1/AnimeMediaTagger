from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, exists, func, not_
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import FileLocation, MediaContent, MediaTag, TransferLog, Volume
from ..schemas import MirrorTransferRequest, OrganizeFilterRequest
from ..services.auth import require_admin
from ..services.dedup import get_meme_root_prefixes, get_protected_roots, is_path_protected
from ..services.scanner import normalize_path
from ..services.transfer import compute_mirror_destination, execute_mirror_transfer, undo_transfer_batch
from .gallery import build_media_dto

router = APIRouter(prefix="/api/organize", tags=["organize"])

REAL_PHOTO_TAGS = ["photo_(medium)", "photorealistic", "cosplay"]


@router.post("/filter")
def filter_for_organize(
    req: OrganizeFilterRequest,
    preset: str = Query("", description="Optional preset: nsfw | ai_leak | real_photo"),
    db: Session = Depends(get_db),
):
    """
    Preview candidates for mirror-path transfer:
    - preset='nsfw': explicit/questionable images in source_dir
    - preset='ai_leak': AI-generated images (metadata or high ai_score) outside dedicated AI folder
    - preset='real_photo': stray 3D/real-life/cosplay photos accidentally mixed into anime folders
    """
    q = (
        db.query(FileLocation, MediaContent, Volume)
        .join(MediaContent, FileLocation.content_hash == MediaContent.content_hash)
        .join(Volume, FileLocation.volume_id == Volume.id)
        .filter(
            FileLocation.is_deleted == False,
            Volume.is_online == True,
            MediaContent.status != "incomplete",
        )
    )
    if req.source_dir:
        norm_src = normalize_path(req.source_dir.strip())
        q = q.filter(FileLocation.dir_path.ilike(f"{norm_src}%"))

    if preset == "real_photo":
        q = q.filter(
            exists().where(
                and_(
                    MediaTag.content_hash == MediaContent.content_hash,
                    MediaTag.tag_name.in_(REAL_PHOTO_TAGS),
                    MediaTag.source_type != "manual_remove",
                )
            )
        )
    elif preset == "ai_leak" or req.only_ai:
        q = q.filter(MediaContent.ai_score >= max(req.min_ai_score, 0.75))
    else:
        if req.ratings:
            q = q.filter(MediaContent.rating.in_(req.ratings))
        if req.min_nsfw_score > 0:
            q = q.filter(MediaContent.nsfw_score >= req.min_nsfw_score)
        if req.min_ai_score > 0:
            q = q.filter(MediaContent.ai_score >= req.min_ai_score)
        if req.max_ai_score < 1.0:
            q = q.filter(MediaContent.ai_score <= req.max_ai_score)

    for t in req.required_tags:
        tn = t.strip().lower()
        if tn:
            q = q.filter(
                exists().where(
                    and_(
                        MediaTag.content_hash == MediaContent.content_hash,
                        MediaTag.tag_name == tn,
                        MediaTag.source_type != "manual_remove",
                    )
                )
            )

    for t in req.excluded_tags:
        tn = t.strip().lower()
        if tn:
            q = q.filter(
                not_(
                    exists().where(
                        and_(
                            MediaTag.content_hash == MediaContent.content_hash,
                            MediaTag.tag_name == tn,
                            MediaTag.source_type != "manual_remove",
                        )
                    )
                )
            )

    all_rows = (
        q.order_by(MediaContent.nsfw_score.desc(), MediaContent.ai_score.desc(), FileLocation.mtime.desc())
        .all()
    )
    norm_ex = [normalize_path(d.strip()) for d in req.exclude_dirs if d and d.strip()]
    # Also isolate meme library folders unless source_dir explicitly targets inside a meme folder
    meme_prefixes = get_meme_root_prefixes(db)
    if meme_prefixes and not (req.source_dir.strip() and is_path_protected(req.source_dir.strip(), meme_prefixes)):
        norm_ex.extend(meme_prefixes)
    if norm_ex:
        all_rows = [r for r in all_rows if not is_path_protected(r[0].file_path, norm_ex)]

    total = len(all_rows)
    start_i = (req.page - 1) * req.page_size
    rows = all_rows[start_i : start_i + req.page_size]
    protected = get_protected_roots(db)
    items = [build_media_dto(db, loc, mc, vol, protected, include_tags=True) for loc, mc, vol in rows]
    return {"total": total, "page": req.page, "page_size": req.page_size, "items": items}


@router.post("/transfer", dependencies=[Depends(require_admin)])
def transfer_mirror(req: MirrorTransferRequest, db: Session = Depends(get_db)):
    return execute_mirror_transfer(
        db,
        location_ids=req.location_ids,
        source_root=req.source_root,
        target_root=req.target_root,
        reason=req.reason,
        dry_run=req.dry_run,
    )


@router.post("/preview-paths")
def preview_mirror_paths(req: MirrorTransferRequest, db: Session = Depends(get_db)):
    locs = db.query(FileLocation).filter(FileLocation.id.in_(req.location_ids[:50])).all()
    return {
        "samples": [
            {
                "location_id": loc.id,
                "src": loc.file_path,
                "dst": compute_mirror_destination(loc.file_path, req.source_root, req.target_root),
            }
            for loc in locs
        ]
    }


@router.get("/history")
def transfer_history(db: Session = Depends(get_db)):
    rows = (
        db.query(
            TransferLog.batch_id,
            TransferLog.reason,
            func.min(TransferLog.created_at).label("created_at"),
            func.count(TransferLog.id).label("total"),
            func.sum(func.case((TransferLog.status == "moved", 1), else_=0)).label("active_moved"),
            func.sum(func.case((TransferLog.status == "undone", 1), else_=0)).label("undone"),
        )
        .group_by(TransferLog.batch_id, TransferLog.reason)
        .order_by(func.min(TransferLog.created_at).desc())
        .limit(50)
        .all()
    )
    return {
        "batches": [
            {
                "batch_id": r.batch_id,
                "reason": r.reason,
                "created_at": r.created_at.isoformat() if r.created_at else "",
                "total": int(r.total or 0),
                "active_moved": int(r.active_moved or 0),
                "undone": int(r.undone or 0),
            }
            for r in rows
        ]
    }


@router.post("/undo/{batch_id}", dependencies=[Depends(require_admin)])
def undo_transfer(batch_id: str, db: Session = Depends(get_db)):
    return undo_transfer_batch(db, batch_id)
