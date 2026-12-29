from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import io
from pathlib import Path
import numpy as np
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from PIL import Image
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import FileLocation, MediaContent, Volume
from ..services.dedup import get_meme_root_prefixes, get_protected_roots, path_matches_scope
from ..services.inference import inference_manager
from ..services.runtime_settings import get_setting
from ..services.vector_store import vector_store
from .gallery import build_media_dto

router = APIRouter(prefix="/api/search-image", tags=["reverse_image_search"])


def _zncc_crop_score(query_rgb: Image.Image, target_rgb: Image.Image) -> float:
    """Fast multi-scale Zero-Mean Normalized Cross-Correlation on 64px RGB thumbs to locate cropped regions."""
    tw, th = target_rgb.size
    if tw < 8 or th < 8:
        return 0.0
    scale_t = 64.0 / max(tw, th)
    ntw, nth = max(14, int(tw * scale_t)), max(14, int(th * scale_t))
    t_arr = np.asarray(target_rgb.resize((ntw, nth), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0

    qw, qh = query_rgb.size
    q_ar = qw / max(qh, 1)
    best = 0.0

    for frac in (0.28, 0.44, 0.64, 0.85):
        nh = max(8, int(min(nth * frac, ntw * frac / max(q_ar, 0.25))))
        nw = max(8, int(nh * q_ar))
        if nw > ntw or nh > nth or nw * nh < 64:
            continue
        q_arr = np.asarray(query_rgb.resize((nw, nh), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
        q_zero = q_arr - q_arr.mean()
        q_norm = float(np.linalg.norm(q_zero))
        if q_norm < 1e-4:
            continue
        q_unit = q_zero / q_norm

        windows = np.lib.stride_tricks.sliding_window_view(t_arr, (nh, nw, 3))[::2, ::2, 0]
        w_mean = windows.mean(axis=(2, 3, 4), keepdims=True)
        w_zero = windows - w_mean
        w_norm = np.sqrt(np.sum(w_zero * w_zero, axis=(2, 3, 4))) + 1e-5
        dots = np.sum(w_zero * q_unit[None, None, ...], axis=(2, 3, 4))
        mx = float((dots / w_norm).max())
        if mx > best:
            best = mx
    return max(0.0, min(1.0, best))


@router.post("")
async def reverse_image_search(
    file: UploadFile = File(...),
    scope: str = Query("anime", description="anime | meme | all — strictly isolates anime & meme libraries"),
    top_k: int = Query(80, ge=1, le=200),
    min_score: float = Query(0.25, ge=0.0, le=1.0),
    crop_mode: bool = Query(False, description="True=启用局部裁切多尺度匹配（适合搜裁切出来的局部画面）"),
    include_offline: bool = Query(False),
    db: Session = Depends(get_db),
):
    sc = (scope or "anime").strip().lower()
    meme_prefixes = get_meme_root_prefixes(db) if sc != "all" else []
    if sc == "meme" and not meme_prefixes:
        return {
            "embedder": "",
            "indexed_for_model": 0,
            "total_media": 0,
            "warning": "尚未添加表情包专属目录，请先在「目录与识字」中添加并扫描表情包文件夹。",
            "items": [],
        }

    raw = await file.read()
    try:
        with Image.open(io.BytesIO(raw)) as im:
            rgb = im.convert("RGB")
    except Exception as exc:
        raise HTTPException(400, f"无法解析上传的图片: {exc}") from exc

    vec, emb_model = inference_manager.infer_embedding(db, [rgb])

    matched_dim_cnt = (
        db.query(func.count(MediaContent.content_hash))
        .filter(
            MediaContent.embedding_model == emb_model,
            MediaContent.embedding_dim == int(vec.shape[0]),
            MediaContent.orphaned_at.is_(None),
        )
        .scalar()
        or 0
    )
    total_media_cnt = (
        db.query(func.count(MediaContent.content_hash))
        .filter(MediaContent.orphaned_at.is_(None), MediaContent.status != "incomplete")
        .scalar()
        or 0
    )

    warning = ""
    if total_media_cnt > 0 and matched_dim_cnt == 0 and not crop_mode:
        warning = f"检测到你切换或升级了向量模型（当前：{emb_model}），但图库中 {total_media_cnt} 张图还是旧版向量，导致无法匹配。点击下方「一键重建视觉向量」几秒即可同步！"

    # Query vector store with low recall floor so frontend slider filters live smoothly
    # Over-fetch slightly when scope filtering is active so cross-library hits don't crowd out target library
    recall_floor = min(min_score, 0.20)
    fetch_k = 500 if (crop_mode or sc != "all") else top_k
    hits = vector_store.search_similar(
        db, vec, top_k=fetch_k, min_score=recall_floor, model_id=emb_model
    )
    score_map: dict[str, float] = {h: sc_val for h, sc_val in hits}

    # Pre-resolve allowed content_hashes for scope so crop_mode and ranking stay strictly isolated
    allowed_hashes: set[str] | None = None
    if sc != "all":
        loc_q = (
            db.query(FileLocation.content_hash, FileLocation.file_path)
            .join(Volume, FileLocation.volume_id == Volume.id)
            .filter(FileLocation.is_deleted == False)
        )
        if not include_offline:
            loc_q = loc_q.filter(Volume.is_online == True)
        allowed_hashes = {h for h, fp in loc_q.all() if path_matches_scope(fp, sc, meme_prefixes)}
        score_map = {h: v for h, v in score_map.items() if h in allowed_hashes}

    # Optional Crop-Region Multi-Scale Matching (finds cropped faces/fragments!)
    if crop_mode:
        cache_dir = Path(get_setting(db, "cache_dir"))
        cand_q = db.query(MediaContent.content_hash, MediaContent.thumb_path).filter(
            MediaContent.orphaned_at.is_(None),
            MediaContent.thumb_path.is_not(None),
            MediaContent.status != "incomplete",
        )
        if allowed_hashes is not None:
            if not allowed_hashes:
                cand_rows = []
            else:
                cand_rows = cand_q.filter(MediaContent.content_hash.in_(list(allowed_hashes))).limit(2500).all()
        else:
            if total_media_cnt > 2500 and score_map:
                cand_q = cand_q.filter(MediaContent.content_hash.in_(list(score_map.keys())))
            cand_rows = cand_q.limit(2500).all()

        def _score_one(item: tuple[str, str]) -> tuple[str, float]:
            h, rel = item
            tp = cache_dir / rel
            if not tp.exists():
                return h, 0.0
            try:
                with Image.open(tp) as tim:
                    return h, _zncc_crop_score(rgb, tim.convert("RGB"))
            except Exception:
                return h, 0.0

        with ThreadPoolExecutor(max_workers=6) as pool:
            for h, cscore in pool.map(_score_one, cand_rows):
                if cscore >= min_score:
                    score_map[h] = max(score_map.get(h, 0.0), cscore)

    # Filter & keep Top-K
    ranked = sorted(
        [(h, sc) for h, sc in score_map.items() if sc >= min_score],
        key=lambda kv: kv[1],
        reverse=True,
    )[:top_k]

    if not ranked:
        return {
            "embedder": f"{emb_model} + 局部裁切匹配" if crop_mode else emb_model,
            "indexed_for_model": int(matched_dim_cnt),
            "total_media": int(total_media_cnt),
            "warning": warning,
            "items": [],
        }

    final_score_map = dict(ranked)
    hashes = list(final_score_map.keys())
    q = (
        db.query(FileLocation, MediaContent, Volume)
        .join(MediaContent, FileLocation.content_hash == MediaContent.content_hash)
        .join(Volume, FileLocation.volume_id == Volume.id)
        .filter(FileLocation.content_hash.in_(hashes), FileLocation.is_deleted == False)
    )
    if not include_offline:
        q = q.filter(Volume.is_online == True)
    rows = q.all()
    if sc != "all":
        rows = [r for r in rows if path_matches_scope(r[0].file_path, sc, meme_prefixes)]

    protected = get_protected_roots(db)
    dtos = [
        build_media_dto(
            db,
            loc,
            mc,
            vol,
            protected,
            include_tags=True,
            similarity=round(final_score_map.get(mc.content_hash, 0.0), 4),
        )
        for loc, mc, vol in rows
    ]
    dtos.sort(key=lambda x: x.similarity or 0.0, reverse=True)
    return {
        "embedder": f"{emb_model} + 局部裁切匹配" if crop_mode else emb_model,
        "indexed_for_model": int(matched_dim_cnt),
        "total_media": int(total_media_cnt),
        "warning": warning,
        "items": dtos,
    }
