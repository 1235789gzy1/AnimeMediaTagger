from __future__ import annotations

import io
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from PIL import Image, ImageOps
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import FileLocation, MediaContent, Volume
from ..services.custom_oc import predict_custom_concepts
from ..services.hasher import compute_bytes_hash, inspect_ai_metadata
from ..services.inference import inference_manager
from ..services.tag_dict import get_zh_map
from ..services.vector_store import vector_store

router = APIRouter(prefix="/api/infer", tags=["stateless_inference"])

REAL_PHOTO_TAG_SET = {"photo_(medium)", "photorealistic", "cosplay"}


@router.post("/preview")
async def infer_preview(
    file: UploadFile = File(..., description="上传图片（PNG/JPG/WebP/GIF）进行无状态实时推理，不写入数据库"),
    check_similar: bool = Query(True, description="是否同时在图库中检索相似/重复图"),
    similar_top_k: int = Query(5, ge=1, le=30),
    similar_min_score: float = Query(0.75, ge=0.0, le=1.0),
    tag_threshold: float | None = Query(None, ge=0.05, le=0.95),
    char_threshold: float | None = Query(None, ge=0.05, le=0.95),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    无状态一站式 AI 预检接口（专为 Telegram Bot / 外部脚本设计，无需单独加载任何模型，不写入库）：
    - 精确查重：计算 BLAKE3 哈希，判断是否已在图库中存在
    - 相似查重：基于当前默认向量模型检索 Top-K 相似图
    - 主力打标：返回中英文 Danbooru 标签、NSFW 分级与评分
    - 二次元/三次元判断：返回 is_real_photo / is_anime 与实拍置信度
    - AI 生成图判断：叠加元数据秒判 + 当前默认视觉 AI 鉴图模型评分
    """
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "上传文件为空")

    content_hash = compute_bytes_hash(raw)

    # Check exact match in library
    existing_locs = (
        db.query(FileLocation.file_path)
        .filter(FileLocation.content_hash == content_hash, FileLocation.is_deleted == False)
        .all()
    )
    existing_paths = [r[0] for r in existing_locs]

    # Inspect PNG/EXIF/XMP AI metadata (close temp file before re-opening for Windows compatibility)
    suffix = Path(file.filename or "upload.png").suffix or ".png"
    ai_source, meta_ai_score, ai_meta_summary = "none", 0.0, None
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(raw)
            tmp_path = Path(tmp.name)
        ai_source, meta_ai_score, ai_meta_summary = inspect_ai_metadata(tmp_path)
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    try:
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
            fixed = ImageOps.exif_transpose(im)
            width, height = fixed.size
            rgb = fixed.convert("RGB")
    except Exception as exc:
        raise HTTPException(400, f"无法解析图片: {exc}") from exc

    frames = [rgb]

    # 1. Main Tagger (WD14)
    tag_out = {"model_id": "", "tags": [], "rating": "unknown", "nsfw_score": 0.0}
    try:
        tag_out = inference_manager.infer_tags(
            db,
            frames,
            general_threshold=tag_threshold,
            char_threshold=char_threshold,
        )
    except Exception as exc:
        tag_out["error"] = str(exc)  # type: ignore

    tags_raw: list[dict[str, Any]] = tag_out.get("tags") or []
    zh_map = get_zh_map(db, [t["tag_name"] for t in tags_raw])
    tags_enriched = [
        {
            "tag_name": t["tag_name"],
            "alias_zh": zh_map.get(t["tag_name"]),
            "category": t["category"],
            "confidence": t["confidence"],
        }
        for t in tags_raw
    ]

    # 2. Real-photo (三次元) vs Anime (二次元) judgement from tagger
    real_scores = [float(t["confidence"]) for t in tags_raw if t["tag_name"] in REAL_PHOTO_TAG_SET]
    real_photo_score = round(max(real_scores) if real_scores else 0.0, 4)
    is_real_photo = real_photo_score >= 0.45

    # 3. Dual-layer AI-generated image detection (Metadata + Visual AI-Anime-Detector)
    ai_score = meta_ai_score
    if not ai_source.startswith("metadata_"):
        vis_scores = inference_manager.infer_ai_score_batch(db, [frames])
        if vis_scores and vis_scores[0] is not None:
            ai_score = float(vis_scores[0])
            ai_source = "model" if ai_score >= 0.5 else "model_real"

    # 4. Visual similarity search + Custom OC few-shot models
    similar_items: list[dict[str, Any]] = []
    embedder_used = ""
    vec, embedder_used = inference_manager.infer_embedding(db, frames)
    oc_hits = predict_custom_concepts(db, vec, embedder_used)
    if oc_hits:
        oc_zh = get_zh_map(db, [h["tag_name"] for h in oc_hits])
        for h in oc_hits:
            tags_enriched.insert(
                0,
                {
                    "tag_name": h["tag_name"],
                    "alias_zh": oc_zh.get(h["tag_name"]),
                    "category": h["category"],
                    "confidence": h["confidence"],
                },
            )
    if check_similar:
        hits = vector_store.search_similar(
            db, vec, top_k=similar_top_k, min_score=similar_min_score, model_id=embedder_used
        )
        if hits:
            score_map = {h: sc for h, sc in hits}
            rows = (
                db.query(FileLocation, MediaContent, Volume)
                .join(MediaContent, FileLocation.content_hash == MediaContent.content_hash)
                .join(Volume, FileLocation.volume_id == Volume.id)
                .filter(
                    FileLocation.content_hash.in_(list(score_map.keys())),
                    FileLocation.is_deleted == False,
                    Volume.is_online == True,
                )
                .all()
            )
            for loc, mc, _vol in rows:
                similar_items.append(
                    {
                        "location_id": loc.id,
                        "content_hash": mc.content_hash,
                        "filename": loc.filename,
                        "file_path": loc.file_path,
                        "width": mc.width,
                        "height": mc.height,
                        "file_size": loc.file_size,
                        "similarity": round(score_map.get(mc.content_hash, 0.0), 4),
                    }
                )
            similar_items.sort(key=lambda x: x["similarity"], reverse=True)

    rating = str(tag_out.get("rating", "unknown"))
    nsfw_score = float(tag_out.get("nsfw_score", 0.0))

    return {
        "width": width,
        "height": height,
        "content_hash": content_hash,
        "already_in_library": len(existing_paths) > 0,
        "existing_paths": existing_paths,
        "tagger_model": tag_out.get("model_id", ""),
        "embedder_model": embedder_used,
        "rating": rating,
        "nsfw_score": nsfw_score,
        "is_nsfw": rating in ("explicit", "questionable") or nsfw_score >= 0.5,
        "ai_source": ai_source,
        "ai_score": round(ai_score, 4),
        "is_ai": ai_score >= 0.75,
        "ai_metadata_summary": ai_meta_summary,
        "real_photo_score": real_photo_score,
        "is_real_photo": is_real_photo,
        "is_anime": not is_real_photo,
        "tags": tags_enriched,
        "similar_items": similar_items,
    }
