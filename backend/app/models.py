from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Volume(Base):
    """Represents a storage pool or removable external drive (e.g., NTFS HDD in cage)."""

    __tablename__ = "volumes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    uuid: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    mount_point: Mapped[str] = mapped_column(String(512), nullable=False)
    fs_type: Mapped[str] = mapped_column(String(64), default="unknown")
    is_removable: Mapped[bool] = mapped_column(Boolean, default=False)
    is_online: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    locations: Mapped[list["FileLocation"]] = relationship(back_populates="volume")


class ScanRoot(Base):
    """Configured scan locations (inspired by Duplicate Cleaner Pro 5)."""

    __tablename__ = "scan_roots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    path: Mapped[str] = mapped_column(String(1024), unique=True, nullable=False)
    label: Mapped[str] = mapped_column(String(200), default="")
    library_type: Mapped[str] = mapped_column(String(16), default="anime", index=True)  # anime | meme
    volume_id: Mapped[int | None] = mapped_column(ForeignKey("volumes.id"), nullable=True)
    included: Mapped[bool] = mapped_column(Boolean, default=True)  # True=include, False=exclude
    is_protected: Mapped[bool] = mapped_column(Boolean, default=False)  # Prevent accidental deletion
    scan_subdirs: Mapped[bool] = mapped_column(Boolean, default=True)
    participate_dedup: Mapped[bool] = mapped_column(Boolean, default=True)
    watch_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    ocr_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    ignore_patterns: Mapped[str] = mapped_column(Text, default="")  # newline or comma separated globs
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MediaContent(Base):
    """Content-addressed media record keyed by BLAKE3 hash. Survives renames & drive migration."""

    __tablename__ = "media_contents"

    content_hash: Mapped[str] = mapped_column(String(128), primary_key=True)
    media_type: Mapped[str] = mapped_column(String(32), default="image", index=True)  # image | gif | video
    mime_type: Mapped[str] = mapped_column(String(64), default="image/jpeg")
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    width: Mapped[int] = mapped_column(Integer, default=0, index=True)
    height: Mapped[int] = mapped_column(Integer, default=0, index=True)
    duration_sec: Mapped[float] = mapped_column(Float, default=0.0)
    frame_count: Mapped[int] = mapped_column(Integer, default=1)

    # Thumbnail relative path under cache_dir
    thumb_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    preview_path: Mapped[str | None] = mapped_column(String(512), nullable=True)  # animated/video preview

    # Rating & NSFW
    rating: Mapped[str] = mapped_column(String(32), default="unknown", index=True)  # general|sensitive|questionable|explicit|unknown
    nsfw_score: Mapped[float] = mapped_column(Float, default=0.0, index=True)

    # Dual-layer AI-generated image detection
    ai_source: Mapped[str] = mapped_column(String(64), default="none")  # none | metadata_sd | metadata_nai | metadata_comfy | model
    ai_score: Mapped[float] = mapped_column(Float, default=0.0, index=True)
    ai_metadata_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Perceptual hash + local embedding backup (float32 bytes)
    phash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    ocr_text: Mapped[str] = mapped_column(Text, default="")
    embedding_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    embedding_dim: Mapped[int] = mapped_column(Integer, default=0)
    embedding_blob: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)

    # Tagging status & model tracking (comma-separated model_ids already run)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)  # pending|processing|done|incomplete|error
    tagged_models: Mapped[str] = mapped_column(Text, default="")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Orphan GC tracking: set when reference count across ALL volumes (online + offline) hits 0
    orphaned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    locations: Mapped[list["FileLocation"]] = relationship(
        back_populates="content", cascade="all, delete-orphan"
    )
    tags: Mapped[list["MediaTag"]] = relationship(
        back_populates="content", cascade="all, delete-orphan"
    )


class FileLocation(Base):
    """Concrete file path on a specific volume pointing to a MediaContent."""

    __tablename__ = "file_locations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    content_hash: Mapped[str] = mapped_column(
        ForeignKey("media_contents.content_hash", ondelete="CASCADE"), nullable=False, index=True
    )
    volume_id: Mapped[int] = mapped_column(ForeignKey("volumes.id"), nullable=False, index=True)
    file_path: Mapped[str] = mapped_column(String(1500), unique=True, nullable=False)
    dir_path: Mapped[str] = mapped_column(String(1200), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    ext: Mapped[str] = mapped_column(String(32), default="", index=True)
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    mtime: Mapped[float] = mapped_column(Float, default=0.0)
    ctime: Mapped[float] = mapped_column(Float, default=0.0)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    last_verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    content: Mapped["MediaContent"] = relationship(back_populates="locations")
    volume: Mapped["Volume"] = relationship(back_populates="locations")


class MediaTag(Base):
    """Layered tag storage supporting manual lock/block and multi-model cross-validation."""

    __tablename__ = "media_tags"
    __table_args__ = (
        UniqueConstraint("content_hash", "tag_name", "source_type", "model_id", name="uq_media_tag_src"),
        Index("ix_media_tags_tag_conf", "tag_name", "confidence"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    content_hash: Mapped[str] = mapped_column(
        ForeignKey("media_contents.content_hash", ondelete="CASCADE"), nullable=False, index=True
    )
    tag_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(32), default="general", index=True)  # general|character|copyright|artist|rating|meta
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    source_type: Mapped[str] = mapped_column(String(32), default="ai_model", index=True)  # manual_add | manual_remove | ai_model
    model_id: Mapped[str] = mapped_column(String(128), default="", index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    content: Mapped["MediaContent"] = relationship(back_populates="tags")


class TagAlias(Base):
    """Chinese <-> English Danbooru tag mapping & custom user character aliases."""

    __tablename__ = "tag_aliases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tag_en: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    alias_zh: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(32), default="general")
    is_custom: Mapped[bool] = mapped_column(Boolean, default=False)


class ModelRegistry(Base):
    """Registered ONNX models (taggers, visual embedders, AI-image detectors)."""

    __tablename__ = "model_registry"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, index=True)  # tagger | embedder | ai_detector
    repo_id: Mapped[str] = mapped_column(String(256), default="")
    model_filename: Mapped[str] = mapped_column(String(256), default="model.onnx")
    tags_filename: Mapped[str] = mapped_column(String(256), default="selected_tags.csv")
    local_dir: Mapped[str] = mapped_column(String(512), default="")
    input_size: Mapped[int] = mapped_column(Integer, default=448)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    is_downloaded: Mapped[bool] = mapped_column(Boolean, default=False)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TaskItem(Base):
    """Persistent resumable priority job queue for tagging/embedding/video processing."""

    __tablename__ = "task_items"
    __table_args__ = (
        Index("ix_task_status_prio", "status", "priority", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    task_type: Mapped[str] = mapped_column(String(32), default="full_infer")  # full_infer | retag | embed
    model_id: Mapped[str] = mapped_column(String(128), default="")
    merge_strategy: Mapped[str] = mapped_column(String(32), default="overwrite_keep_manual")  # overwrite_keep_manual | cross_validate
    priority: Mapped[int] = mapped_column(Integer, default=50)  # Lower = higher priority (10=manual, 50=batch, 90=watcher idle)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)  # queued | leased | done | failed
    leased_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    leased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class WorkerNode(Base):
    """Connected LAN GPU/CPU worker nodes with remote throttling controls."""

    __tablename__ = "worker_nodes"

    worker_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    hostname: Mapped[str] = mapped_column(String(200), default="")
    device_type: Mapped[str] = mapped_column(String(64), default="cpu")  # cuda | directml | openvino | cpu
    gpu_name: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(32), default="online")  # online | paused | offline
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    max_batch_size: Mapped[int] = mapped_column(Integer, default=4)
    throttle_ms: Mapped[int] = mapped_column(Integer, default=0)  # Sleep ms between batches to cap GPU load
    max_concurrency: Mapped[int] = mapped_column(Integer, default=1)
    processed_count: Mapped[int] = mapped_column(Integer, default=0)
    current_speed_ips: Mapped[float] = mapped_column(Float, default=0.0)
    last_heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TransferLog(Base):
    """Auditable log for mirror-path NSFW/AI moves supporting one-click Undo."""

    __tablename__ = "transfer_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    location_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    src_path: Mapped[str] = mapped_column(String(1500), nullable=False)
    dst_path: Mapped[str] = mapped_column(String(1500), nullable=False)
    reason: Mapped[str] = mapped_column(String(128), default="nsfw_transfer")
    status: Mapped[str] = mapped_column(String(32), default="moved")  # moved | undone | failed
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AppSetting(Base):
    """Runtime-editable JSON key-value settings (cache dir, templates, thresholds, GC days)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class WebAuthnCredential(Base):
    """Registered Windows Hello / Passkey credentials for passwordless admin unlock."""

    __tablename__ = "webauthn_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    credential_id: Mapped[str] = mapped_column(String(512), unique=True, nullable=False, index=True)
    public_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    sign_count: Mapped[int] = mapped_column(Integer, default=0)
    device_name: Mapped[str] = mapped_column(String(200), default="Windows Hello")
    rp_id: Mapped[str] = mapped_column(String(256), default="localhost")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CustomConceptModel(Base):
    """Lightweight Few-Shot linear probe trained on frozen visual embeddings (DINOv2 / structural) for OCs & new characters."""

    __tablename__ = "custom_concept_models"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tag_name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False, index=True)
    alias_zh: Mapped[str] = mapped_column(String(200), default="")
    category: Mapped[str] = mapped_column(String(32), default="character")
    embedding_model: Mapped[str] = mapped_column(String(128), nullable=False)
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False)
    threshold: Mapped[float] = mapped_column(Float, default=0.75)
    positive_count: Mapped[int] = mapped_column(Integer, default=0)
    hard_negative_count: Mapped[int] = mapped_column(Integer, default=0)
    pos_avg_score: Mapped[float] = mapped_column(Float, default=0.0)
    neg_avg_score: Mapped[float] = mapped_column(Float, default=0.0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    weights_blob: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)  # float32 [w..., b]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
