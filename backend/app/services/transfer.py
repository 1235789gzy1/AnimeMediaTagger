from __future__ import annotations

import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from ..models import FileLocation, MediaContent, MediaTag, TransferLog
from .hasher import compute_content_hash
from .runtime_settings import get_all_settings
from .scanner import get_or_create_volume_for_path, normalize_path


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    cleaned = re.sub(r"_{2,}", "_", cleaned).strip(" ._")
    return cleaned or "download"


def render_download_filename(db: Session, loc: FileLocation, mc: MediaContent, template_id: str | None = None) -> str:
    """
    Build custom download filename from configurable templates & path/rating rules.
    Example: /图片/二次元/pixiv/60412621.jpg (explicit) + template '{category}{rating_code}{source}-{orig_stem}.{ext}'
    -> '2RPixiv-60412621.jpg'
    """
    cfg = get_all_settings(db)
    templates = cfg.get("download_templates") or []
    chosen = None
    if template_id:
        for t in templates:
            if t.get("id") == template_id:
                chosen = t
                break
    if chosen is None:
        return loc.filename

    pattern = str(chosen.get("pattern") or "{orig_stem}.{ext}")
    orig_stem = Path(loc.filename).stem
    ext = loc.ext or Path(loc.filename).suffix.lstrip(".") or "jpg"
    full_path_low = loc.file_path.lower()

    # Category code from folder rules
    category = ""
    for rule in cfg.get("category_rules") or []:
        kw = str(rule.get("keyword", "")).lower()
        if kw and kw in full_path_low:
            category = str(rule.get("code", ""))
            break

    # Source code from folder rules
    source = ""
    for rule in cfg.get("source_rules") or []:
        kw = str(rule.get("keyword", "")).lower()
        if kw and kw in full_path_low:
            source = str(rule.get("code", ""))
            break
    if not source:
        source = Path(loc.dir_path).name

    rating_codes = cfg.get("rating_codes") or {}
    rating_code = str(rating_codes.get(mc.rating, "U"))

    # Top character tag if available
    top_char_row = (
        db.query(MediaTag)
        .filter(
            MediaTag.content_hash == mc.content_hash,
            MediaTag.category == "character",
            MediaTag.source_type != "manual_remove",
        )
        .order_by(MediaTag.confidence.desc())
        .first()
    )
    top_char = top_char_row.tag_name if top_char_row else "unknown"

    rendered = pattern.format_map(
        {
            "category": category,
            "rating_code": rating_code,
            "rating": mc.rating,
            "source": source,
            "orig_stem": orig_stem,
            "orig_name": loc.filename,
            "ext": ext,
            "top_char": top_char,
            "width": mc.width,
            "height": mc.height,
            "hash8": mc.content_hash[:8],
        }
    )
    return _sanitize_filename(rendered)


def compute_mirror_destination(file_path: str, source_root: str, target_root: str) -> str:
    """
    Map /图片/二次元/pixiv/a.jpg with source_root=/图片, target_root=/学习资料
    -> /学习资料/二次元/pixiv/a.jpg
    """
    src = Path(file_path).resolve()
    sroot = Path(source_root).resolve()
    troot = Path(target_root).resolve()
    try:
        rel = src.relative_to(sroot)
    except ValueError:
        # Fallback: preserve immediate parent folder name + filename
        rel = Path(src.parent.name) / src.name
    return str(troot / rel)


def _safe_move_file(src: Path, dst: Path, expected_hash: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    # Handle name collision safely
    final_dst = dst
    counter = 1
    while final_dst.exists():
        final_dst = dst.with_name(f"{dst.stem}_{counter}{dst.suffix}")
        counter += 1

    # Try atomic rename first (instant on same dataset/filesystem)
    try:
        os.replace(str(src), str(final_dst))
        return
    except OSError:
        pass

    # Cross-dataset / cross-disk safe copy + hash verification + remove source
    tmp_dst = final_dst.with_name(f".{final_dst.name}.amt_tmp")
    shutil.copy2(str(src), str(tmp_dst))
    copied_hash = compute_content_hash(tmp_dst)
    if copied_hash != expected_hash:
        try:
            tmp_dst.unlink()
        except OSError:
            pass
        raise RuntimeError(f"Checksum mismatch after copy: {src} -> {final_dst}")
    os.replace(str(tmp_dst), str(final_dst))
    src.unlink()


def execute_mirror_transfer(
    db: Session,
    location_ids: list[int],
    source_root: str,
    target_root: str,
    reason: str = "nsfw_transfer",
    dry_run: bool = False,
) -> dict[str, Any]:
    batch_id = uuid.uuid4().hex[:12]
    locs = db.query(FileLocation).filter(FileLocation.id.in_(location_ids), FileLocation.is_deleted == False).all()

    plan: list[dict[str, Any]] = []
    moved = 0
    failed = 0

    for loc in locs:
        src = Path(loc.file_path)
        dst_str = compute_mirror_destination(loc.file_path, source_root, target_root)
        dst = Path(dst_str)

        if dry_run:
            plan.append({"location_id": loc.id, "src": str(src), "dst": str(dst), "exists": src.exists()})
            continue

        if not src.exists():
            failed += 1
            db.add(
                TransferLog(
                    batch_id=batch_id,
                    content_hash=loc.content_hash,
                    location_id=loc.id,
                    src_path=str(src),
                    dst_path=str(dst),
                    reason=reason,
                    status="failed",
                    error_message="源文件不存在",
                )
            )
            continue

        try:
            # Resolve actual non-colliding destination path
            final_dst = dst
            counter = 1
            while final_dst.exists():
                final_dst = dst.with_name(f"{dst.stem}_{counter}{dst.suffix}")
                counter += 1

            _safe_move_file(src, final_dst, loc.content_hash)

            # Update DB FileLocation path in-place -> ZERO re-tagging needed!
            new_vol = get_or_create_volume_for_path(db, str(final_dst))
            loc.file_path = str(final_dst.resolve())
            loc.dir_path = str(final_dst.resolve().parent)
            loc.filename = final_dst.name
            loc.volume_id = new_vol.id

            db.add(
                TransferLog(
                    batch_id=batch_id,
                    content_hash=loc.content_hash,
                    location_id=loc.id,
                    src_path=str(src),
                    dst_path=loc.file_path,
                    reason=reason,
                    status="moved",
                )
            )
            moved += 1
        except Exception as exc:
            failed += 1
            db.add(
                TransferLog(
                    batch_id=batch_id,
                    content_hash=loc.content_hash,
                    location_id=loc.id,
                    src_path=str(src),
                    dst_path=str(dst),
                    reason=reason,
                    status="failed",
                    error_message=str(exc),
                )
            )

    if not dry_run:
        db.commit()

    return {
        "batch_id": batch_id,
        "dry_run": dry_run,
        "moved": moved,
        "failed": failed,
        "plan": plan,
    }


def undo_transfer_batch(db: Session, batch_id: str) -> dict[str, Any]:
    """One-click Undo for a transfer batch: safely moves files back and restores DB FileLocation."""
    logs = (
        db.query(TransferLog)
        .filter(TransferLog.batch_id == batch_id, TransferLog.status == "moved")
        .all()
    )
    restored = 0
    failed = 0
    for log in logs:
        cur = Path(log.dst_path)
        orig = Path(log.src_path)
        if not cur.exists():
            failed += 1
            continue
        try:
            _safe_move_file(cur, orig, log.content_hash)
            if log.location_id:
                loc = db.get(FileLocation, log.location_id)
                if loc:
                    vol = get_or_create_volume_for_path(db, str(orig))
                    loc.file_path = str(orig.resolve())
                    loc.dir_path = str(orig.resolve().parent)
                    loc.filename = orig.name
                    loc.volume_id = vol.id
            log.status = "undone"
            restored += 1
        except Exception as exc:
            log.error_message = f"Undo failed: {exc}"
            failed += 1
    db.commit()
    return {"batch_id": batch_id, "restored": restored, "failed": failed}
