from __future__ import annotations

import os
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR.parent / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AnimeMediaTagger"
    host: str = "0.0.0.0"
    port: int = 8788

    # PostgreSQL on TrueNAS Docker; falls back to local SQLite WAL on Windows dev
    database_url: str = f"sqlite:///{(BASE_DIR / 'data' / 'amt.db').as_posix()}"

    # Optional Qdrant URL (e.g., http://qdrant:6333); empty falls back to local NumPy vector store
    qdrant_url: str = ""
    qdrant_collection: str = "anime_media_embeddings"

    # Default directories (cache_dir can be overridden in Web Settings)
    data_dir: str = str(BASE_DIR / "data")
    cache_dir: str = str(BASE_DIR / "data" / "cache")
    models_dir: str = str(BASE_DIR / "data" / "models")
    static_dir: str = str(BASE_DIR / "static")

    # Root paths allowed in folder browser (TrueNAS: /mnt; Windows: auto drives)
    browse_root: str = "/mnt" if os.name != "nt" else ""

    # Inference defaults
    hf_endpoint: str = "https://hf-mirror.com"
    local_cpu_enabled: bool = True
    local_cpu_threads: int = 4
    default_tagger_model: str = "wd-vit-tagger-v3"
    default_embedding_model: str = "builtin-structural-v1"
    default_ai_detector_model: str = "metadata-only"

    # Defaults for GC / Watcher / Thresholds
    orphan_retention_days: int = 30
    watcher_debounce_seconds: float = 2.5
    periodic_scan_minutes: int = 30
    default_tag_threshold: float = 0.35
    default_char_threshold: float = 0.60

    # Admin Auth & Windows Hello (WebAuthn)
    # Set ADMIN_PASSWORD="" in .env to disable authentication completely.
    admin_username: str = "admin"
    admin_password: str = "admin123"
    auth_secret: str = ""
    api_token: str = ""  # Optional static Bearer token for external scripts / Telegram Bot
    session_expire_hours: int = 12  # Cookie has no max_age (clears on browser close) + 12h hard server cap


settings = Settings()

# Ensure essential directories exist on startup
for _p in [settings.data_dir, settings.cache_dir, settings.models_dir]:
    Path(_p).mkdir(parents=True, exist_ok=True)
