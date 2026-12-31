from __future__ import annotations

from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field


class TagDTO(BaseModel):
    tag_name: str
    alias_zh: str | None = None
    category: str = "general"
    confidence: float = 1.0
    source_type: str = "ai_model"
    model_id: str = ""


class MediaItemDTO(BaseModel):
    location_id: int
    content_hash: str
    file_path: str
    dir_path: str
    filename: str
    ext: str
    file_size: int
    width: int
    height: int
    media_type: str
    duration_sec: float = 0.0
    rating: str
    nsfw_score: float
    ai_source: str
    ai_score: float
    status: str
    volume_name: str = ""
    volume_online: bool = True
    is_protected: bool = False
    mtime: float = 0.0
    ctime: float = 0.0
    thumb_url: str
    raw_url: str
    ocr_text: str = ""
    tags: list[TagDTO] = Field(default_factory=list)
    similarity: float | None = None


class GallerySearchResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[MediaItemDTO]


class ManualTagRequest(BaseModel):
    content_hashes: list[str]
    add_tags: list[dict[str, str]] = Field(default_factory=list)  # [{"tag_name": "...", "category": "character", "alias_zh": "..."}]
    remove_tags: list[str] = Field(default_factory=list)


class ScanRootCreate(BaseModel):
    path: str
    label: str = ""
    library_type: str = "anime"  # anime | meme
    included: bool = True
    is_protected: bool = False
    scan_subdirs: bool = True
    participate_dedup: bool = True
    watch_enabled: bool = False
    ocr_enabled: bool = False
    ignore_patterns: str = ""


class ScanRootUpdate(BaseModel):
    label: str | None = None
    library_type: str | None = None
    included: bool | None = None
    is_protected: bool | None = None
    scan_subdirs: bool | None = None
    participate_dedup: bool | None = None
    watch_enabled: bool | None = None
    ocr_enabled: bool | None = None
    ignore_patterns: str | None = None


class ScanTriggerRequest(BaseModel):
    root_ids: list[int] | None = None
    library_type: str | None = None  # anime | meme | None(all)
    enqueue_untagged: bool = True
    priority: int = 50


class NotifyPathRequest(BaseModel):
    paths: list[str]
    priority: int = 80


class DedupQueryRequest(BaseModel):
    mode: str = "visual"  # exact | variant | lineart | custom
    scope: str = "anime"  # anime | meme | all
    min_similarity: float = 0.88
    ignore_same_folder: bool = False
    dir_prefix: str = ""
    exclude_dirs: list[str] = Field(default_factory=list)
    include_tags: list[str] = Field(default_factory=list)
    exclude_tags: list[str] = Field(default_factory=list)
    ratings: list[str] = Field(default_factory=list)
    max_groups: int = 200
    include_ai: bool = True
    max_ai_score: float = 1.0


class SelectionRule(BaseModel):
    rule: str
    # smallest_resolution | largest_resolution | earliest_mtime | latest_mtime |
    # smallest_size | largest_size | longest_filename | longest_path |
    # highest_ai_score | filename_contains | filename_not_contains
    value: str = ""
    enabled: bool = True


class SelectionAssistantRequest(BaseModel):
    groups: list[list[int]]  # list of groups of location_ids
    action: str = "by_group"  # by_group | by_text | by_dir
    rules: list[SelectionRule] = Field(default_factory=list)
    keep_existing: bool = True
    existing_marked: list[int] = Field(default_factory=list)
    # For by_text:
    text_field: str = "filename"  # filename | dir_path | tag
    text_pattern: str = ""
    use_regex: bool = False
    case_sensitive: bool = False
    unmark_mode: bool = False
    # For by_dir:
    target_dir: str = ""
    include_subdirs: bool = True
    dir_mode: str = "mark_outside"  # mark_outside | mark_inside


class BatchDeleteRequest(BaseModel):
    location_ids: list[int]
    delete_from_disk: bool = True
    force_protected: bool = False


class OrganizeFilterRequest(BaseModel):
    source_dir: str = ""
    exclude_dirs: list[str] = Field(default_factory=list)
    ratings: list[str] = Field(default_factory=lambda: ["explicit", "questionable"])
    min_nsfw_score: float = 0.0
    min_ai_score: float = 0.0
    max_ai_score: float = 1.0
    only_ai: bool = False
    required_tags: list[str] = Field(default_factory=list)
    excluded_tags: list[str] = Field(default_factory=list)
    page: int = 1
    page_size: int = 60


class MirrorTransferRequest(BaseModel):
    location_ids: list[int]
    source_root: str
    target_root: str
    reason: str = "nsfw_transfer"
    dry_run: bool = False


class WorkerRegisterRequest(BaseModel):
    worker_id: str
    name: str
    hostname: str = ""
    device_type: str = "cuda"
    gpu_name: str = ""
    max_batch_size: int = 4
    throttle_ms: int = 0
    max_concurrency: int = 1


class WorkerHeartbeatRequest(BaseModel):
    worker_id: str
    current_speed_ips: float = 0.0
    processed_delta: int = 0


class WorkerControlUpdate(BaseModel):
    paused: bool | None = None
    max_batch_size: int | None = None
    throttle_ms: int | None = None
    max_concurrency: int | None = None


class WorkerPullRequest(BaseModel):
    worker_id: str
    batch_size: int = 4


class WorkerTagOutput(BaseModel):
    tag_name: str
    category: str = "general"
    confidence: float


class WorkerResultItem(BaseModel):
    task_id: int
    content_hash: str
    model_id: str
    tags: list[WorkerTagOutput] = Field(default_factory=list)
    rating: str | None = None
    nsfw_score: float | None = None
    embedding: list[float] | None = None
    embedding_model: str | None = None
    ai_score: float | None = None
    ocr_text: str | None = None
    error: str | None = None


class WorkerSubmitRequest(BaseModel):
    worker_id: str
    results: list[WorkerResultItem]


class ModelCreateRequest(BaseModel):
    id: str
    name: str
    role: str = "tagger"  # tagger | embedder | ai_detector
    repo_id: str = ""
    model_filename: str = "model.onnx"
    tags_filename: str = "selected_tags.csv"
    input_size: int = 448
    description: str = ""


class RetagRequest(BaseModel):
    model_id: str
    dir_prefix: str = ""
    only_untagged_by_model: bool = True
    merge_strategy: str = "overwrite_keep_manual"  # overwrite_keep_manual | cross_validate
    priority: int = 60


class MountDeviceRequest(BaseModel):
    device_path: str  # e.g. /dev/sdb1
    mount_name: str = ""
    read_only: bool = False


class UnmountDeviceRequest(BaseModel):
    mount_point: str


class SettingsUpdateRequest(BaseModel):
    values: dict[str, Any]
