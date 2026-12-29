from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from ..database import SessionLocal
from ..models import ScanRoot
from .media_io import classify_media_type
from .runtime_settings import get_setting
from .scanner import ingest_single_file

logger = logging.getLogger(__name__)


class _DebouncedMediaHandler(FileSystemEventHandler):
    def __init__(self, manager: "FileWatcherManager") -> None:
        self.manager = manager

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self.manager.schedule_path(event.src_path)

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self.manager.schedule_path(event.src_path)

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory and getattr(event, "dest_path", None):
            self.manager.schedule_path(event.dest_path)


class FileWatcherManager:
    """
    File awareness service:
    - Watches ScanRoots with watch_enabled=True via watchdog/inotify.
    - Ignores temp upload files (.part/.tmp/.crdownload).
    - Waits until file size stabilizes (debounce) so mid-transfer SMB/App uploads aren't read half-written.
    - Enqueues newly discovered media at low priority (90 = idle queue) so active batch jobs aren't interrupted.
    """

    def __init__(self) -> None:
        self._observer: Observer | None = None
        self._lock = threading.Lock()
        self._pending: dict[str, tuple[float, int]] = {}  # path -> (last_event_ts, last_size)
        self._stop_event = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._watched_paths: list[str] = []

    def start(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self._stop_event.clear()
        self._worker_thread = threading.Thread(target=self._debounce_loop, daemon=True, name="amt-watcher")
        self._worker_thread.start()
        self.reload_watches()

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            if self._observer is not None:
                try:
                    self._observer.stop()
                    self._observer.join(timeout=3)
                except Exception:
                    pass
                self._observer = None

    def reload_watches(self) -> list[str]:
        with self._lock:
            if self._observer is not None:
                try:
                    self._observer.stop()
                    self._observer.join(timeout=2)
                except Exception:
                    pass
                self._observer = None

            db = SessionLocal()
            try:
                roots = (
                    db.query(ScanRoot)
                    .filter(ScanRoot.included == True, ScanRoot.watch_enabled == True)
                    .all()
                )
                valid_roots = [(r.path, r.scan_subdirs) for r in roots if Path(r.path).is_dir()]
            finally:
                db.close()

            self._watched_paths = []
            if not valid_roots:
                return []

            obs = Observer()
            handler = _DebouncedMediaHandler(self)
            for path_str, recursive in valid_roots:
                try:
                    obs.schedule(handler, path_str, recursive=recursive)
                    self._watched_paths.append(path_str)
                except Exception as exc:
                    logger.warning("Failed to watch %s: %s", path_str, exc)

            if self._watched_paths:
                obs.daemon = True
                obs.start()
                self._observer = obs
                logger.info("Watching %d directory(ies) for new media.", len(self._watched_paths))
            return list(self._watched_paths)

    def schedule_path(self, path_str: str) -> None:
        if classify_media_type(path_str) is None:
            return
        try:
            size = os.path.getsize(path_str)
        except OSError:
            return
        with self._lock:
            self._pending[path_str] = (time.monotonic(), size)

    def _debounce_loop(self) -> None:
        while not self._stop_event.is_set():
            time.sleep(1.0)
            now = time.monotonic()
            ready: list[str] = []

            db = SessionLocal()
            try:
                debounce = float(get_setting(db, "watcher_debounce_seconds", 2.5))
            finally:
                db.close()

            with self._lock:
                for path_str, (last_ts, last_size) in list(self._pending.items()):
                    if now - last_ts < debounce:
                        continue
                    try:
                        cur_size = os.path.getsize(path_str)
                    except OSError:
                        self._pending.pop(path_str, None)
                        continue
                    if cur_size != last_size or cur_size == 0:
                        # Still being written over SMB/App — keep waiting
                        self._pending[path_str] = (now, cur_size)
                    else:
                        ready.append(path_str)
                        self._pending.pop(path_str, None)

            if ready:
                db = SessionLocal()
                try:
                    for path_str in ready:
                        res = ingest_single_file(db, path_str, enqueue_if_untagged=True, priority=90)
                        logger.debug("Watcher ingested %s -> %s", path_str, res.get("status"))
                except Exception as exc:
                    logger.warning("Watcher ingestion error: %s", exc)
                finally:
                    db.close()

    def status(self) -> dict:
        with self._lock:
            return {
                "watched_paths": list(self._watched_paths),
                "pending_debounce": len(self._pending),
            }


watcher_manager = FileWatcherManager()
