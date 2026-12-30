from __future__ import annotations

import threading
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from PIL import Image
from sqlalchemy.orm import Session

from ..database import SessionLocal, get_db
from ..models import FileLocation, MediaContent, ModelRegistry, TaskItem
from ..schemas import ModelCreateRequest, RetagRequest
from ..services.inference import BUILTIN_MODEL_META, inference_manager
from ..services.runtime_settings import get_setting

router = APIRouter(prefix="/api/models", tags=["models"])

_download_status: dict[str, dict] = {}
_ai_detect_job: dict = {"running": False, "processed": 0, "total": 0, "detected_ai": 0, "message": ""}


@router.get("")
def list_models(db: Session = Depends(get_db)):
    role_order = {"tagger": 0, "embedder": 1, "ai_detector": 2}
    rows = db.query(ModelRegistry).order_by(ModelRegistry.created_at.asc(), ModelRegistry.id.asc()).all()
    rows.sort(key=lambda m: (role_order.get(m.role, 9), m.created_at, m.id))
    return {
        "models": [
            {
                "id": m.id,
                "name": m.name,
                "role": m.role,
                "repo_id": m.repo_id,
                "model_filename": m.model_filename,
                "tags_filename": m.tags_filename,
                "local_dir": m.local_dir,
                "input_size": m.input_size,
                "is_default": m.is_default,
                "is_downloaded": m.is_downloaded,
                "description": m.description,
                "dataset_cutoff": BUILTIN_MODEL_META.get(m.id, {}).get("dataset_cutoff", ""),
                "vocab_label": BUILTIN_MODEL_META.get(m.id, {}).get("vocab_label", ""),
                "download_state": _download_status.get(m.id, {"state": "idle"}),
            }
            for m in rows
        ]
    }


@router.post("")
def register_custom_model(req: ModelCreateRequest, db: Session = Depends(get_db)):
    if db.get(ModelRegistry, req.id) is not None:
        raise HTTPException(400, "模型 ID 已存在")
    m = ModelRegistry(
        id=req.id.strip(),
        name=req.name.strip(),
        role=req.role,
        repo_id=req.repo_id.strip(),
        model_filename=req.model_filename.strip(),
        tags_filename=req.tags_filename.strip(),
        input_size=req.input_size,
        description=req.description.strip(),
        is_default=False,
        is_downloaded=False,
    )
    db.add(m)
    db.commit()
    return {"ok": True, "id": m.id}


@router.post("/{model_id}/set-default")
def set_default_model(model_id: str, db: Session = Depends(get_db)):
    m = db.get(ModelRegistry, model_id)
    if not m:
        raise HTTPException(404, "模型不存在")
    db.query(ModelRegistry).filter(ModelRegistry.role == m.role).update({"is_default": False})
    m.is_default = True
    db.commit()
    return {"ok": True}


@router.post("/{model_id}/download")
def download_model_async(model_id: str, db: Session = Depends(get_db)):
    m = db.get(ModelRegistry, model_id)
    if not m:
        raise HTTPException(404, "模型不存在")
    if _download_status.get(model_id, {}).get("state") == "downloading":
        return {"ok": True, "message": "正在下载中..."}

    _download_status[model_id] = {"state": "downloading", "message": "正在从 HuggingFace / 镜像站下载权重..."}

    def _run():
        sess = SessionLocal()
        try:
            res = inference_manager.download_model(sess, model_id)
            _download_status[model_id] = {"state": "done", "message": f"下载完成: {res.get('local_dir', '')}"}
        except Exception as exc:
            _download_status[model_id] = {"state": "error", "message": str(exc)}
        finally:
            sess.close()

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "message": "已开始后台下载"}


@router.post("/retag")
def enqueue_partial_retag(req: RetagRequest, db: Session = Depends(get_db)):
    """
    Re-tag a specific folder or entire library with a newer model (e.g., to recognize new gacha characters).
    Supports 'overwrite_keep_manual' or 'cross_validate' merge strategy.
    """
    m = db.get(ModelRegistry, req.model_id)
    if not m:
        raise HTTPException(404, "目标模型不存在")

    q = (
        db.query(MediaContent)
        .join(FileLocation, FileLocation.content_hash == MediaContent.content_hash)
        .filter(
            FileLocation.is_deleted == False,
            MediaContent.orphaned_at.is_(None),
            MediaContent.status != "incomplete",
        )
    )
    if req.dir_prefix:
        q = q.filter(FileLocation.dir_path.ilike(f"{req.dir_prefix}%"))

    rows = q.distinct().all()
    enqueued = 0
    for mc in rows:
        done_models = [x for x in (mc.tagged_models or "").split(",") if x]
        if req.only_untagged_by_model and req.model_id in done_models:
            continue
        db.add(
            TaskItem(
                content_hash=mc.content_hash,
                task_type="retag",
                model_id=req.model_id,
                merge_strategy=req.merge_strategy,
                priority=req.priority,
                status="queued",
            )
        )
        enqueued += 1
    db.commit()
    return {"ok": True, "enqueued": enqueued, "model_id": req.model_id, "merge_strategy": req.merge_strategy}


@router.get("/ai-detect-status")
def get_ai_detect_status():
    return dict(_ai_detect_job)


@router.post("/run-ai-detect")
def run_visual_ai_detect_backfill(
    only_unscored: bool = True,
    model_id: str = "",
    dir_prefix: str = "",
    db: Session = Depends(get_db),
):
    """Run a visual AI-image detector across existing library thumbnails without re-running the main tagger."""
    if _ai_detect_job["running"]:
        return {"ok": False, "message": "AI 视觉鉴图任务已在运行中"}

    if model_id.strip():
        m = db.get(ModelRegistry, model_id.strip())
    else:
        m = db.query(ModelRegistry).filter(ModelRegistry.role == "ai_detector", ModelRegistry.is_default == True).first()

    if not m or (m.id != "metadata-only" and not m.is_downloaded):
        raise HTTPException(400, "请先下载「AI-Anime-Detector ViT」（或其他视觉鉴图模型）并确保已就绪")

    chosen_model_id = m.id
    is_meta_only = chosen_model_id == "metadata-only"
    norm_dir = ""
    if dir_prefix.strip():
        from ..services.scanner import normalize_path

        norm_dir = normalize_path(dir_prefix.strip())

    # Visual AI detector -> dispatch to the distributed TaskItem queue so LAN GPU Workers process it at 20x+ speed!
    if not is_meta_only:
        from ..models import TaskItem

        q = db.query(MediaContent.content_hash).filter(
            MediaContent.orphaned_at.is_(None),
            MediaContent.status != "incomplete",
        )
        if norm_dir:
            q = (
                q.join(FileLocation, FileLocation.content_hash == MediaContent.content_hash)
                .filter(FileLocation.is_deleted == False, FileLocation.dir_path.ilike(f"{norm_dir}%"))
                .distinct()
            )
        if only_unscored:
            q = q.filter(MediaContent.ai_source == "none")
        else:
            q = q.filter(~MediaContent.ai_source.like("metadata_%"))

        target_hashes = [h for (h,) in q.all()]
        existing_q = {
            h
            for (h,) in db.query(TaskItem.content_hash)
            .filter(TaskItem.task_type == "ai_detect", TaskItem.status.in_(["queued", "leased"]))
            .all()
        }
        to_add = [h for h in target_hashes if h not in existing_q]
        for i in range(0, len(to_add), 2000):
            batch_rows = [
                TaskItem(
                    content_hash=h,
                    task_type="ai_detect",
                    model_id=chosen_model_id,
                    priority=60,
                    status="queued",
                )
                for h in to_add[i : i + 2000]
            ]
            db.bulk_save_objects(batch_rows)
            db.commit()
        return {
            "ok": True,
            "queued": len(to_add),
            "message": f"已将 {len(to_add)} 张图的视觉 AI 鉴图任务（{chosen_model_id}）加入队列，交由局域网 GPU 节点高速处理！",
        }

    _ai_detect_job.update({"running": True, "processed": 0, "total": 0, "detected_ai": 0, "message": "准备扫描..."})

    def _job():
        sess = SessionLocal()
        try:
            cache_dir = Path(get_setting(sess, "cache_dir"))
            q = sess.query(MediaContent).filter(
                MediaContent.orphaned_at.is_(None),
                MediaContent.status != "incomplete",
            )
            if norm_dir:
                q = (
                    q.join(FileLocation, FileLocation.content_hash == MediaContent.content_hash)
                    .filter(FileLocation.is_deleted == False, FileLocation.dir_path.ilike(f"{norm_dir}%"))
                    .distinct()
                )
            if only_unscored:
                q = q.filter(MediaContent.ai_source == "none")
            else:
                q = q.filter(~MediaContent.ai_source.like("metadata_%"))

            rows = q.all()
            _ai_detect_job["total"] = len(rows)
            if is_meta_only:
                from ..services.hasher import inspect_ai_metadata

                _ai_detect_job["message"] = f"正在使用元数据极速查 AI，共 {len(rows)} 张图..."
                for idx, mc in enumerate(rows, start=1):
                    loc = (
                        sess.query(FileLocation)
                        .filter(FileLocation.content_hash == mc.content_hash, FileLocation.is_deleted == False)
                        .first()
                    )
                    if loc and Path(loc.file_path).exists():
                        src, sc, summary = inspect_ai_metadata(loc.file_path)
                        if src != "none":
                            mc.ai_source = src
                            mc.ai_score = float(sc)
                            if summary:
                                mc.ai_meta_summary = summary
                            _ai_detect_job["detected_ai"] += 1
                    _ai_detect_job["processed"] += 1
                    if idx % 200 == 0:
                        sess.commit()
                sess.commit()
            else:
                _ai_detect_job["message"] = f"正在使用 {chosen_model_id} 批量鉴别 {len(rows)} 张图..."

                batch_size = 8
                for start in range(0, len(rows), batch_size):
                    chunk = rows[start : start + batch_size]
                    frames_list: list[list[Image.Image]] = []
                    for mc in chunk:
                        im_loaded: list[Image.Image] = []
                        if mc.thumb_path:
                            tp = cache_dir / mc.thumb_path
                            if tp.exists():
                                try:
                                    with Image.open(tp) as tim:
                                        im_loaded = [tim.convert("RGB")]
                                except Exception:
                                    pass
                        frames_list.append(im_loaded)

                    scores = inference_manager.infer_ai_score_batch(sess, frames_list, model_id=chosen_model_id)
                    for mc, sc in zip(chunk, scores):
                        if sc is not None and not mc.ai_source.startswith("metadata_"):
                            mc.ai_score = float(sc)
                            mc.ai_source = "model" if sc >= 0.5 else "model_real"
                            if sc >= 0.75:
                                _ai_detect_job["detected_ai"] += 1
                        _ai_detect_job["processed"] += 1
                    sess.commit()

            _ai_detect_job["message"] = f"完成！共检测 {_ai_detect_job['processed']} 张，识别出疑似 AI 图 {_ai_detect_job['detected_ai']} 张。"
        except Exception as exc:
            _ai_detect_job["message"] = f"异常: {exc}"
        finally:
            _ai_detect_job["running"] = False
            sess.close()

    threading.Thread(target=_job, daemon=True, name="amt-ai-detect").start()
    return {"ok": True, "message": f"已开始后台批量视觉 AI 鉴图（模型：{chosen_model_id}）"}
