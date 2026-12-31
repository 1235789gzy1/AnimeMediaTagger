from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .database import Base, SessionLocal, engine
from .routers import auth, custom_oc, dedup, gallery, infer, models_api, organize, scan, search_image, settings as settings_router, tasks, workers
from .services.inference import seed_builtin_models
from .services.tag_dict import seed_builtin_tag_aliases
from .services.task_manager import task_manager
from .services.watcher import watcher_manager

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    # Idempotent lightweight schema upgrades for existing SQLite / PostgreSQL databases
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    with engine.begin() as conn:
        if "scan_roots" in insp.get_table_names():
            cols = {c["name"] for c in insp.get_columns("scan_roots")}
            if "ocr_enabled" not in cols:
                conn.execute(text("ALTER TABLE scan_roots ADD COLUMN ocr_enabled BOOLEAN DEFAULT FALSE"))
            if "library_type" not in cols:
                conn.execute(text("ALTER TABLE scan_roots ADD COLUMN library_type VARCHAR(16) DEFAULT 'anime'"))
        if "media_contents" in insp.get_table_names():
            cols = {c["name"] for c in insp.get_columns("media_contents")}
            if "ocr_text" not in cols:
                conn.execute(text("ALTER TABLE media_contents ADD COLUMN ocr_text TEXT DEFAULT ''"))

    db = SessionLocal()
    try:
        seed_builtin_tag_aliases(db)
        seed_builtin_models(db)
        # Migrate legacy `meme_dirs` setting entries into isolated ScanRoot(library_type='meme')
        from .models import ScanRoot
        from .services.runtime_settings import get_setting
        from .services.scanner import normalize_path

        legacy_meme_dirs = get_setting(db, "meme_dirs", []) or []
        changed = False
        for raw_p in legacy_meme_dirs:
            if not raw_p or not str(raw_p).strip():
                continue
            np_str = normalize_path(str(raw_p).strip())
            existing = db.query(ScanRoot).filter(ScanRoot.path == np_str).first()
            if existing is None:
                db.add(
                    ScanRoot(
                        path=np_str,
                        label=Path(np_str).name or np_str,
                        library_type="meme",
                        included=True,
                        watch_enabled=True,
                        ocr_enabled=True,
                    )
                )
                changed = True
            elif existing.library_type != "meme":
                existing.library_type = "meme"
                existing.ocr_enabled = True
                changed = True
        if changed:
            db.commit()

        # Auto-mount any connected external drive that matches an already-indexed Volume or ScanRoot
        try:
            from .models import Volume
            from .services.devices import auto_mount_known_volumes
            from .services.scanner import refresh_volume_online_status

            known_paths = {r.path for r in db.query(ScanRoot).all() if r.path}
            known_paths.update({v.mount_point for v in db.query(Volume).all() if v.mount_point})
            auto_mounted = auto_mount_known_volumes(known_paths)
            if auto_mounted:
                logging.getLogger(__name__).info("Auto-mounted known external volumes on startup: %s", auto_mounted)
                refresh_volume_online_status(db)
        except Exception as exc:
            logging.getLogger(__name__).warning("Auto-mount on startup skipped: %s", exc)
    finally:
        db.close()

    watcher_manager.start()
    task_manager.start()
    try:
        yield
    finally:
        task_manager.stop()
        watcher_manager.stop()
        try:
            from .services.devices import unmount_all_external_devices

            unmounted = unmount_all_external_devices()
            if unmounted:
                logging.getLogger(__name__).info("Gracefully unmounted external devices on shutdown: %s", unmounted)
        except Exception as exc:
            logging.getLogger(__name__).warning("Failed to unmount external devices on shutdown: %s", exc)


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(gallery.router)
app.include_router(infer.router)
app.include_router(dedup.router)
app.include_router(organize.router)
app.include_router(search_image.router)
app.include_router(scan.router)
app.include_router(tasks.router)
app.include_router(workers.router)
app.include_router(models_api.router)
app.include_router(custom_oc.router)
app.include_router(settings_router.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "app": settings.app_name}


# Serve compiled Vue 3 SPA if static_dir exists (TrueNAS Docker / single-port production mode)
_static_path = Path(settings.static_dir)
if _static_path.is_dir() and (_static_path / "index.html").is_file():
    if (_static_path / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(_static_path / "assets")), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            return {"detail": "Not Found"}
        candidate = _static_path / full_path
        if candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(_static_path / "index.html"))
