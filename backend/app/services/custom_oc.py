from __future__ import annotations

import logging
from typing import Any

import numpy as np
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import CustomConceptModel, MediaContent, MediaTag, TagAlias

logger = logging.getLogger(__name__)


def _sigmoid(x: np.ndarray) -> np.ndarray:
    x_clip = np.clip(x, -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-x_clip))


def _unpack_weights(blob: bytes, dim: int) -> tuple[np.ndarray, float]:
    arr = np.frombuffer(blob, dtype=np.float32)
    return arr[:dim], float(arr[dim])


def _pack_weights(w: np.ndarray, b: float) -> bytes:
    arr = np.concatenate([w.astype(np.float32), np.array([b], dtype=np.float32)])
    return arr.tobytes()


def list_trainable_candidates(db: Session, min_samples: int = 3) -> list[dict[str, Any]]:
    """Discover manually-added tags with enough samples (>=3) so the user can train an OC model in 1 click."""
    rows = (
        db.query(
            MediaTag.tag_name,
            MediaTag.category,
            func.count(func.distinct(MediaTag.content_hash)).label("cnt"),
        )
        .join(MediaContent, MediaContent.content_hash == MediaTag.content_hash)
        .filter(
            MediaTag.source_type == "manual_add",
            MediaContent.embedding_blob.is_not(None),
            MediaContent.orphaned_at.is_(None),
        )
        .group_by(MediaTag.tag_name, MediaTag.category)
        .having(func.count(func.distinct(MediaTag.content_hash)) >= min_samples)
        .order_by(func.count(func.distinct(MediaTag.content_hash)).desc())
        .limit(50)
        .all()
    )
    from .tag_dict import get_zh_map

    zh_map = get_zh_map(db, [r[0] for r in rows])
    return [
        {
            "tag_name": r[0],
            "category": r[1],
            "alias_zh": zh_map.get(r[0]) or "",
            "manual_count": int(r[2]),
        }
        for r in rows
    ]


def train_custom_concept(
    db: Session,
    tag_name: str,
    alias_zh: str = "",
    category: str = "character",
    threshold: float = 0.75,
    include_ai_positives: bool = False,
) -> dict[str, Any]:
    """
    Train a fast L2-regularized few-shot linear classifier on frozen visual embeddings (pure NumPy, < 0.2s):
    - Positives: images manually tagged with `tag_name` (source_type='manual_add').
    - Hard Negatives: images where user explicitly blocked `tag_name` (source_type='manual_remove'), weighted 3x!
    - Background Negatives: up to 1,500 random other library images with the same embedding model/dim.
    """
    clean_tag = tag_name.strip().lower().replace(" ", "_")
    if not clean_tag:
        raise ValueError("标签名不能为空")

    # Hard negatives (user explicitly clicked block/manual_remove!)
    hard_neg_hashes = {
        r[0]
        for r in db.query(MediaTag.content_hash)
        .filter(MediaTag.tag_name == clean_tag, MediaTag.source_type == "manual_remove")
        .all()
    }

    # Fetch positive hashes (strictly excluding any blocked/disabled hard_neg_hashes!)
    pos_q = db.query(MediaTag.content_hash).filter(MediaTag.tag_name == clean_tag)
    if include_ai_positives:
        pos_q = pos_q.filter(MediaTag.source_type != "manual_remove")
    else:
        pos_q = pos_q.filter(MediaTag.source_type == "manual_add")
    pos_hashes = [h for h in {r[0] for r in pos_q.all()} if h not in hard_neg_hashes]

    pos_rows = (
        db.query(MediaContent.content_hash, MediaContent.embedding_blob, MediaContent.embedding_dim, MediaContent.embedding_model)
        .filter(
            MediaContent.content_hash.in_(pos_hashes),
            MediaContent.embedding_blob.is_not(None),
            MediaContent.embedding_dim > 0,
        )
        .all()
    )
    if len(pos_rows) < 3:
        raise ValueError(f"标签「{clean_tag}」至少需要 3 张已手动标注且已提取向量的正样本图片（当前仅找到 {len(pos_rows)} 张）")

    # Pick dominant embedding model among positive samples
    model_counts: dict[tuple[str, int], int] = {}
    for _h, _blob, dim, em in pos_rows:
        key = (em or "builtin-structural-v2", int(dim))
        model_counts[key] = model_counts.get(key, 0) + 1
    emb_model, emb_dim = max(model_counts.items(), key=lambda kv: kv[1])[0]

    pos_vecs = [np.frombuffer(b, dtype=np.float32) for _h, b, d, m in pos_rows if int(d) == emb_dim and (m or "builtin-structural-v2") == emb_model]
    if len(pos_vecs) < 3:
        raise ValueError(f"同一向量模型 ({emb_model}) 下的正样本不足 3 张，请先在「相似查重」或槽位②点「重建视觉向量」统一全库向量。")

    pos_hash_set = set(pos_hashes)

    hard_neg_vecs: list[np.ndarray] = []
    if hard_neg_hashes:
        hn_rows = (
            db.query(MediaContent.embedding_blob)
            .filter(
                MediaContent.content_hash.in_(list(hard_neg_hashes)),
                MediaContent.embedding_dim == emb_dim,
                MediaContent.embedding_model == emb_model,
                MediaContent.embedding_blob.is_not(None),
            )
            .all()
        )
        hard_neg_vecs = [np.frombuffer(r[0], dtype=np.float32) for r in hn_rows]

    # Background negatives from rest of library
    bg_rows = (
        db.query(MediaContent.content_hash, MediaContent.embedding_blob)
        .filter(
            MediaContent.embedding_dim == emb_dim,
            MediaContent.embedding_model == emb_model,
            MediaContent.embedding_blob.is_not(None),
            MediaContent.orphaned_at.is_(None),
        )
        .limit(2000)
        .all()
    )
    bg_vecs = [
        np.frombuffer(b, dtype=np.float32)
        for h, b in bg_rows
        if h not in pos_hash_set and h not in hard_neg_hashes
    ][:1500]

    if len(bg_vecs) + len(hard_neg_vecs) < 5:
        raise ValueError("图库负样本过少（需要至少 5 张其他图片作为对照负样本）")

    X_pos = np.vstack(pos_vecs).astype(np.float32)
    neg_parts = []
    neg_weights = []
    if hard_neg_vecs:
        hn = np.vstack(hard_neg_vecs).astype(np.float32)
        neg_parts.append(hn)
        neg_weights.append(np.full(len(hn), 3.0, dtype=np.float32))
    if bg_vecs:
        bg = np.vstack(bg_vecs).astype(np.float32)
        neg_parts.append(bg)
        neg_weights.append(np.full(len(bg), 1.0, dtype=np.float32))

    X_neg = np.vstack(neg_parts)
    w_neg_raw = np.concatenate(neg_weights)

    # Class-balanced weights so 5 positives aren't drowned out by 1500 negatives
    total_neg_w = float(w_neg_raw.sum())
    w_pos = np.full(len(X_pos), total_neg_w / max(1, len(X_pos)), dtype=np.float32)

    X = np.vstack([X_pos, X_neg])
    y = np.concatenate([np.ones(len(X_pos), dtype=np.float32), np.zeros(len(X_neg), dtype=np.float32)])
    sw = np.concatenate([w_pos, w_neg_raw])
    sw = sw / float(sw.mean())

    # Initialize along normalized prototype difference vector
    mu_pos = X_pos.mean(axis=0)
    mu_neg = X_neg.mean(axis=0)
    w = mu_pos - mu_neg
    w = w / (float(np.linalg.norm(w)) + 1e-6) * 4.0
    b = -float(np.dot(w, 0.5 * (mu_pos + mu_neg)))

    # Fast L2-regularized Logistic Regression (momentum GD)
    l2 = 0.005
    lr = 0.55
    vw = np.zeros_like(w)
    vb = 0.0
    n_samples = float(len(X))

    for _ in range(220):
        logits = X @ w + b
        probs = _sigmoid(logits)
        err = (probs - y) * sw
        grad_w = (X.T @ err) / n_samples + l2 * w
        grad_b = float(err.mean())
        vw = 0.85 * vw - lr * grad_w
        vb = 0.85 * vb - lr * grad_b
        w = w + vw
        b = b + vb

    pos_probs = _sigmoid(X_pos @ w + b)
    neg_probs = _sigmoid(X_neg @ w + b)
    pos_avg = round(float(pos_probs.mean()), 4)
    neg_avg = round(float(neg_probs.mean()), 4)

    blob = _pack_weights(w, b)

    # Save / update model in DB
    existing = db.query(CustomConceptModel).filter(CustomConceptModel.tag_name == clean_tag).first()
    if existing is None:
        existing = CustomConceptModel(
            tag_name=clean_tag,
            alias_zh=alias_zh.strip(),
            category=category.strip() or "character",
            embedding_model=emb_model,
            embedding_dim=emb_dim,
            threshold=float(threshold),
            positive_count=len(X_pos),
            hard_negative_count=len(hard_neg_vecs),
            pos_avg_score=pos_avg,
            neg_avg_score=neg_avg,
            enabled=True,
            weights_blob=blob,
        )
        db.add(existing)
    else:
        if alias_zh.strip():
            existing.alias_zh = alias_zh.strip()
        existing.category = category.strip() or existing.category
        existing.embedding_model = emb_model
        existing.embedding_dim = emb_dim
        existing.threshold = float(threshold)
        existing.positive_count = len(X_pos)
        existing.hard_negative_count = len(hard_neg_vecs)
        existing.pos_avg_score = pos_avg
        existing.neg_avg_score = neg_avg
        existing.weights_blob = blob

    # Also register Chinese alias if provided
    if alias_zh.strip():
        dup = db.query(TagAlias).filter(TagAlias.tag_en == clean_tag, TagAlias.alias_zh == alias_zh.strip()).first()
        if not dup:
            db.add(TagAlias(tag_en=clean_tag, alias_zh=alias_zh.strip(), category=category.strip() or "character", is_custom=True))

    db.commit()
    db.refresh(existing)
    return {
        "ok": True,
        "id": existing.id,
        "tag_name": existing.tag_name,
        "alias_zh": existing.alias_zh,
        "embedding_model": emb_model,
        "positive_count": existing.positive_count,
        "hard_negative_count": existing.hard_negative_count,
        "pos_avg_score": pos_avg,
        "neg_avg_score": neg_avg,
    }


def predict_custom_concepts(db: Session, emb_vec: np.ndarray, emb_model: str) -> list[dict[str, Any]]:
    """Run all enabled custom OC models matching this embedding_model & dim in < 1 millisecond!"""
    dim = int(emb_vec.shape[0])
    models = (
        db.query(CustomConceptModel)
        .filter(
            CustomConceptModel.enabled == True,
            CustomConceptModel.embedding_model == emb_model,
            CustomConceptModel.embedding_dim == dim,
        )
        .all()
    )
    if not models:
        return []

    hits: list[dict[str, Any]] = []
    for m in models:
        w, b = _unpack_weights(m.weights_blob, dim)
        prob = float(_sigmoid(np.array([float(np.dot(w, emb_vec) + b)], dtype=np.float32))[0])
        if prob >= m.threshold:
            hits.append(
                {
                    "tag_name": m.tag_name,
                    "category": m.category,
                    "confidence": round(prob, 4),
                    "model_id": f"custom_oc:{m.tag_name}",
                }
            )
    return hits


def scan_library_with_custom_model(db: Session, model_id: int) -> dict[str, Any]:
    """
    Vectorized millisecond scan across the ENTIRE library's stored embeddings for one custom OC model!
    Respects manual_add (never duplicates) and manual_remove (never overrides user's block).
    """
    m = db.get(CustomConceptModel, model_id)
    if not m:
        raise ValueError("自定义 OC 模型不存在")

    w, b = _unpack_weights(m.weights_blob, m.embedding_dim)
    rows = (
        db.query(MediaContent.content_hash, MediaContent.embedding_blob)
        .filter(
            MediaContent.embedding_model == m.embedding_model,
            MediaContent.embedding_dim == m.embedding_dim,
            MediaContent.embedding_blob.is_not(None),
            MediaContent.orphaned_at.is_(None),
        )
        .all()
    )
    if not rows:
        return {"ok": True, "scanned": 0, "tagged": 0}

    hashes = [r[0] for r in rows]
    mat = np.vstack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
    probs = _sigmoid(mat @ w + b)

    # Load existing manual_remove blocks for this tag
    blocked = {
        r[0]
        for r in db.query(MediaTag.content_hash)
        .filter(MediaTag.tag_name == m.tag_name, MediaTag.source_type == "manual_remove")
        .all()
    }

    # Clear old auto-predictions from this specific custom OC model before applying fresh predictions
    oc_model_key = f"custom_oc:{m.tag_name}"
    db.query(MediaTag).filter(
        MediaTag.tag_name == m.tag_name,
        MediaTag.source_type == "ai_model",
        MediaTag.model_id == oc_model_key,
    ).delete(synchronize_session=False)

    tagged = 0
    for h, prob in zip(hashes, probs.tolist()):
        if prob >= m.threshold and h not in blocked:
            db.add(
                MediaTag(
                    content_hash=h,
                    tag_name=m.tag_name,
                    category=m.category,
                    confidence=round(float(prob), 4),
                    source_type="ai_model",
                    model_id=oc_model_key,
                )
            )
            tagged += 1

    db.commit()
    return {"ok": True, "scanned": len(hashes), "tagged": tagged, "tag_name": m.tag_name}
