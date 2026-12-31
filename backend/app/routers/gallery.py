from __future__ import annotations

import asyncio
import mimetypes
import os
import re
import shlex
import subprocess
import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import and_, exists, func, not_, or_
from sqlalchemy.orm import Session

from ..database import SessionLocal, get_db
from ..models import FileLocation, MediaContent, MediaTag, TagAlias, TransferLog, Volume
from ..schemas import GallerySearchResponse, ManualTagRequest, MediaItemDTO, TagDTO
from ..services.auth import require_admin
from ..services.dedup import get_meme_root_prefixes, get_protected_roots, is_path_protected
from ..services.runtime_settings import get_setting
from ..services.scanner import _mark_orphaned_if_unreferenced, get_or_create_volume_for_path
from ..services.tag_dict import autocomplete_tags, get_zh_map, resolve_query_token_to_en_tags
from ..services.transfer import _safe_move_file, render_download_filename

router = APIRouter(prefix="/api/gallery", tags=["gallery"])


def build_media_dto(
    db: Session,
    loc: FileLocation,
    mc: MediaContent,
    vol: Volume,
    protected_roots: list[str],
    include_tags: bool = True,
    similarity: float | None = None,
) -> MediaItemDTO:
    tags_dto: list[TagDTO] = []
    if include_tags:
        raw_tags = (
            db.query(MediaTag)
            .filter(MediaTag.content_hash == mc.content_hash)
            .all()
        )
        blocked = {t.tag_name for t in raw_tags if t.source_type == "manual_remove"}
        # Deduplicate keeping highest priority: manual_add > highest confidence ai_model
        best: dict[str, MediaTag] = {}
        for t in raw_tags:
            if t.source_type == "manual_remove" or t.tag_name in blocked:
                continue
            prev = best.get(t.tag_name)
            if prev is None:
                best[t.tag_name] = t
            elif t.source_type == "manual_add" and prev.source_type != "manual_add":
                best[t.tag_name] = t
            elif t.source_type == prev.source_type and t.confidence > prev.confidence:
                best[t.tag_name] = t

        zh_map = get_zh_map(db, list(best.keys()))
        ordered = sorted(
            best.values(),
            key=lambda x: (0 if x.source_type == "manual_add" else 1, 0 if x.category == "character" else 1, -x.confidence),
        )
        tags_dto = [
            TagDTO(
                tag_name=t.tag_name,
                alias_zh=zh_map.get(t.tag_name),
                category=t.category,
                confidence=t.confidence,
                source_type=t.source_type,
                model_id=t.model_id,
            )
            for t in ordered
        ]

    return MediaItemDTO(
        location_id=loc.id,
        content_hash=mc.content_hash,
        file_path=loc.file_path,
        dir_path=loc.dir_path,
        filename=loc.filename,
        ext=loc.ext,
        file_size=loc.file_size,
        width=mc.width,
        height=mc.height,
        media_type=mc.media_type,
        duration_sec=mc.duration_sec,
        rating=mc.rating,
        nsfw_score=mc.nsfw_score,
        ai_source=mc.ai_source,
        ai_score=mc.ai_score,
        status=mc.status,
        volume_name=vol.name,
        volume_online=vol.is_online,
        is_protected=is_path_protected(loc.file_path, protected_roots),
        mtime=loc.mtime,
        ctime=loc.ctime,
        thumb_url=f"/api/gallery/thumb/{mc.content_hash}",
        raw_url=f"/api/gallery/raw/{loc.id}",
        ocr_text=mc.ocr_text or "",
        tags=tags_dto,
        similarity=similarity,
    )


def build_media_dtos_batch(
    db: Session,
    rows: list[tuple[FileLocation, MediaContent, Volume]],
    protected_roots: list[str],
    include_tags: bool = True,
) -> list[MediaItemDTO]:
    """
    Batch-load all MediaTags and Chinese aliases for an entire gallery page in 2 SQL queries
    instead of 2*N (400 SQL queries for 200 items/page!).
    """
    if not rows:
        return []

    tags_by_hash: dict[str, list[MediaTag]] = {}
    all_tag_names: set[str] = set()
    if include_tags:
        hashes = list({mc.content_hash for _loc, mc, _vol in rows})
        raw_tags = db.query(MediaTag).filter(MediaTag.content_hash.in_(hashes)).all()
        grouped: dict[str, list[MediaTag]] = {}
        for t in raw_tags:
            grouped.setdefault(t.content_hash, []).append(t)

        for h, tlist in grouped.items():
            blocked = {t.tag_name for t in tlist if t.source_type == "manual_remove"}
            best: dict[str, MediaTag] = {}
            for t in tlist:
                if t.source_type == "manual_remove" or t.tag_name in blocked:
                    continue
                prev = best.get(t.tag_name)
                if prev is None:
                    best[t.tag_name] = t
                elif t.source_type == "manual_add" and prev.source_type != "manual_add":
                    best[t.tag_name] = t
                elif t.source_type == prev.source_type and t.confidence > prev.confidence:
                    best[t.tag_name] = t
            ordered = sorted(
                best.values(),
                key=lambda x: (0 if x.source_type == "manual_add" else 1, 0 if x.category == "character" else 1, -x.confidence),
            )
            tags_by_hash[h] = ordered
            for t in ordered:
                all_tag_names.add(t.tag_name)

    zh_map = get_zh_map(db, list(all_tag_names)) if all_tag_names else {}

    out: list[MediaItemDTO] = []
    for loc, mc, vol in rows:
        ordered_tags = tags_by_hash.get(mc.content_hash, [])
        tags_dto = [
            TagDTO(
                tag_name=t.tag_name,
                alias_zh=zh_map.get(t.tag_name),
                category=t.category,
                confidence=t.confidence,
                source_type=t.source_type,
                model_id=t.model_id,
            )
            for t in ordered_tags
        ]
        out.append(
            MediaItemDTO(
                location_id=loc.id,
                content_hash=mc.content_hash,
                file_path=loc.file_path,
                dir_path=loc.dir_path,
                filename=loc.filename,
                ext=loc.ext,
                file_size=loc.file_size,
                width=mc.width,
                height=mc.height,
                media_type=mc.media_type,
                duration_sec=mc.duration_sec,
                rating=mc.rating,
                nsfw_score=mc.nsfw_score,
                ai_source=mc.ai_source,
                ai_score=mc.ai_score,
                status=mc.status,
                volume_name=vol.name,
                volume_online=vol.is_online,
                is_protected=is_path_protected(loc.file_path, protected_roots),
                mtime=loc.mtime,
                ctime=loc.ctime,
                thumb_url=f"/api/gallery/thumb/{mc.content_hash}",
                raw_url=f"/api/gallery/raw/{loc.id}",
                ocr_text=mc.ocr_text or "",
                tags=tags_dto,
                similarity=None,
            )
        )
    return out


def _tag_exists_clause(tag_names: list[str]):
    return exists().where(
        and_(
            MediaTag.content_hash == MediaContent.content_hash,
            MediaTag.tag_name.in_(tag_names),
            MediaTag.source_type != "manual_remove",
        )
    )


@router.get("/search", response_model=GallerySearchResponse)
def search_gallery(
    q: str = Query("", description="Tag/OCR/Filename query supporting Chinese/English, space=AND, -tag=NOT, a|b=OR"),
    scope: str = Query("anime", description="anime | meme | all — isolates AI anime library from meme library"),
    dir_prefix: str = Query(""),
    dir_prefixes: str = Query("", description="Optional newline or || separated directory prefixes (OR)"),
    exclude_dirs: str = Query("", description="Optional || separated directory prefixes to exclude"),
    rating: str = Query("", description="Comma-separated ratings: general,sensitive,questionable,explicit"),
    media_type: str = Query("", description="image | gif | video"),
    ext: str = Query("", description="Comma-separated file extensions, e.g. png,jpg,mp4"),
    orientation: str = Query("", description="portrait | landscape | square"),
    exclude_ai: bool = Query(False),
    min_ai_score: float = Query(0.0, ge=0.0, le=1.0),
    max_ai_score: float = Query(1.0, ge=0.0, le=1.0),
    only_ai: bool = Query(False),
    exclude_real_photo: bool = Query(False),
    exclude_untagged: bool = Query(False),
    only_manual_tagged: bool = Query(False),
    only_with_ocr: bool = Query(False),
    min_width: int = Query(0, ge=0),
    max_width: int = Query(0, ge=0),
    min_height: int = Query(0, ge=0),
    max_height: int = Query(0, ge=0),
    min_size_mb: float = Query(0.0, ge=0.0),
    max_size_mb: float = Query(0.0, ge=0.0),
    min_duration: float = Query(0.0, ge=0.0),
    max_duration: float = Query(0.0, ge=0.0),
    include_offline: bool = Query(False),
    sort: str = Query("mtime_desc", description="mtime|res|size|duration|ai|nsfw|name + _desc|_asc, or random"),
    seed: int = Query(0, description="Deterministic random seed when sort=random so pagination never repeats"),
    page: int = Query(1, ge=1),
    page_size: int = Query(48, ge=1, le=200),
    db: Session = Depends(get_db),
):
    query = (
        db.query(FileLocation, MediaContent, Volume)
        .join(MediaContent, FileLocation.content_hash == MediaContent.content_hash)
        .join(Volume, FileLocation.volume_id == Volume.id)
        .filter(FileLocation.is_deleted == False, MediaContent.status != "incomplete")
    )

    sc = (scope or "anime").strip().lower()
    if sc != "all":
        meme_prefixes = get_meme_root_prefixes(db)
        if sc == "meme":
            if not meme_prefixes:
                return GallerySearchResponse(total=0, page=page, page_size=page_size, items=[])
            meme_clauses = []
            for p in meme_prefixes:
                clean_p = p.rstrip("/\\")
                meme_clauses.append(
                    or_(
                        FileLocation.dir_path.ilike(clean_p),
                        FileLocation.dir_path.ilike(f"{clean_p}{os.sep}%"),
                    )
                )
            query = query.filter(or_(*meme_clauses))
        elif sc == "anime" and meme_prefixes:
            meme_clauses = []
            for p in meme_prefixes:
                clean_p = p.rstrip("/\\")
                meme_clauses.append(
                    or_(
                        FileLocation.dir_path.ilike(clean_p),
                        FileLocation.dir_path.ilike(f"{clean_p}{os.sep}%"),
                    )
                )
            query = query.filter(not_(or_(*meme_clauses)))

    if not include_offline:
        query = query.filter(Volume.is_online == True)
    if dir_prefix:
        query = query.filter(FileLocation.dir_path.ilike(f"{dir_prefix}%"))
    if dir_prefixes:
        prefs = [p.strip() for p in dir_prefixes.split("||") if p.strip()]
        if prefs:
            query = query.filter(or_(*[FileLocation.dir_path.ilike(f"{p}%") for p in prefs]))
    if exclude_dirs:
        ex_list = [p.strip() for p in exclude_dirs.split("||") if p.strip()]
        if ex_list:
            ex_clauses = []
            for ex_p in ex_list:
                clean_ex = ex_p.rstrip("/\\")
                ex_clauses.append(
                    or_(
                        FileLocation.dir_path.ilike(clean_ex),
                        FileLocation.dir_path.ilike(f"{clean_ex}{os.sep}%"),
                    )
                )
            query = query.filter(not_(or_(*ex_clauses)))
    if only_with_ocr:
        query = query.filter(MediaContent.ocr_text.is_not(None), MediaContent.ocr_text != "")
    if rating:
        ratings = [r.strip() for r in rating.split(",") if r.strip()]
        if ratings:
            query = query.filter(MediaContent.rating.in_(ratings))
    if media_type:
        query = query.filter(MediaContent.media_type == media_type)
    if ext:
        exts = [e.strip().lower().lstrip(".") for e in ext.split(",") if e.strip()]
        if exts:
            query = query.filter(FileLocation.ext.in_(exts))
    if orientation == "portrait":
        query = query.filter(MediaContent.height > MediaContent.width)
    elif orientation == "landscape":
        query = query.filter(MediaContent.width > MediaContent.height)
    elif orientation == "square":
        query = query.filter(MediaContent.width > 0, MediaContent.width == MediaContent.height)
    if only_ai:
        query = query.filter(MediaContent.ai_score >= max(min_ai_score, 0.75))
    elif exclude_ai:
        query = query.filter(MediaContent.ai_score < max_ai_score)
    else:
        if min_ai_score > 0.0:
            query = query.filter(MediaContent.ai_score >= min_ai_score)
        if max_ai_score < 1.0:
            query = query.filter(MediaContent.ai_score <= max_ai_score)
    if exclude_real_photo:
        real_tags = ["photo_(medium)", "photorealistic", "cosplay"]
        query = query.filter(not_(_tag_exists_clause(real_tags)))
    if exclude_untagged:
        query = query.filter(MediaContent.status == "done")
    if only_manual_tagged:
        query = query.filter(
            exists().where(
                and_(
                    MediaTag.content_hash == MediaContent.content_hash,
                    MediaTag.source_type == "manual_add",
                )
            )
        )
    if min_width > 0:
        query = query.filter(MediaContent.width >= min_width)
    if max_width > 0:
        query = query.filter(MediaContent.width <= max_width)
    if min_height > 0:
        query = query.filter(MediaContent.height >= min_height)
    if max_height > 0:
        query = query.filter(MediaContent.height <= max_height)
    if min_size_mb > 0:
        query = query.filter(FileLocation.file_size >= int(min_size_mb * 1024 * 1024))
    if max_size_mb > 0:
        query = query.filter(FileLocation.file_size <= int(max_size_mb * 1024 * 1024))
    if min_duration > 0:
        query = query.filter(MediaContent.duration_sec >= min_duration)
    if max_duration > 0:
        query = query.filter(MediaContent.duration_sec <= max_duration)

    # Parse tag query: space=AND, -token=NOT, a|b=OR, supports Chinese alias resolution!
    if q.strip():
        try:
            tokens = shlex.split(q.strip())
        except ValueError:
            tokens = q.strip().split()
        for tok in tokens:
            neg = tok.startswith("-") and len(tok) > 1
            raw = tok[1:] if neg else tok
            or_parts = [p.strip() for p in raw.split("|") if p.strip()]
            expanded: list[str] = []
            for part in or_parts:
                expanded.extend(resolve_query_token_to_en_tags(db, part))
            expanded = list(dict.fromkeys(expanded))
            if not expanded:
                continue
            clause = or_(
                _tag_exists_clause(expanded),
                FileLocation.filename.ilike(f"%{raw}%"),
                MediaContent.ocr_text.ilike(f"%{raw}%"),
            )
            query = query.filter(not_(clause) if neg else clause)

    total = query.count()

    if sort == "random":
        if seed > 0:
            s_val = int(seed) % 1000003
            if db.bind and db.bind.dialect.name == "postgresql":
                # Cryptographically uniform, 100% overflow-proof seeded shuffle on PostgreSQL
                query = query.order_by(func.md5(func.concat(FileLocation.id, "-", str(s_val))).asc())
            else:
                # SQLite uses 64-bit integers natively
                query = query.order_by(((FileLocation.id * 1103515245 + s_val * 12345) % 2147483647).asc())
        else:
            query = query.order_by(func.random())
    else:
        sort_map = {
            "mtime_desc": FileLocation.mtime.desc(),
            "mtime_asc": FileLocation.mtime.asc(),
            "size_desc": FileLocation.file_size.desc(),
            "size_asc": FileLocation.file_size.asc(),
            "res_desc": (MediaContent.width * MediaContent.height).desc(),
            "res_asc": (MediaContent.width * MediaContent.height).asc(),
            "duration_desc": MediaContent.duration_sec.desc(),
            "duration_asc": MediaContent.duration_sec.asc(),
            "ai_desc": MediaContent.ai_score.desc(),
            "ai_asc": MediaContent.ai_score.asc(),
            "nsfw_desc": MediaContent.nsfw_score.desc(),
            "nsfw_asc": MediaContent.nsfw_score.asc(),
            "name_asc": FileLocation.filename.asc(),
            "name_desc": FileLocation.filename.desc(),
        }
        query = query.order_by(sort_map.get(sort, FileLocation.mtime.desc()))

    rows = query.offset((page - 1) * page_size).limit(page_size).all()
    protected_roots = get_protected_roots(db)
    items = build_media_dtos_batch(db, rows, protected_roots, include_tags=True)
    return GallerySearchResponse(total=total, page=page, page_size=page_size, items=items)


@router.get("/autocomplete")
def tag_autocomplete(
    q: str = Query(""),
    limit: int = Query(25, ge=1, le=60),
    mode: str = Query("search", description="search | manual (manual strictly prioritizes user_custom -> model_vocab -> builtin_dict)"),
    db: Session = Depends(get_db),
):
    return {"items": autocomplete_tags(db, q, limit=limit, mode=mode)}


@router.get("/item/{location_id}", response_model=MediaItemDTO)
def get_media_detail(location_id: int, db: Session = Depends(get_db)):
    row = (
        db.query(FileLocation, MediaContent, Volume)
        .join(MediaContent, FileLocation.content_hash == MediaContent.content_hash)
        .join(Volume, FileLocation.volume_id == Volume.id)
        .filter(FileLocation.id == location_id)
        .first()
    )
    if not row:
        raise HTTPException(404, "媒体记录不存在")
    protected_roots = get_protected_roots(db)
    return build_media_dto(db, row[0], row[1], row[2], protected_roots, include_tags=True)


@router.get("/thumb/{content_hash}")
def get_thumbnail(content_hash: str, db: Session = Depends(get_db)):
    mc = db.get(MediaContent, content_hash)
    if not mc or not mc.thumb_path:
        raise HTTPException(404, "缩略图不存在")
    cache_dir = Path(get_setting(db, "cache_dir"))
    fp = cache_dir / mc.thumb_path
    if not fp.exists():
        raise HTTPException(404, "缩略图文件缺失")
    return FileResponse(str(fp), media_type="image/webp", headers={"Cache-Control": "public, max-age=86400"})


_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_VIDEO_CHUNK_BYTES = 1024 * 1024  # 1 MB chunks for smooth 4K60 streaming & scrubbing


def _stream_file_range(path: Path, start: int, end: int):
    with path.open("rb") as f:
        f.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = f.read(min(_VIDEO_CHUNK_BYTES, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


@router.api_route("/raw/{location_id}", methods=["GET", "HEAD"])
def get_raw_media(location_id: int, request: Request):
    # Close DB session BEFORE streaming so long video playback never holds SQLite/PG locks
    db = SessionLocal()
    try:
        loc = db.get(FileLocation, location_id)
        if not loc or loc.is_deleted:
            raise HTTPException(404, "文件记录不存在")
        p = Path(loc.file_path)
        mc = db.get(MediaContent, loc.content_hash)
        media_type = mc.media_type if mc else "image"
        mime = (mc.mime_type if mc and mc.mime_type else None) or mimetypes.guess_type(str(p))[0] or "application/octet-stream"
    finally:
        db.close()

    if not p.exists():
        raise HTTPException(404, "原文件离线或不存在")

    # Images & small assets: use standard FileResponse
    if media_type != "video":
        return FileResponse(str(p), media_type=mime)

    # Video files: high-throughput 1 MB chunked HTTP Range streaming for 4K60 scrubbing
    file_size = p.stat().st_size
    if file_size <= 0:
        raise HTTPException(404, "视频文件为空")

    range_header = request.headers.get("range", "").strip()
    start = 0
    end = file_size - 1
    status_code = 200

    if range_header:
        m = _RANGE_RE.match(range_header)
        if not m:
            raise HTTPException(416, "无效的 Range 请求", headers={"Content-Range": f"bytes */{file_size}"})
        s_str, e_str = m.group(1), m.group(2)
        if s_str == "" and e_str != "":
            suffix = int(e_str)
            start = max(0, file_size - suffix)
            end = file_size - 1
        else:
            start = int(s_str) if s_str else 0
            end = int(e_str) if e_str else file_size - 1
        if start >= file_size or end < start:
            raise HTTPException(416, "Range 越界", headers={"Content-Range": f"bytes */{file_size}"})
        end = min(end, file_size - 1)
        status_code = 206

    content_length = end - start + 1
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(content_length),
        "Cache-Control": "private, max-age=3600",
    }
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

    if request.method == "HEAD":
        return Response(status_code=status_code, media_type=mime, headers=headers)

    return StreamingResponse(
        _stream_file_range(p, start, end),
        status_code=status_code,
        media_type=mime,
        headers=headers,
    )


def _terminate_proc(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1.5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    finally:
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass


@router.get("/video-preview/{location_id}")
async def stream_transcoded_video_preview(
    location_id: int,
    max_h: int = Query(1080, ge=360, le=2160),
    fps: int = Query(30, ge=15, le=60),
    start: float = Query(0.0, ge=0.0),
):
    """
    Real-time GPU/iGPU hardware-transcoded fragmented MP4 preview stream (1080p/720p @ 30fps).
    Starts in <1s without touching original files and cleanly kills FFmpeg on disconnect.
    """
    from ..services.media_io import build_video_transcode_commands, set_last_ffmpeg_encoder

    db = SessionLocal()
    try:
        loc = db.get(FileLocation, location_id)
        if not loc or loc.is_deleted:
            raise HTTPException(404, "文件记录不存在")
        p = Path(loc.file_path)
        infer_device = str(get_setting(db, "local_infer_device", "auto") or "auto")
        cpu_threads = int(get_setting(db, "local_cpu_threads", 4) or 4)
    finally:
        db.close()

    if not p.exists():
        raise HTTPException(404, "原文件离线或不存在")

    candidates = build_video_transcode_commands(
        p,
        max_height=max_h,
        fps=fps,
        start_sec=start,
        infer_device=infer_device,
        cpu_threads=cpu_threads,
    )
    if not candidates:
        raise HTTPException(503, "未检测到可用的 FFmpeg H.264 编码器")

    chosen_proc: subprocess.Popen | None = None
    chosen_enc = ""
    first_chunk = b""

    for enc_name, cmd in candidates:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=262144,
        )
        assert proc.stdout is not None
        chunk = await asyncio.to_thread(proc.stdout.read, 65536)
        if chunk:
            chosen_proc = proc
            chosen_enc = enc_name
            first_chunk = chunk
            set_last_ffmpeg_encoder(enc_name)
            break
        _terminate_proc(proc)

    if chosen_proc is None or not first_chunk:
        raise HTTPException(500, "实时转码启动失败，请切回原画直出查看")

    async def _gen():
        assert chosen_proc is not None and chosen_proc.stdout is not None
        try:
            yield first_chunk
            while True:
                data = await asyncio.to_thread(chosen_proc.stdout.read, 262144)
                if not data:
                    break
                yield data
        except (asyncio.CancelledError, GeneratorExit):
            raise
        finally:
            await asyncio.to_thread(_terminate_proc, chosen_proc)

    return StreamingResponse(
        _gen(),
        media_type="video/mp4",
        headers={
            "Cache-Control": "no-store",
            "X-Video-Encoder": chosen_enc,
        },
    )


@router.get("/download/{location_id}")
def download_media(
    location_id: int,
    template_id: str | None = Query(None),
    db: Session = Depends(get_db),
):
    loc = db.get(FileLocation, location_id)
    if not loc or loc.is_deleted:
        raise HTTPException(404, "文件记录不存在")
    p = Path(loc.file_path)
    if not p.exists():
        raise HTTPException(404, "原文件离线或不存在")
    mc = db.get(MediaContent, loc.content_hash)
    assert mc is not None
    filename = render_download_filename(db, loc, mc, template_id=template_id)
    encoded = quote(filename)
    headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"}
    return FileResponse(str(p), media_type=mc.mime_type, headers=headers)


@router.post("/tags/manual", dependencies=[Depends(require_admin)])
def update_manual_tags(req: ManualTagRequest, db: Session = Depends(get_db)):
    """Add locked manual tags (e.g., new gacha characters) or permanently block wrong AI tags."""
    updated = 0
    for h in req.content_hashes:
        mc = db.get(MediaContent, h)
        if not mc:
            continue
        for item in req.add_tags:
            tname = str(item.get("tag_name", "")).strip().lower().replace(" ", "_")
            cat = str(item.get("category", "character")).strip() or "character"
            alias_zh = str(item.get("alias_zh", "")).strip()
            if not tname:
                continue
            # Remove any prior manual_remove block
            db.query(MediaTag).filter(
                MediaTag.content_hash == h,
                MediaTag.tag_name == tname,
                MediaTag.source_type == "manual_remove",
            ).delete(synchronize_session=False)
            exists_row = (
                db.query(MediaTag)
                .filter(
                    MediaTag.content_hash == h,
                    MediaTag.tag_name == tname,
                    MediaTag.source_type == "manual_add",
                )
                .first()
            )
            if not exists_row:
                db.add(
                    MediaTag(
                        content_hash=h,
                        tag_name=tname,
                        category=cat,
                        confidence=1.0,
                        source_type="manual_add",
                        model_id="manual",
                    )
                )
            if alias_zh:
                dup_alias = (
                    db.query(TagAlias)
                    .filter(TagAlias.tag_en == tname, TagAlias.alias_zh == alias_zh)
                    .first()
                )
                if not dup_alias:
                    db.add(TagAlias(tag_en=tname, alias_zh=alias_zh, category=cat, is_custom=True))

        for rtag in req.remove_tags:
            tname = rtag.strip().lower().replace(" ", "_")
            if not tname:
                continue
            db.query(MediaTag).filter(
                MediaTag.content_hash == h,
                MediaTag.tag_name == tname,
                MediaTag.source_type.in_(["manual_add", "ai_model"]),
            ).delete(synchronize_session=False)
            exists_blk = (
                db.query(MediaTag)
                .filter(
                    MediaTag.content_hash == h,
                    MediaTag.tag_name == tname,
                    MediaTag.source_type == "manual_remove",
                )
                .first()
            )
            if not exists_blk:
                db.add(
                    MediaTag(
                        content_hash=h,
                        tag_name=tname,
                        category="general",
                        confidence=0.0,
                        source_type="manual_remove",
                        model_id="manual",
                    )
                )
        updated += 1
    db.commit()
    return {"ok": True, "updated": updated}


class BatchFolderTagRequest(BaseModel):
    base_dir: str
    exclude_dirs: list[str] = []
    mode: str = "fixed_tag"  # fixed_tag | subfolder_as_tag
    tag_name: str = ""  # used when mode == 'fixed_tag'
    alias_zh: str = ""
    tag_prefix: str = ""  # e.g. 'source:' when mode == 'subfolder_as_tag'
    subfolder_level: int = 1  # 1 = direct child folder under base_dir, 2 = grandchild, etc.
    category: str = "meta"  # meta | artist | character | copyright | general
    dry_run: bool = True


@router.post("/tags/batch-by-folder", dependencies=[Depends(require_admin)])
def batch_tag_by_folder(req: BatchFolderTagRequest, db: Session = Depends(get_db)):
    """
    Batch-apply locked manual tags based on folder hierarchy:
    - mode='fixed_tag': tag every image under `base_dir` with `tag_name` (e.g. 'source:pixiv').
    - mode='subfolder_as_tag': extract the N-th subfolder name under `base_dir` (with optional `tag_prefix`)
      and tag every image inside each subfolder automatically!
    """
    from collections import defaultdict
    from ..services.scanner import normalize_path

    if not req.base_dir.strip():
        raise HTTPException(400, "请先选择基础目录")

    norm_base = Path(normalize_path(req.base_dir.strip()))
    norm_ex = [normalize_path(d.strip()) for d in req.exclude_dirs if d and d.strip()]

    rows = (
        db.query(FileLocation, MediaContent)
        .join(MediaContent, FileLocation.content_hash == MediaContent.content_hash)
        .filter(
            FileLocation.is_deleted == False,
            FileLocation.dir_path.ilike(f"{str(norm_base)}%"),
            MediaContent.status != "incomplete",
        )
        .all()
    )

    tag_to_hashes: dict[str, set[str]] = defaultdict(set)
    tag_raw_labels: dict[str, str] = {}
    prefix = req.tag_prefix.strip().lower()
    level_idx = max(1, int(req.subfolder_level)) - 1

    for loc, mc in rows:
        if norm_ex and is_path_protected(loc.file_path, norm_ex):
            continue
        lp = Path(normalize_path(loc.file_path))
        try:
            rel = lp.relative_to(norm_base)
        except ValueError:
            continue

        if req.mode == "fixed_tag":
            tname = req.tag_name.strip().lower().replace(" ", "_")
            if not tname:
                raise HTTPException(400, "请输入要批量打上的标签名")
            tag_to_hashes[tname].add(mc.content_hash)
            if req.alias_zh.strip():
                tag_raw_labels[tname] = req.alias_zh.strip()
        else:
            # rel.parts[:-1] are the subdirectory segments under base_dir
            dir_parts = rel.parts[:-1]
            if len(dir_parts) <= level_idx:
                continue
            seg = dir_parts[level_idx].strip()
            if not seg:
                continue
            clean_seg = seg.lower().replace(" ", "_")
            tname = f"{prefix}{clean_seg}"
            tag_to_hashes[tname].add(mc.content_hash)
            # If folder name contains non-ASCII (e.g., Chinese folder name), also record nice display alias!
            if any(ord(c) > 127 for c in seg):
                tag_raw_labels[tname] = f"{prefix}{seg}" if prefix else seg

    preview = sorted(
        [
            {"tag_name": tn, "alias_zh": tag_raw_labels.get(tn, ""), "image_count": len(hs)}
            for tn, hs in tag_to_hashes.items()
        ],
        key=lambda x: x["image_count"],
        reverse=True,
    )

    if req.dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "total_tags": len(preview),
            "total_images": sum(x["image_count"] for x in preview),
            "preview": preview,
        }

    cat = req.category.strip() or "meta"
    added_links = 0
    for tn, hashes in tag_to_hashes.items():
        # Fetch existing manual_add hashes for this tag to avoid duplicates cleanly
        existing_h = {
            r[0]
            for r in db.query(MediaTag.content_hash)
            .filter(
                MediaTag.tag_name == tn,
                MediaTag.source_type == "manual_add",
                MediaTag.content_hash.in_(list(hashes)),
            )
            .all()
        }
        # Clear any manual_remove blocks on targeted images
        db.query(MediaTag).filter(
            MediaTag.tag_name == tn,
            MediaTag.source_type == "manual_remove",
            MediaTag.content_hash.in_(list(hashes)),
        ).delete(synchronize_session=False)

        for h in hashes:
            if h not in existing_h:
                db.add(
                    MediaTag(
                        content_hash=h,
                        tag_name=tn,
                        category=cat,
                        confidence=1.0,
                        source_type="manual_add",
                        model_id="manual_folder",
                    )
                )
                added_links += 1

        zh = tag_raw_labels.get(tn)
        if zh:
            dup = db.query(TagAlias).filter(TagAlias.tag_en == tn, TagAlias.alias_zh == zh).first()
            if not dup:
                db.add(TagAlias(tag_en=tn, alias_zh=zh, category=cat, is_custom=True))

    db.commit()
    return {
        "ok": True,
        "dry_run": False,
        "total_tags": len(preview),
        "added_links": added_links,
        "preview": preview,
    }


class RenameItemRequest(BaseModel):
    new_filename: str


class MoveItemRequest(BaseModel):
    target_dir: str


@router.post("/item/{location_id}/rename", dependencies=[Depends(require_admin)])
def rename_media_item(location_id: int, req: RenameItemRequest, db: Session = Depends(get_db)):
    loc = db.get(FileLocation, location_id)
    if not loc or loc.is_deleted:
        raise HTTPException(404, "文件记录不存在")
    src = Path(loc.file_path)
    if not src.exists():
        raise HTTPException(404, "源文件离线或不存在")

    raw_name = req.new_filename.strip()
    if not raw_name or any(ch in raw_name for ch in ('/', '\\', ':', '*', '?', '"', '<', '>', '|')):
        raise HTTPException(400, "文件名包含非法字符或为空")
    # Preserve original extension if user omitted it
    if "." not in raw_name and src.suffix:
        raw_name = raw_name + src.suffix

    dst = src.with_name(raw_name)
    if dst == src:
        return {"ok": True, "filename": loc.filename, "file_path": loc.file_path}

    same_case_insensitive = os.name == "nt" and str(dst).lower() == str(src).lower()
    if dst.exists() and not same_case_insensitive:
        raise HTTPException(409, f"目标文件名已存在: {raw_name}")

    try:
        if same_case_insensitive:
            tmp = src.with_name(f".__amt_ren_{uuid.uuid4().hex[:8]}{src.suffix}")
            os.replace(str(src), str(tmp))
            os.replace(str(tmp), str(dst))
        else:
            os.replace(str(src), str(dst))
    except OSError as exc:
        raise HTTPException(500, f"重命名失败: {exc}") from exc

    resolved = dst.resolve()
    loc.file_path = str(resolved)
    loc.dir_path = str(resolved.parent)
    loc.filename = resolved.name
    loc.ext = resolved.suffix.lower().lstrip(".")
    db.commit()
    return {"ok": True, "location_id": loc.id, "filename": loc.filename, "file_path": loc.file_path, "ext": loc.ext}


@router.post("/item/{location_id}/move", dependencies=[Depends(require_admin)])
def move_media_item(location_id: int, req: MoveItemRequest, db: Session = Depends(get_db)):
    loc = db.get(FileLocation, location_id)
    if not loc or loc.is_deleted:
        raise HTTPException(404, "文件记录不存在")
    src = Path(loc.file_path)
    if not src.exists():
        raise HTTPException(404, "源文件离线或不存在")

    target_dir = Path(req.target_dir.strip())
    if not str(target_dir):
        raise HTTPException(400, "目标目录不能为空")
    target_dir.mkdir(parents=True, exist_ok=True)
    dst = target_dir / src.name

    counter = 1
    while dst.exists():
        dst = target_dir / f"{src.stem}_{counter}{src.suffix}"
        counter += 1

    try:
        _safe_move_file(src, dst, loc.content_hash)
    except Exception as exc:
        raise HTTPException(500, f"移动失败: {exc}") from exc

    resolved = dst.resolve()
    vol = get_or_create_volume_for_path(db, str(resolved))
    old_path = loc.file_path
    loc.file_path = str(resolved)
    loc.dir_path = str(resolved.parent)
    loc.filename = resolved.name
    loc.volume_id = vol.id

    db.add(
        TransferLog(
            batch_id=uuid.uuid4().hex[:12],
            content_hash=loc.content_hash,
            location_id=loc.id,
            src_path=old_path,
            dst_path=loc.file_path,
            reason="manual_move",
            status="moved",
        )
    )
    db.commit()
    return {"ok": True, "location_id": loc.id, "file_path": loc.file_path, "dir_path": loc.dir_path, "filename": loc.filename}


@router.delete("/item/{location_id}", dependencies=[Depends(require_admin)])
def delete_media_item(
    location_id: int,
    force_protected: bool = Query(False),
    db: Session = Depends(get_db),
):
    loc = db.get(FileLocation, location_id)
    if not loc or loc.is_deleted:
        raise HTTPException(404, "文件记录不存在")
    protected_roots = get_protected_roots(db)
    if not force_protected and is_path_protected(loc.file_path, protected_roots):
        raise HTTPException(403, "该文件位于受保护目录中，默认禁止删除（如需强制删除请确认）")

    p = Path(loc.file_path)
    try:
        if p.exists():
            p.unlink()
    except OSError as exc:
        raise HTTPException(500, f"删除文件失败: {exc}") from exc

    h = loc.content_hash
    db.delete(loc)
    db.flush()
    _mark_orphaned_if_unreferenced(db, h)
    db.commit()
    return {"ok": True, "deleted_location_id": location_id}
