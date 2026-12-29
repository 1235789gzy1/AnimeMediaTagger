from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from sqlalchemy.orm import Session

from ..config import settings
from ..models import AppSetting


DEFAULT_RUNTIME_SETTINGS: dict[str, Any] = {
    "cache_dir": settings.cache_dir,
    "models_dir": settings.models_dir,
    "hf_endpoint": settings.hf_endpoint,
    "local_cpu_enabled": settings.local_cpu_enabled,
    "local_infer_device": "auto",  # auto | cuda | directml | openvino_gpu | openvino_cpu | cpu
    "local_cpu_threads": settings.local_cpu_threads,
    "local_batch_size": 4,
    "local_gpu_mem_limit_mb": 0,
    "orphan_retention_days": settings.orphan_retention_days,
    "watcher_debounce_seconds": settings.watcher_debounce_seconds,
    "periodic_scan_minutes": settings.periodic_scan_minutes,
    "tag_threshold": settings.default_tag_threshold,
    "char_threshold": settings.default_char_threshold,
    "nsfw_explicit_threshold": 0.50,
    "ai_exclude_default_threshold": 0.85,
    "video_max_frames": 12,
    "meme_dirs": [],  # Default folder prefixes for standalone frontend-meme (e.g. ["/mnt/pool/图片/搞笑"])
    "download_templates": [
        {
            "id": "original",
            "name": "保留原文件名",
            "pattern": "{orig_stem}.{ext}",
        },
        {
            "id": "anime_code",
            "name": "分类+分级+来源-原名 (如 2RPixiv-60412621.jpg)",
            "pattern": "{category}{rating_code}{source}-{orig_stem}.{ext}",
        },
        {
            "id": "char_prefix",
            "name": "角色_分级_原名",
            "pattern": "{top_char}_{rating_code}_{orig_stem}.{ext}",
        },
    ],
    "category_rules": [
        {"keyword": "二次元", "code": "2"},
        {"keyword": "三次元", "code": "3"},
        {"keyword": "真人", "code": "3"},
        {"keyword": "MMD", "code": "2M"},
        {"keyword": "AI", "code": "2A"},
    ],
    "source_rules": [
        {"keyword": "pixiv", "code": "Pixiv"},
        {"keyword": "twitter", "code": "Twitter"},
        {"keyword": "fanbox", "code": "FanBox"},
        {"keyword": "jhentai", "code": "JH"},
        {"keyword": "ai", "code": "AI"},
    ],
    "rating_codes": {
        "explicit": "R",
        "questionable": "Q",
        "sensitive": "S",
        "general": "G",
        "unknown": "U",
    },
}


def get_all_settings(db: Session) -> dict[str, Any]:
    merged = dict(DEFAULT_RUNTIME_SETTINGS)
    rows = db.query(AppSetting).all()
    for row in rows:
        try:
            merged[row.key] = json.loads(row.value_json)
        except Exception:
            merged[row.key] = row.value_json
    return merged


def get_setting(db: Session, key: str, default: Any = None) -> Any:
    row = db.get(AppSetting, key)
    if row is not None:
        try:
            return json.loads(row.value_json)
        except Exception:
            return row.value_json
    return DEFAULT_RUNTIME_SETTINGS.get(key, default)


def update_settings(db: Session, values: dict[str, Any]) -> dict[str, Any]:
    for key, val in values.items():
        if key == "cache_dir" and isinstance(val, str) and val.strip():
            Path(val.strip()).mkdir(parents=True, exist_ok=True)
        if key == "models_dir" and isinstance(val, str) and val.strip():
            Path(val.strip()).mkdir(parents=True, exist_ok=True)
        row = db.get(AppSetting, key)
        serialized = json.dumps(val, ensure_ascii=False)
        if row is None:
            db.add(AppSetting(key=key, value_json=serialized))
        else:
            row.value_json = serialized
    db.commit()
    return get_all_settings(db)
