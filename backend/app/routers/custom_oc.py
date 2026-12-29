from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import CustomConceptModel, MediaTag
from ..services.auth import require_admin
from ..services.custom_oc import list_trainable_candidates, scan_library_with_custom_model, train_custom_concept

router = APIRouter(prefix="/api/custom-oc", tags=["custom_oc_trainer"])


class TrainOCRequest(BaseModel):
    tag_name: str
    alias_zh: str = ""
    category: str = "character"
    threshold: float = 0.75
    include_ai_positives: bool = False


class UpdateOCRequest(BaseModel):
    enabled: bool | None = None
    threshold: float | None = None
    alias_zh: str | None = None


@router.get("")
def list_custom_oc_models(db: Session = Depends(get_db)):
    rows = db.query(CustomConceptModel).order_by(CustomConceptModel.updated_at.desc()).all()
    candidates = list_trainable_candidates(db, min_samples=3)
    return {
        "models": [
            {
                "id": m.id,
                "tag_name": m.tag_name,
                "alias_zh": m.alias_zh,
                "category": m.category,
                "embedding_model": m.embedding_model,
                "embedding_dim": m.embedding_dim,
                "threshold": m.threshold,
                "positive_count": m.positive_count,
                "hard_negative_count": m.hard_negative_count,
                "pos_avg_score": m.pos_avg_score,
                "neg_avg_score": m.neg_avg_score,
                "enabled": m.enabled,
                "updated_at": m.updated_at.isoformat() if m.updated_at else "",
            }
            for m in rows
        ],
        "candidates": candidates,
    }


@router.post("/train", dependencies=[Depends(require_admin)])
def api_train_custom_oc(req: TrainOCRequest, db: Session = Depends(get_db)):
    try:
        return train_custom_concept(
            db,
            tag_name=req.tag_name,
            alias_zh=req.alias_zh,
            category=req.category,
            threshold=req.threshold,
            include_ai_positives=req.include_ai_positives,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/{model_id}/scan-library", dependencies=[Depends(require_admin)])
def api_scan_library_oc(model_id: int, db: Session = Depends(get_db)):
    try:
        return scan_library_with_custom_model(db, model_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.patch("/{model_id}", dependencies=[Depends(require_admin)])
def api_update_oc(model_id: int, req: UpdateOCRequest, db: Session = Depends(get_db)):
    m = db.get(CustomConceptModel, model_id)
    if not m:
        raise HTTPException(404, "模型不存在")
    if req.enabled is not None:
        m.enabled = req.enabled
    if req.threshold is not None:
        m.threshold = float(req.threshold)
    if req.alias_zh is not None:
        m.alias_zh = req.alias_zh.strip()
    db.commit()
    return {"ok": True}


@router.delete("/{model_id}", dependencies=[Depends(require_admin)])
def api_delete_oc(
    model_id: int,
    remove_predicted_tags: bool = Query(True),
    db: Session = Depends(get_db),
):
    m = db.get(CustomConceptModel, model_id)
    if not m:
        raise HTTPException(404, "模型不存在")
    if remove_predicted_tags:
        db.query(MediaTag).filter(
            MediaTag.tag_name == m.tag_name,
            MediaTag.source_type == "ai_model",
            MediaTag.model_id == f"custom_oc:{m.tag_name}",
        ).delete(synchronize_session=False)
    db.delete(m)
    db.commit()
    return {"ok": True}
