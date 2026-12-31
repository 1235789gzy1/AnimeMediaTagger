from __future__ import annotations

import fnmatch
import logging
import mimetypes
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import SessionLocal
from ..models import FileLocation, MediaContent, ScanRoot, TaskItem, Volume
from .hasher import compute_content_hash, inspect_ai_metadata
from .inference import compute_structural_embedding
from .media_io import classify_media_type, generate_thumbnail_and_probe
from .runtime_settings import get_setting
from .vector_store import vector_store

logger = logging.getLogger(__name__)


class ScanState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.is_scanning = False
        self.library_type: str = "all"
        self.pending_scans: list[dict[str, Any]] = []
        self.scanned_files = 0
        self.total_files = 0
        self.counting_done = False
        self.started_at = 0.0
        self.cache_hits = 0
        self.new_contents = 0
        self.incomplete_files = 0
        self.removed_locations = 0
        self.current_path = ""
        self.last_finished_at: str | None = None

    def enqueue_scan(self, spec: dict[str, Any]) -> tuple[bool, int]:
        """Queue a scan request if another scan is running; deduplicate by (library_type, root_ids)."""
        with self.lock:
            key = (spec.get("library_type") or "all", tuple(spec.get("root_ids") or []))
            for existing in self.pending_scans:
                ek = (existing.get("library_type") or "all", tuple(existing.get("root_ids") or []))
                if ek == key:
                    return False, len(self.pending_scans)
            self.pending_scans.append(spec)
            return True, len(self.pending_scans)

    def pop_next_scan(self) -> dict[str, Any] | None:
        with self.lock:
            if self.pending_scans:
                return self.pending_scans.pop(0)
            return None

    def snapshot(self, scope: str | None = None) -> dict[str, Any]:
        with self.lock:
            req_scope = (scope or "").strip().lower()
            queued_for_scope = sum(
                1 for s in self.pending_scans
                if not req_scope or (s.get("library_type") or "all").lower() == req_scope
            )
            # Privacy isolation: never leak main/NSFW anime file paths or counts to the meme frontend!
            if req_scope in ("anime", "meme") and self.is_scanning and self.library_type not in (req_scope, "all"):
                return {
                    "is_scanning": False,
                    "other_library_scanning": True,
                    "queued_scans": queued_for_scope,
                    "scanned_files": 0,
                    "total_files": 0,
                    "counting_done": False,
                    "progress_pct": 0.0,
                    "speed_fps": 0.0,
                    "eta_sec": None,
                    "cache_hits": 0,
                    "new_contents": 0,
                    "incomplete_files": 0,
                    "removed_locations": 0,
                    "current_path": "",
                    "last_finished_at": self.last_finished_at,
                }

            denom = max(self.total_files, self.scanned_files)
            progress_pct = round(min(100.0, (self.scanned_files / denom) * 100.0), 1) if denom > 0 else 0.0
            elapsed = max(0.001, time.monotonic() - self.started_at) if self.started_at > 0 else 0.0
            speed_fps = round(self.scanned_files / elapsed, 1) if (self.is_scanning and elapsed > 0.2) else 0.0
            eta_sec: int | None = None
            if self.is_scanning and self.counting_done and speed_fps >= 0.5 and denom > self.scanned_files:
                eta_sec = int((denom - self.scanned_files) / speed_fps)
            return {
                "is_scanning": self.is_scanning,
                "other_library_scanning": False,
                "queued_scans": queued_for_scope,
                "library_type": self.library_type,
                "scanned_files": self.scanned_files,
                "total_files": denom,
                "counting_done": self.counting_done,
                "progress_pct": progress_pct,
                "speed_fps": speed_fps,
                "eta_sec": eta_sec,
                "cache_hits": self.cache_hits,
                "new_contents": self.new_contents,
                "incomplete_files": self.incomplete_files,
                "removed_locations": self.removed_locations,
                "current_path": self.current_path,
                "last_finished_at": self.last_finished_at,
            }


scan_state = ScanState()


def normalize_path(p: str | Path) -> str:
    return str(Path(p).resolve())


def _is_under(path_str: str, root_str: str) -> bool:
    p = normalize_path(path_str).lower() if os.name == "nt" else normalize_path(path_str)
    r = normalize_path(root_str).lower() if os.name == "nt" else normalize_path(root_str)
    return p == r or p.startswith(r.rstrip("/\\") + os.sep)


def get_or_create_volume_for_path(db: Session, path_str: str) -> Volume:
    """Resolve mount point / drive letter to a Volume row and mark it online."""
    p = Path(path_str).resolve()
    if os.name == "nt":
        from .devices import get_windows_volume_info

        mount_point = p.drive + "\\" if p.drive else str(p.anchor)
        drive_clean = mount_point.rstrip(":\\")
        raw_label, real_fs, serial = get_windows_volume_info(mount_point)
        vol_uuid = f"win-{serial}" if serial else f"win-{drive_clean.lower()}"
        vol_name = f"{raw_label} ({drive_clean}:)" if raw_label else f"本地磁盘 ({drive_clean}:)"
        fs_type = real_fs or "ntfs"
        removable = False
    else:
        # Walk up to find mount point (e.g., /mnt/pool1 or /mnt/external/usb_ntfs)
        cur = p
        while not os.path.ismount(str(cur)) and cur.parent != cur:
            cur = cur.parent
        mount_point = str(cur)
        vol_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"mount:{mount_point}"))
        vol_name = cur.name or "root"
        fs_type = "zfs/linux"
        removable = mount_point.startswith("/mnt/external") or mount_point.startswith("/media")

    vol = db.query(Volume).filter(Volume.mount_point == mount_point).first()
    now = datetime.now(timezone.utc)
    if vol is None:
        vol = Volume(
            name=vol_name,
            uuid=vol_uuid,
            mount_point=mount_point,
            fs_type=fs_type,
            is_removable=removable,
            is_online=True,
            last_seen_at=now,
        )
        db.add(vol)
        db.flush()
    else:
        vol.is_online = True
        vol.last_seen_at = now
    return vol


def refresh_volume_online_status(db: Session) -> dict[str, int]:
    """Check all registered volumes; mark unmounted external drives as offline WITHOUT deleting their records."""
    vols = db.query(Volume).all()
    online_cnt = 0
    offline_cnt = 0
    for v in vols:
        mp = Path(v.mount_point)
        exists = mp.exists() and (os.name == "nt" or os.path.ismount(str(mp)) or any(mp.iterdir()) if mp.exists() else False)
        v.is_online = bool(exists)
        if v.is_online:
            v.last_seen_at = datetime.now(timezone.utc)
            online_cnt += 1
        else:
            offline_cnt += 1
    db.commit()
    return {"online": online_cnt, "offline": offline_cnt}


def _matches_ignore(filename: str, rel_path: str, patterns_raw: str) -> bool:
    if not patterns_raw:
        return False
    pats = [x.strip() for x in patterns_raw.replace(",", "\n").splitlines() if x.strip()]
    for pat in pats:
        if fnmatch.fnmatch(filename, pat) or fnmatch.fnmatch(rel_path, pat):
            return True
    return False


def _mark_orphaned_if_unreferenced(db: Session, content_hash: str) -> None:
    """Only mark MediaContent as orphaned when ZERO FileLocations (online OR offline!) reference it."""
    cnt = (
        db.query(func.count(FileLocation.id))
        .filter(FileLocation.content_hash == content_hash, FileLocation.is_deleted == False)
        .scalar()
        or 0
    )
    mc = db.get(MediaContent, content_hash)
    if mc is not None:
        if cnt == 0 and mc.orphaned_at is None:
            mc.orphaned_at = datetime.now(timezone.utc)
        elif cnt > 0 and mc.orphaned_at is not None:
            mc.orphaned_at = None


def ingest_single_file(
    db: Session,
    file_path: str | Path,
    volume: Volume | None = None,
    enqueue_if_untagged: bool = True,
    priority: int = 50,
) -> dict[str, Any]:
    """
    Core content-addressed ingestion pipeline for a single file:
    1. Quick mtime+size shortcut if already indexed and unchanged.
    2. Compute fast BLAKE3 content hash.
    3. If MediaContent already exists (even if moved from NTFS or renamed/overwritten with identical bytes):
       -> ZERO AI compute! Instantly reuse tags, vectors, thumbnails & clear orphaned_at.
    4. If new content: validate completeness (tolerates half-uploaded videos), inspect AI metadata,
       generate WebP thumbnail, compute fast built-in structural embedding, and enqueue tagging task.
    """
    p = Path(file_path).resolve()
    if not p.is_file():
        return {"status": "missing"}

    media_type = classify_media_type(p)
    if not media_type:
        return {"status": "ignored"}

    try:
        st = p.stat()
    except OSError:
        return {"status": "error"}

    if st.st_size == 0:
        return {"status": "empty"}

    path_str = str(p)
    existing_loc = db.query(FileLocation).filter(FileLocation.file_path == path_str).first()
    if (
        existing_loc is not None
        and not existing_loc.is_deleted
        and existing_loc.file_size == st.st_size
        and abs(existing_loc.mtime - st.st_mtime) < 0.01
    ):
        existing_loc.last_verified_at = datetime.now(timezone.utc)
        mc = db.get(MediaContent, existing_loc.content_hash)
        if mc and mc.status != "incomplete":
            return {"status": "unchanged", "content_hash": existing_loc.content_hash, "cache_hit": True}

    # Compute fast BLAKE3 content hash
    try:
        content_hash = compute_content_hash(p)
    except OSError as exc:
        return {"status": "error", "error": str(exc)}

    if volume is None:
        volume = get_or_create_volume_for_path(db, path_str)

    old_hash = existing_loc.content_hash if existing_loc is not None else None
    mc = db.get(MediaContent, content_hash)
    cache_hit = mc is not None and mc.status in ("done", "pending", "processing")

    cache_dir = get_setting(db, "cache_dir")
    infer_device = str(get_setting(db, "local_infer_device", "auto") or "auto")
    cpu_threads = int(get_setting(db, "local_cpu_threads", 4) or 4)

    if mc is None:
        probe = generate_thumbnail_and_probe(
            p, content_hash, media_type, cache_dir, infer_device=infer_device, cpu_threads=cpu_threads
        )
        ai_source, ai_score, ai_summary = inspect_ai_metadata(p)
        mime = mimetypes.guess_type(path_str)[0] or "application/octet-stream"

        if not probe.get("ok"):
            # Damaged or half-uploaded file: record as incomplete without crashing or wasting AI compute
            mc = MediaContent(
                content_hash=content_hash,
                media_type=media_type,
                mime_type=mime,
                file_size=st.st_size,
                status="incomplete",
                error_message=probe.get("error", "incomplete media"),
                ai_source=ai_source,
                ai_score=ai_score,
                ai_metadata_summary=ai_summary,
            )
            db.add(mc)
            db.flush()
        else:
            mc = MediaContent(
                content_hash=content_hash,
                media_type=probe.get("media_type", media_type),
                mime_type=mime,
                file_size=st.st_size,
                width=int(probe.get("width", 0)),
                height=int(probe.get("height", 0)),
                duration_sec=float(probe.get("duration_sec", 0.0)),
                frame_count=int(probe.get("frame_count", 1)),
                thumb_path=probe.get("thumb_rel_path"),
                phash=probe.get("phash"),
                ai_source=ai_source,
                ai_score=ai_score,
                ai_metadata_summary=ai_summary,
                status="pending",
            )
            db.add(mc)
            db.flush()

            # Compute immediate lightweight structural embedding from generated WebP thumb so dedup/search works instantly!
            try:
                from PIL import Image

                thumb_abs = Path(cache_dir) / str(mc.thumb_path)
                if thumb_abs.exists():
                    with Image.open(thumb_abs) as tim:
                        vec = compute_structural_embedding(tim)
                        vector_store.upsert(db, content_hash, vec, "builtin-structural-v2")
            except Exception as exc:
                logger.debug("Initial structural embedding skipped for %s: %s", content_hash, exc)
    else:
        # Cache hit! Revive if it was in 30-day orphan grace window
        if mc.orphaned_at is not None:
            mc.orphaned_at = None
        # Ensure thumbnail exists if user changed cache_dir
        if mc.thumb_path and not (Path(cache_dir) / mc.thumb_path).exists() and mc.status != "incomplete":
            probe = generate_thumbnail_and_probe(
                p, content_hash, mc.media_type, cache_dir, infer_device=infer_device, cpu_threads=cpu_threads
            )
            if probe.get("ok"):
                mc.thumb_path = probe.get("thumb_rel_path")

    # Upsert FileLocation
    now = datetime.now(timezone.utc)
    if existing_loc is None:
        loc = FileLocation(
            content_hash=content_hash,
            volume_id=volume.id,
            file_path=path_str,
            dir_path=str(p.parent),
            filename=p.name,
            ext=p.suffix.lower().lstrip("."),
            file_size=st.st_size,
            mtime=st.st_mtime,
            ctime=st.st_ctime,
            is_deleted=False,
            last_verified_at=now,
        )
        db.add(loc)
    else:
        existing_loc.content_hash = content_hash
        existing_loc.volume_id = volume.id
        existing_loc.dir_path = str(p.parent)
        existing_loc.filename = p.name
        existing_loc.ext = p.suffix.lower().lstrip(".")
        existing_loc.file_size = st.st_size
        existing_loc.mtime = st.st_mtime
        existing_loc.ctime = st.st_ctime
        existing_loc.is_deleted = False
        existing_loc.last_verified_at = now

    db.flush()

    # If file at this path was overwritten (e.g. half-uploaded video replaced by complete video), check old hash
    if old_hash and old_hash != content_hash:
        _mark_orphaned_if_unreferenced(db, old_hash)

    # Enqueue AI tagging ONLY if content is not already tagged and not incomplete
    enqueued = False
    if enqueue_if_untagged and mc.status == "pending":
        already_q = (
            db.query(TaskItem)
            .filter(TaskItem.content_hash == content_hash, TaskItem.status.in_(["queued", "leased"]))
            .first()
        )
        if already_q is None:
            db.add(
                TaskItem(
                    content_hash=content_hash,
                    task_type="full_infer",
                    priority=priority,
                    status="queued",
                )
            )
            enqueued = True

    db.commit()
    return {
        "status": "incomplete" if mc.status == "incomplete" else "indexed",
        "content_hash": content_hash,
        "cache_hit": cache_hit,
        "enqueued": enqueued,
    }


def run_scan_roots(
    root_ids: list[int] | None = None,
    enqueue_untagged: bool = True,
    priority: int = 50,
    library_type: str | None = None,
) -> dict[str, Any]:
    with scan_state.lock:
        if scan_state.is_scanning:
            return {"ok": False, "message": "已有扫描任务正在运行中"}
        scan_state.is_scanning = True
        scan_state.library_type = (library_type or "all").strip().lower() or "all"
        scan_state.scanned_files = 0
        scan_state.total_files = 0
        scan_state.counting_done = False
        scan_state.started_at = time.monotonic()
        scan_state.cache_hits = 0
        scan_state.new_contents = 0
        scan_state.incomplete_files = 0
        scan_state.removed_locations = 0
        scan_state.current_path = ""

    count_stop = threading.Event()
    db = SessionLocal()
    try:
        refresh_volume_online_status(db)
        all_roots = db.query(ScanRoot).all()
        excluded_paths = [normalize_path(r.path) for r in all_roots if not r.included]
        included_roots = [
            r
            for r in all_roots
            if r.included
            and (root_ids is None or r.id in root_ids)
            and (not library_type or library_type == "all" or (r.library_type or "anime") == library_type)
        ]

        # Lightweight background pre-counter (pure os.scandir d_type + ext check, ZERO stat/DB/disk read!)
        count_specs = [(normalize_path(r.path), bool(r.scan_subdirs), r.ignore_patterns or "") for r in included_roots if Path(r.path).exists()]

        def _bg_count_total() -> None:
            total_acc = 0
            pending_flush = 0
            for nr, subdirs_ok, ign_pat in count_specs:
                if count_stop.is_set():
                    return
                stack = [nr]
                while stack and not count_stop.is_set():
                    cur = stack.pop()
                    try:
                        with os.scandir(cur) as it:
                            for ent in it:
                                nm = ent.name
                                if nm.startswith("."):
                                    continue
                                try:
                                    is_d = ent.is_dir(follow_symlinks=False)
                                except OSError:
                                    continue
                                if is_d:
                                    if not subdirs_ok:
                                        continue
                                    if nm in ("$RECYCLE.BIN", "System Volume Information", "@eaDir", "#recycle"):
                                        continue
                                    sn = normalize_path(ent.path)
                                    if any(_is_under(sn, ex) for ex in excluded_paths):
                                        continue
                                    stack.append(sn)
                                    continue
                                if classify_media_type(nm) is None:
                                    continue
                                if ign_pat:
                                    rel = os.path.relpath(ent.path, nr)
                                    if _matches_ignore(nm, rel, ign_pat):
                                        continue
                                total_acc += 1
                                pending_flush += 1
                                if pending_flush >= 500:
                                    with scan_state.lock:
                                        scan_state.total_files = total_acc
                                    pending_flush = 0
                    except OSError:
                        continue
            with scan_state.lock:
                scan_state.total_files = total_acc
                scan_state.counting_done = True

        threading.Thread(target=_bg_count_total, daemon=True, name="amt-scan-counter").start()

        for root in included_roots:
            root_path = Path(root.path)
            if not root_path.exists():
                logger.info("Scan root offline/missing (skipping cleanly): %s", root.path)
                continue

            vol = get_or_create_volume_for_path(db, str(root_path))
            root.volume_id = vol.id
            db.commit()

            seen_paths: set[str] = set()
            norm_root = normalize_path(root_path)

            # Fast-path optimization: preload ALL known files on this volume in ONE SQL JOIN!
            # Avoids 2 SQL queries + Path.resolve() + dirty ORM UPDATE per unchanged file (20x~50x faster on HDD/NTFS!).
            known_map: dict[str, tuple[int, float, str, str]] = {}
            for fp, fsize, fmtime, chash, mstatus in (
                db.query(
                    FileLocation.file_path,
                    FileLocation.file_size,
                    FileLocation.mtime,
                    FileLocation.content_hash,
                    MediaContent.status,
                )
                .join(MediaContent, MediaContent.content_hash == FileLocation.content_hash)
                .filter(FileLocation.volume_id == vol.id, FileLocation.is_deleted == False)
                .all()
            ):
                known_map[normalize_path(fp)] = (int(fsize or 0), float(fmtime or 0.0), chash, mstatus)

            # Iterative os.scandir() traversal (reuses kernel d_type, avoids Path.resolve() & double stat() on FUSE/NTFS)
            dir_stack: list[str] = [norm_root]
            skip_batch_cnt = 0
            while dir_stack:
                cur_dir = dir_stack.pop()
                try:
                    with os.scandir(cur_dir) as it:
                        subdirs: list[str] = []
                        for entry in it:
                            name = entry.name
                            if name.startswith("."):
                                continue
                            try:
                                is_dir = entry.is_dir(follow_symlinks=False)
                            except OSError:
                                continue
                            if is_dir:
                                if not root.scan_subdirs:
                                    continue
                                if name in ("$RECYCLE.BIN", "System Volume Information", "@eaDir", "#recycle"):
                                    continue
                                sub_norm = normalize_path(entry.path)
                                if any(_is_under(sub_norm, ex) for ex in excluded_paths):
                                    continue
                                subdirs.append(sub_norm)
                                continue

                            if classify_media_type(name) is None:
                                continue

                            full_path = entry.path
                            norm_fp = normalize_path(full_path)
                            if root.ignore_patterns:
                                rel = os.path.relpath(norm_fp, norm_root)
                                if _matches_ignore(name, rel, root.ignore_patterns):
                                    continue

                            seen_paths.add(norm_fp)

                            # O(1) memory shortcut for unchanged files: ZERO DB queries, ZERO disk read, ZERO hash!
                            known = known_map.get(norm_fp)
                            if known is not None:
                                try:
                                    st = entry.stat(follow_symlinks=False)
                                except OSError:
                                    continue
                                k_size, k_mtime, _k_hash, k_status = known
                                if (
                                    k_status != "incomplete"
                                    and k_size == st.st_size
                                    and abs(k_mtime - st.st_mtime) < 1.5
                                ):
                                    skip_batch_cnt += 1
                                    if skip_batch_cnt >= 64:
                                        with scan_state.lock:
                                            scan_state.scanned_files += skip_batch_cnt
                                            scan_state.cache_hits += skip_batch_cnt
                                            scan_state.current_path = full_path
                                        skip_batch_cnt = 0
                                    continue

                            # Flush any accumulated fast-skip counters before processing a new/changed file
                            if skip_batch_cnt > 0:
                                with scan_state.lock:
                                    scan_state.scanned_files += skip_batch_cnt
                                    scan_state.cache_hits += skip_batch_cnt
                                skip_batch_cnt = 0

                            with scan_state.lock:
                                scan_state.current_path = full_path

                            res = ingest_single_file(
                                db,
                                full_path,
                                volume=vol,
                                enqueue_if_untagged=enqueue_untagged,
                                priority=priority,
                            )
                            with scan_state.lock:
                                scan_state.scanned_files += 1
                                if res.get("cache_hit"):
                                    scan_state.cache_hits += 1
                                elif res.get("status") == "incomplete":
                                    scan_state.incomplete_files += 1
                                elif res.get("status") == "indexed":
                                    scan_state.new_contents += 1

                        if subdirs:
                            subdirs.sort(reverse=True)
                            dir_stack.extend(subdirs)
                except OSError as exc:
                    logger.debug("scandir skipped %s: %s", cur_dir, exc)
                    continue

            if skip_batch_cnt > 0:
                with scan_state.lock:
                    scan_state.scanned_files += skip_batch_cnt
                    scan_state.cache_hits += skip_batch_cnt
                skip_batch_cnt = 0

            # Reconcile deleted files on THIS ONLINE root only (never touch offline volumes!)
            existing_locs = (
                db.query(FileLocation)
                .filter(FileLocation.volume_id == vol.id, FileLocation.is_deleted == False)
                .all()
            )
            for loc in existing_locs:
                if not _is_under(loc.file_path, norm_root):
                    continue
                if any(_is_under(loc.file_path, ex) for ex in excluded_paths):
                    continue
                if not root.scan_subdirs and normalize_path(loc.dir_path) != norm_root:
                    continue
                if normalize_path(loc.file_path) not in seen_paths and not Path(loc.file_path).exists():
                    old_h = loc.content_hash
                    db.delete(loc)
                    db.flush()
                    _mark_orphaned_if_unreferenced(db, old_h)
                    with scan_state.lock:
                        scan_state.removed_locations += 1
            db.commit()

    finally:
        count_stop.set()
        db.close()
        with scan_state.lock:
            scan_state.is_scanning = False
            scan_state.current_path = ""
            scan_state.last_finished_at = datetime.now(timezone.utc).isoformat()

        # Automatically start next queued scan (e.g. meme scan queued while anime scan was running)
        next_spec = scan_state.pop_next_scan()
        if next_spec is not None:
            threading.Thread(
                target=run_scan_roots,
                kwargs=next_spec,
                daemon=True,
                name="amt-scan-queued",
            ).start()

    return {"ok": True, "summary": scan_state.snapshot()}


def prune_untracked_locations(db: Session, target_prefix: str | None = None) -> int:
    """
    Remove FileLocation rows that are no longer covered by any active included ScanRoot
    (or that fall inside an explicitly excluded ScanRoot), cancel their pending inference tasks,
    and immediately mark their unreferenced MediaContent rows as orphaned so GC can reclaim them.
    """
    all_roots = db.query(ScanRoot).all()
    active_roots = [normalize_path(r.path).rstrip("/") for r in all_roots if r.included]
    excluded_roots = [normalize_path(r.path).rstrip("/") for r in all_roots if not r.included]

    def _is_covered(file_path: str) -> bool:
        fp = normalize_path(file_path)
        for ex in excluded_roots:
            if fp == ex or fp.startswith(ex + "/"):
                return False
        for rp in active_roots:
            if fp == rp or fp.startswith(rp + "/"):
                return True
        return False

    q = db.query(FileLocation).filter(FileLocation.is_deleted == False)
    if target_prefix:
        norm_prefix = normalize_path(target_prefix).rstrip("/")
        candidates = [
            loc
            for loc in q.all()
            if normalize_path(loc.file_path) == norm_prefix
            or normalize_path(loc.file_path).startswith(norm_prefix + "/")
        ]
    else:
        candidates = q.all()

    affected_hashes: set[str] = set()
    removed = 0
    for loc in candidates:
        if not _is_covered(loc.file_path):
            affected_hashes.add(loc.content_hash)
            db.delete(loc)
            removed += 1

    if removed > 0:
        db.flush()
        _mark_orphaned_if_unreferenced(db, affected_hashes)
        # Cancel pending inference tasks for newly-orphaned contents so Worker stops tagging them immediately
        orphaned_hashes = [
            h
            for (h,) in db.query(MediaContent.content_hash)
            .filter(MediaContent.content_hash.in_(list(affected_hashes)), MediaContent.orphaned_at.is_not(None))
            .all()
        ]
        if orphaned_hashes:
            for i in range(0, len(orphaned_hashes), 500):
                chunk = orphaned_hashes[i : i + 500]
                db.query(TaskItem).filter(
                    TaskItem.content_hash.in_(chunk),
                    TaskItem.status.in_(["queued", "leased"]),
                ).delete(synchronize_session=False)
        db.commit()
    return removed


def run_orphan_gc(db: Session, force_all: bool = False) -> dict[str, Any]:
    """
    Purge MediaContent items whose reference count across ALL volumes (online + offline) is 0
    and whose orphaned_at exceeds orphan_retention_days (default 30 days).
    Offline removable drives' records are NEVER orphaned because their FileLocations stay intact.
    """
    if force_all:
        prune_untracked_locations(db)

    retention_days = int(get_setting(db, "orphan_retention_days", 30))
    if retention_days < 0 and not force_all:
        return {"purged": 0, "message": "自动清理已禁用"}

    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    q = db.query(MediaContent).filter(MediaContent.orphaned_at.is_not(None))
    if not force_all:
        q = q.filter(MediaContent.orphaned_at <= cutoff)

    candidates = q.all()
    cache_dir = Path(get_setting(db, "cache_dir"))
    purged_hashes: list[str] = []

    for mc in candidates:
        # Double-check zero active references across ALL volumes (online + offline)
        ref_cnt = (
            db.query(func.count(FileLocation.id))
            .filter(FileLocation.content_hash == mc.content_hash, FileLocation.is_deleted == False)
            .scalar()
            or 0
        )
        if ref_cnt > 0:
            mc.orphaned_at = None
            continue

        # Delete thumbnail file
        if mc.thumb_path:
            tp = cache_dir / mc.thumb_path
            try:
                if tp.exists():
                    tp.unlink()
            except OSError:
                pass

        purged_hashes.append(mc.content_hash)
        db.delete(mc)

    db.commit()
    if purged_hashes:
        vector_store.delete(purged_hashes)

    return {"purged": len(purged_hashes), "retention_days": retention_days}
