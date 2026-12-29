from __future__ import annotations

import base64
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import io
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import SessionLocal
from ..models import FileLocation, MediaContent, MediaTag, ModelRegistry, ScanRoot, TaskItem, WorkerNode
from .custom_oc import predict_custom_concepts
from .dedup import is_path_protected
from .inference import inference_manager
from .media_io import extract_media_frames
from .ocr import ocr_engine
from .runtime_settings import get_setting
from .scanner import normalize_path, run_orphan_gc
from .vector_store import vector_store

logger = logging.getLogger(__name__)


def apply_inference_results(
    db: Session,
    content_hash: str,
    model_id: str,
    tags: list[dict[str, Any]],
    rating: str | None = None,
    nsfw_score: float | None = None,
    embedding: list[float] | None = None,
    embedding_model: str | None = None,
    ai_score: float | None = None,
    merge_strategy: str = "overwrite_keep_manual",
) -> None:
    """
    Write AI inference output into MediaContent & MediaTag with:
    1. Manual lock protection (manual_add is NEVER overwritten; manual_remove stays blocked).
    2. Vocabulary-aware multi-model fusion (overwrite_keep_manual vs cross_validate).
    """
    mc = db.get(MediaContent, content_hash)
    if mc is None:
        return

    # Existing manual tags are sacred
    manual_rows = (
        db.query(MediaTag)
        .filter(
            MediaTag.content_hash == content_hash,
            MediaTag.source_type.in_(["manual_add", "manual_remove"]),
        )
        .all()
    )
    blocked_tags = {r.tag_name for r in manual_rows if r.source_type == "manual_remove"}

    if merge_strategy == "overwrite_keep_manual":
        # Remove old AI tags from this model (or previous AI models), preserve all manual tags
        db.query(MediaTag).filter(
            MediaTag.content_hash == content_hash,
            MediaTag.source_type == "ai_model",
        ).delete(synchronize_session=False)
        for t in tags:
            tname = str(t["tag_name"]).strip().lower()
            if not tname or tname in blocked_tags:
                continue
            db.add(
                MediaTag(
                    content_hash=content_hash,
                    tag_name=tname,
                    category=str(t.get("category", "general")),
                    confidence=float(t.get("confidence", 0.5)),
                    source_type="ai_model",
                    model_id=model_id,
                )
            )
    else:
        # Cross-validation & vocabulary-aware fusion:
        # Keep other models' AI tags; replace only this model_id's own previous outputs.
        # Effective query layer aggregates across models & boosts tags agreed upon by multiple models!
        db.query(MediaTag).filter(
            MediaTag.content_hash == content_hash,
            MediaTag.source_type == "ai_model",
            MediaTag.model_id == model_id,
        ).delete(synchronize_session=False)

        other_ai_rows = (
            db.query(MediaTag)
            .filter(
                MediaTag.content_hash == content_hash,
                MediaTag.source_type == "ai_model",
                MediaTag.model_id != model_id,
            )
            .all()
        )
        other_map = {r.tag_name: r for r in other_ai_rows}

        for t in tags:
            tname = str(t["tag_name"]).strip().lower()
            if not tname or tname in blocked_tags:
                continue
            conf = float(t.get("confidence", 0.5))
            # If corroborated by another model, boost confidence slightly (capped at 0.999)
            if tname in other_map:
                conf = min(0.999, round((conf + other_map[tname].confidence) / 2.0 + 0.12, 4))
                other_map[tname].confidence = conf
            db.add(
                MediaTag(
                    content_hash=content_hash,
                    tag_name=tname,
                    category=str(t.get("category", "general")),
                    confidence=conf,
                    source_type="ai_model",
                    model_id=model_id,
                )
            )

    if rating:
        mc.rating = rating
    if nsfw_score is not None:
        mc.nsfw_score = float(nsfw_score)

    # Only update model-based ai_score if not already 100% confirmed by PNG/EXIF metadata
    if ai_score is not None and not mc.ai_source.startswith("metadata_"):
        mc.ai_score = max(float(mc.ai_score), float(ai_score))
        if ai_score >= 0.5:
            mc.ai_source = "model"

    if embedding is not None and len(embedding) > 0:
        vector_store.upsert(db, content_hash, np.asarray(embedding, dtype=np.float32), embedding_model or "remote-embedder")

    existing_models = [m for m in (mc.tagged_models or "").split(",") if m]
    if model_id and model_id not in existing_models:
        existing_models.append(model_id)
    mc.tagged_models = ",".join(existing_models)
    mc.status = "done"
    mc.error_message = None


def prepare_image_payload_for_worker(db: Session, content_hash: str, max_dim: int = 512) -> list[str]:
    """
    Encode 1..N resized RGB JPEG frames as base64 for LAN GPU Worker transfer.
    Even over 1G/10G LAN, sending 512px JPEGs (~40 KB each) lets any Windows PC accelerate tagging WITHOUT mounting SMB!
    """
    mc = db.get(MediaContent, content_hash)
    if not mc:
        return []

    # Fast path for static images: send the already-generated 512px SSD WebP thumbnail bytes directly!
    # Avoids reading 10-30MB PNGs from mechanical/NTFS HDD and eliminates NAS CPU resize/re-encode overhead.
    if mc.media_type == "image" and mc.thumb_path:
        tp = Path(get_setting(db, "cache_dir")) / mc.thumb_path
        if tp.exists():
            try:
                return [base64.b64encode(tp.read_bytes()).decode("ascii")]
            except OSError:
                pass

    loc = (
        db.query(FileLocation)
        .filter(FileLocation.content_hash == content_hash, FileLocation.is_deleted == False)
        .first()
    )
    frames: list[Image.Image] = []
    max_frames = int(get_setting(db, "video_max_frames", 12))
    infer_device = str(get_setting(db, "local_infer_device", "auto") or "auto")
    cpu_threads = int(get_setting(db, "local_cpu_threads", 4) or 4)

    if loc and Path(loc.file_path).exists():
        try:
            frames = extract_media_frames(
                loc.file_path,
                mc.media_type,
                max_frames=max_frames,
                infer_device=infer_device,
                cpu_threads=cpu_threads,
            )
        except Exception:
            frames = []

    if not frames and mc.thumb_path:
        tp = Path(get_setting(db, "cache_dir")) / mc.thumb_path
        if tp.exists():
            with Image.open(tp) as tim:
                frames = [tim.convert("RGB")]

    encoded: list[str] = []
    for im in frames:
        copy = im.copy()
        copy.thumbnail((max_dim, max_dim), Image.Resampling.BICUBIC)
        buf = io.BytesIO()
        copy.save(buf, format="JPEG", quality=92)
        encoded.append(base64.b64encode(buf.getvalue()).decode("ascii"))
    return encoded


class TaskQueueManager:
    """
    Manages:
    - Resumable priority queue (reclaims stale leases if a LAN GPU PC shuts down mid-task!).
    - Optional local CPU worker loop (low priority, thread-capped for TrueNAS i7-8700).
    - Daily background Orphan GC (respects 30-day window & offline volumes).
    """

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._paused = False
        self._thread: threading.Thread | None = None
        self._last_gc_ts = 0.0
        self._last_status_msg = "空闲"
        self._local_speed_ips = 0.0

    @property
    def paused(self) -> bool:
        return self._paused

    def set_paused(self, paused: bool) -> None:
        self._paused = paused

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="amt-local-worker")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def reclaim_stale_leases(self, db: Session, lease_timeout_sec: int = 180) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=lease_timeout_sec)
        stale = (
            db.query(TaskItem)
            .filter(TaskItem.status == "leased", TaskItem.leased_at < cutoff)
            .all()
        )
        for t in stale:
            t.status = "queued"
            t.leased_by = None
            t.leased_at = None
        if stale:
            db.commit()
        return len(stale)

    def lease_batch(self, db: Session, worker_id: str, batch_size: int = 4) -> list[dict[str, Any]]:
        if self._paused:
            return []
        self.reclaim_stale_leases(db)

        default_tagger = (
            db.query(ModelRegistry).filter(ModelRegistry.role == "tagger", ModelRegistry.is_default == True).first()
        )
        default_model_id = default_tagger.id if default_tagger else "wd-vit-tagger-v3"

        tasks = (
            db.query(TaskItem)
            .filter(TaskItem.status == "queued")
            .order_by(TaskItem.priority.asc(), TaskItem.created_at.asc())
            .limit(max(1, min(batch_size, 32)))
            .all()
        )
        if not tasks:
            return []

        now = datetime.now(timezone.utc)
        payloads: list[dict[str, Any]] = []
        for t in tasks:
            t.status = "leased"
            t.leased_by = worker_id
            t.leased_at = now
            t.attempts += 1
            frames_b64 = prepare_image_payload_for_worker(db, t.content_hash)
            if not frames_b64:
                t.status = "failed"
                t.error_message = "no readable image frames"
                continue
            payloads.append(
                {
                    "task_id": t.id,
                    "content_hash": t.content_hash,
                    "task_type": t.task_type,
                    "model_id": t.model_id or default_model_id,
                    "merge_strategy": t.merge_strategy,
                    "frames_b64": frames_b64,
                }
            )
        db.commit()
        return payloads

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                now_mono = time.monotonic()
                # Periodic Orphan GC every 6 hours
                if now_mono - self._last_gc_ts > 6 * 3600:
                    db = SessionLocal()
                    try:
                        run_orphan_gc(db, force_all=False)
                        self._last_gc_ts = now_mono
                    finally:
                        db.close()

                if self._paused:
                    self._last_status_msg = "队列已暂停"
                    time.sleep(1.5)
                    continue

                db = SessionLocal()
                try:
                    self.reclaim_stale_leases(db)
                    local_enabled = bool(get_setting(db, "local_cpu_enabled", True))
                    if not local_enabled:
                        self._last_status_msg = "本机推理已关闭（仅等待局域网 GPU 节点）"
                        time.sleep(2.0)
                        continue

                    # Check if default tagger model is downloaded before pulling locally
                    default_tagger = (
                        db.query(ModelRegistry)
                        .filter(ModelRegistry.role == "tagger", ModelRegistry.is_default == True)
                        .first()
                    )
                    if not default_tagger or not default_tagger.is_downloaded:
                        self._last_status_msg = "待下载本地打标模型（或等待局域网 GPU 节点接管）"
                        time.sleep(3.0)
                        continue

                    # If active LAN GPU workers are online and not paused, let them grab priority work slightly ahead
                    recent_cut = datetime.now(timezone.utc) - timedelta(seconds=30)
                    active_gpu_workers = (
                        db.query(func.count(WorkerNode.worker_id))
                        .filter(WorkerNode.paused == False, WorkerNode.last_heartbeat_at >= recent_cut)
                        .scalar()
                        or 0
                    )

                    batch_size = max(1, min(32, int(get_setting(db, "local_batch_size", 4) or 4)))
                    tasks = (
                        db.query(TaskItem)
                        .filter(TaskItem.status == "queued")
                        .order_by(TaskItem.priority.asc(), TaskItem.created_at.asc())
                        .limit(batch_size)
                        .all()
                    )
                    if not tasks:
                        self._last_status_msg = "队列空闲"
                        self._local_speed_ips = 0.0
                        time.sleep(1.5)
                        continue

                    now = datetime.now(timezone.utc)
                    for t in tasks:
                        t.status = "leased"
                        t.leased_by = "master-local"
                        t.leased_at = now
                        t.attempts += 1
                    db.commit()

                    dev_tag = str(get_setting(db, "local_infer_device", "auto"))
                    self._last_status_msg = f"本机推理({dev_tag}) 批量处理 {len(tasks)} 张..."
                    t0 = time.monotonic()
                    self._process_local_batch(db, tasks, default_tagger.id)
                    elapsed = max(0.01, time.monotonic() - t0)
                    self._local_speed_ips = round(len(tasks) / elapsed, 2)

                    if active_gpu_workers > 0:
                        time.sleep(0.4)  # Yield slightly when LAN GPUs are helping
                finally:
                    db.close()
            except Exception as exc:
                logger.warning("Local worker loop error: %s", exc)
                self._last_status_msg = f"异常: {exc}"
                time.sleep(3.0)

    def _process_local_batch(self, db: Session, tasks: list[TaskItem], default_model_id: str) -> None:
        max_frames = int(get_setting(db, "video_max_frames", 12))
        cache_dir = Path(get_setting(db, "cache_dir"))
        infer_device = str(get_setting(db, "local_infer_device", "auto") or "auto")
        cpu_threads = int(get_setting(db, "local_cpu_threads", 4) or 4)

        # Resolve file paths from DB first
        load_specs: list[tuple[TaskItem, str | None, str, str | None]] = []
        for task in tasks:
            mc = db.get(MediaContent, task.content_hash)
            if not mc:
                task.status = "failed"
                task.error_message = "MediaContent missing"
                continue
            loc = (
                db.query(FileLocation)
                .filter(FileLocation.content_hash == task.content_hash, FileLocation.is_deleted == False)
                .first()
            )
            fpath = loc.file_path if (loc and Path(loc.file_path).exists()) else None
            tpath = str(cache_dir / mc.thumb_path) if mc.thumb_path else None
            load_specs.append((task, fpath, mc.media_type, tpath))

        def _load_one(spec: tuple[TaskItem, str | None, str, str | None]) -> list[Image.Image]:
            _t, fpath, mtype, tpath = spec
            if fpath:
                try:
                    return extract_media_frames(
                        fpath,
                        mtype,
                        max_frames=max_frames,
                        infer_device=infer_device,
                        cpu_threads=cpu_threads,
                    )
                except Exception:
                    pass
            if tpath and Path(tpath).exists():
                try:
                    with Image.open(tpath) as tim:
                        return [tim.convert("RGB")]
                except Exception:
                    pass
            return []

        # Parallel disk/video decode honoring local_cpu_threads so image loading never starves the GPU
        decode_workers = min(max(1, cpu_threads), max(1, len(load_specs)))
        with ThreadPoolExecutor(max_workers=decode_workers) as pool:
            loaded_frames = list(pool.map(_load_one, load_specs))

        # Group valid tasks by target model_id for true GPU batched inference
        by_model: dict[str, list[tuple[TaskItem, list[Image.Image]]]] = defaultdict(list)
        for (task, _fp, _mt, _tp), frames in zip(load_specs, loaded_frames):
            if not frames:
                task.status = "failed"
                task.error_message = "Unable to load frames"
                continue
            mid = task.model_id or default_model_id
            by_model[mid].append((task, frames))

        # Pre-load directories with OCR enabled so new memes get OCR automatically during tagging!
        ocr_roots = [
            normalize_path(r.path)
            for r in db.query(ScanRoot).filter(ScanRoot.included == True, ScanRoot.ocr_enabled == True).all()
        ]

        for mid, group in by_model.items():
            try:
                frames_list = [frames for _t, frames in group]
                batch_tag_outs = inference_manager.infer_tags_batch(db, frames_list, model_id=mid)
                batch_ai_scores = inference_manager.infer_ai_score_batch(db, frames_list)
                for (task, frames), tag_out, ai_sc in zip(group, batch_tag_outs, batch_ai_scores):
                    emb_vec, emb_model = inference_manager.infer_embedding(db, frames)
                    oc_hits = predict_custom_concepts(db, emb_vec, emb_model)
                    merged_tags = list(tag_out["tags"])
                    for oh in oc_hits:
                        merged_tags.append(
                            {"tag_name": oh["tag_name"], "category": oh["category"], "confidence": oh["confidence"]}
                        )
                    apply_inference_results(
                        db,
                        content_hash=task.content_hash,
                        model_id=tag_out["model_id"],
                        tags=merged_tags,
                        rating=tag_out["rating"],
                        nsfw_score=tag_out["nsfw_score"],
                        embedding=emb_vec.tolist(),
                        embedding_model=emb_model,
                        ai_score=ai_sc,
                        merge_strategy=task.merge_strategy,
                    )
                    # Run RapidOCR ONLY if this file belongs to an ocr_enabled ScanRoot
                    if ocr_roots and frames:
                        mc_obj = db.get(MediaContent, task.content_hash)
                        if mc_obj and not (mc_obj.ocr_text or "").strip():
                            loc_obj = (
                                db.query(FileLocation)
                                .filter(FileLocation.content_hash == task.content_hash, FileLocation.is_deleted == False)
                                .first()
                            )
                            if loc_obj and is_path_protected(loc_obj.file_path, ocr_roots):
                                mc_obj.ocr_text = ocr_engine.extract_text(frames[0])
                    task.status = "done"
                    task.error_message = None
            except Exception as exc:
                logger.warning("Local batch inference failed (%s): %s", mid, exc)
                for task, _frames in group:
                    task.status = "failed" if task.attempts >= 3 else "queued"
                    task.error_message = str(exc)
                    task.leased_by = None

        db.commit()

    def queue_stats(self, db: Session) -> dict[str, Any]:
        counts = dict(db.query(TaskItem.status, func.count(TaskItem.id)).group_by(TaskItem.status).all())
        total_media = db.query(func.count(MediaContent.content_hash)).filter(MediaContent.orphaned_at.is_(None)).scalar() or 0
        done_media = (
            db.query(func.count(MediaContent.content_hash))
            .filter(MediaContent.orphaned_at.is_(None), MediaContent.status == "done")
            .scalar()
            or 0
        )
        orphaned_cnt = db.query(func.count(MediaContent.content_hash)).filter(MediaContent.orphaned_at.is_not(None)).scalar() or 0
        return {
            "paused": self._paused,
            "local_status": self._last_status_msg,
            "local_speed_ips": self._local_speed_ips,
            "queued": int(counts.get("queued", 0)),
            "leased": int(counts.get("leased", 0)),
            "done": int(counts.get("done", 0)),
            "failed": int(counts.get("failed", 0)),
            "total_media": int(total_media),
            "tagged_media": int(done_media),
            "orphaned_cache_count": int(orphaned_cnt),
            "vector_backend": vector_store.backend_name,
        }


task_manager = TaskQueueManager()
