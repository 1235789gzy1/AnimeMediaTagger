from __future__ import annotations

import io
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageFilter, ImageOps
from sqlalchemy import and_, exists, not_
from sqlalchemy.orm import Session

from ..models import FileLocation, MediaContent, MediaTag, ScanRoot, Volume
from ..schemas import DedupQueryRequest, SelectionAssistantRequest
from .scanner import normalize_path
from .tag_dict import resolve_query_token_to_en_tags


def get_protected_roots(db: Session) -> list[str]:
    rows = db.query(ScanRoot).filter(ScanRoot.is_protected == True).all()
    return [normalize_path(r.path) for r in rows]


def get_meme_root_prefixes(db: Session) -> list[str]:
    """Return normalized paths of all included meme library ScanRoots."""
    rows = (
        db.query(ScanRoot)
        .filter(ScanRoot.included == True, ScanRoot.library_type == "meme")
        .all()
    )
    return [normalize_path(r.path) for r in rows]


def is_path_protected(file_path: str, protected_roots: list[str]) -> bool:
    fp = normalize_path(file_path).lower() if os.name == "nt" else normalize_path(file_path)
    for r in protected_roots:
        rp = r.lower() if os.name == "nt" else r
        if fp == rp or fp.startswith(rp.rstrip("/\\") + os.sep):
            return True
    return False


def path_matches_scope(file_path: str, scope: str, meme_prefixes: list[str]) -> bool:
    """
    Strictly isolate anime library vs meme library:
    - scope == 'all': everything
    - scope == 'meme': ONLY files inside configured meme roots (empty if none configured!)
    - scope == 'anime': everything EXCEPT files inside configured meme roots
    """
    sc = (scope or "anime").strip().lower()
    if sc == "all":
        return True
    in_meme = bool(meme_prefixes) and is_path_protected(file_path, meme_prefixes)
    if sc == "meme":
        return in_meme
    return not in_meme


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def find_duplicate_groups(db: Session, req: DedupQueryRequest) -> list[dict[str, Any]]:
    """
    Find duplicate & visually similar groups across online volumes:
    - mode='exact': identical BLAKE3 content_hash across multiple FileLocations.
    - mode='variant': high visual similarity (default >= 0.94) for diffs, watermarks, resizes.
    - mode='lineart': medium-high structural similarity (default >= 0.84) for lineart <-> sketch <-> finished.
    - mode='custom': user-supplied min_similarity threshold.
    """
    excluded_dedup = [
        normalize_path(r.path)
        for r in db.query(ScanRoot).filter(ScanRoot.participate_dedup == False).all()
    ]

    q = (
        db.query(FileLocation, MediaContent, Volume)
        .join(MediaContent, FileLocation.content_hash == MediaContent.content_hash)
        .join(Volume, FileLocation.volume_id == Volume.id)
        .filter(
            FileLocation.is_deleted == False,
            Volume.is_online == True,
            MediaContent.status != "incomplete",
        )
    )
    if req.dir_prefix:
        norm_pref = normalize_path(req.dir_prefix.strip())
        q = q.filter(FileLocation.dir_path.ilike(f"{norm_pref}%"))
    if req.ratings:
        q = q.filter(MediaContent.rating.in_(req.ratings))
    if not req.include_ai:
        q = q.filter(MediaContent.ai_score < req.max_ai_score)
    elif req.max_ai_score < 1.0:
        q = q.filter(MediaContent.ai_score <= req.max_ai_score)

    for raw_t in req.include_tags:
        tok = raw_t.strip()
        if not tok:
            continue
        expanded = resolve_query_token_to_en_tags(db, tok)
        if expanded:
            q = q.filter(
                exists().where(
                    and_(
                        MediaTag.content_hash == MediaContent.content_hash,
                        MediaTag.tag_name.in_(expanded),
                        MediaTag.source_type != "manual_remove",
                    )
                )
            )

    for raw_t in req.exclude_tags:
        tok = raw_t.strip()
        if not tok:
            continue
        expanded = resolve_query_token_to_en_tags(db, tok)
        if expanded:
            q = q.filter(
                not_(
                    exists().where(
                        and_(
                            MediaTag.content_hash == MediaContent.content_hash,
                            MediaTag.tag_name.in_(expanded),
                            MediaTag.source_type != "manual_remove",
                        )
                    )
                )
            )

    rows = q.all()
    meme_prefixes = get_meme_root_prefixes(db)
    scope = (getattr(req, "scope", "anime") or "anime").strip().lower()
    if scope != "all":
        rows = [r for r in rows if path_matches_scope(r[0].file_path, scope, meme_prefixes)]

    all_excluded_dirs = list(excluded_dedup)
    for ex_d in req.exclude_dirs:
        if ex_d and ex_d.strip():
            all_excluded_dirs.append(normalize_path(ex_d.strip()))
    if all_excluded_dirs:
        rows = [r for r in rows if not is_path_protected(r[0].file_path, all_excluded_dirs)]

    if not rows:
        return []

    protected_roots = get_protected_roots(db)

    def _serialize_item(loc: FileLocation, mc: MediaContent, vol: Volume, sim: float | None = None) -> dict[str, Any]:
        return {
            "location_id": loc.id,
            "content_hash": mc.content_hash,
            "file_path": loc.file_path,
            "dir_path": loc.dir_path,
            "filename": loc.filename,
            "ext": loc.ext,
            "file_size": loc.file_size,
            "width": mc.width,
            "height": mc.height,
            "media_type": mc.media_type,
            "duration_sec": mc.duration_sec,
            "rating": mc.rating,
            "nsfw_score": mc.nsfw_score,
            "ai_source": mc.ai_source,
            "ai_score": mc.ai_score,
            "status": mc.status,
            "volume_name": vol.name,
            "volume_online": vol.is_online,
            "is_protected": is_path_protected(loc.file_path, protected_roots),
            "mtime": loc.mtime,
            "ctime": loc.ctime,
            "thumb_url": f"/api/gallery/thumb/{mc.content_hash}",
            "raw_url": f"/api/gallery/raw/{loc.id}",
            "similarity": sim,
        }

    # Mode 1: Exact hash duplicates
    if req.mode == "exact":
        by_hash: dict[str, list[tuple[FileLocation, MediaContent, Volume]]] = defaultdict(list)
        for item in rows:
            by_hash[item[1].content_hash].append(item)
        groups = []
        gid = 1
        for h, members in by_hash.items():
            if len(members) < 2:
                continue
            if req.ignore_same_folder and len({m[0].dir_path for m in members}) < 2:
                continue
            groups.append(
                {
                    "group_id": gid,
                    "match_type": "exact",
                    "avg_similarity": 1.0,
                    "items": [_serialize_item(loc, mc, vol, 1.0) for loc, mc, vol in members],
                }
            )
            gid += 1
            if len(groups) >= req.max_groups:
                break
        return groups

    # Mode 2: Visual / Variant / Lineart similarity clustering with anti-chaining bounded clustering!
    threshold = req.min_similarity
    if req.mode == "variant":
        threshold = max(threshold, 0.88)
    elif req.mode == "lineart":
        threshold = min(threshold, 0.72)

    # Group by unique content_hash first, keep rows that have embeddings of the dominant dimension
    hash_to_rows: dict[str, list[tuple[FileLocation, MediaContent, Volume]]] = defaultdict(list)
    dim_counts: dict[int, int] = defaultdict(int)
    for loc, mc, vol in rows:
        hash_to_rows[mc.content_hash].append((loc, mc, vol))
        if mc.embedding_blob and mc.embedding_dim > 0:
            dim_counts[mc.embedding_dim] += 1

    if not dim_counts:
        req_exact = req.model_copy(update={"mode": "exact"})
        return find_duplicate_groups(db, req_exact)

    # Prefer v2 (368-D) or DINOv2 if present over legacy non-centered v1 (304-D)
    dominant_dim = max(dim_counts.items(), key=lambda kv: (kv[0] != 304, kv[1]))[0]
    unique_hashes: list[str] = []
    vecs: list[np.ndarray] = []
    aspect_ratios: list[float] = []
    for h, rlist in hash_to_rows.items():
        mc = rlist[0][1]
        if mc.embedding_blob and mc.embedding_dim == dominant_dim:
            unique_hashes.append(h)
            vecs.append(np.frombuffer(mc.embedding_blob, dtype=np.float32))
            ar = (mc.width / mc.height) if (mc.width > 0 and mc.height > 0) else 1.0
            aspect_ratios.append(ar)

    n = len(unique_hashes)
    # Build high-similarity edges WITH aspect-ratio guard (prevents landscape vs portrait false merges!)
    # and anchor-verified bounded clustering (eliminates Union-Find 800-image snowball chaining!)
    edges: list[tuple[float, int, int]] = []
    if n >= 2:
        mat = np.vstack(vecs).astype(np.float32)
        ar_arr = np.asarray(aspect_ratios, dtype=np.float32)
        chunk = 1024
        for start in range(0, n, chunk):
            end = min(n, start + chunk)
            sims = mat[start:end] @ mat.T
            for i_local in range(end - start):
                i_global = start + i_local
                row_sim = sims[i_local]
                cand_js = np.where(row_sim[i_global + 1 :] >= threshold)[0] + (i_global + 1)
                ar_i = ar_arr[i_global]
                for j in cand_js.tolist():
                    ar_j = ar_arr[j]
                    # Reject wildly mismatched aspect ratios (e.g. 16:9 vs 2:3)
                    ratio = max(ar_i / max(ar_j, 1e-4), ar_j / max(ar_i, 1e-4))
                    if ratio > 1.38:
                        continue
                    edges.append((float(row_sim[j]), i_global, j))

    # Greedy anchor-verified clustering (highest similarity pairs first — zero snowball chaining!)
    edges.sort(key=lambda e: e[0], reverse=True)
    assigned: dict[int, int] = {}  # node_idx -> cluster_id
    clusters: dict[int, list[int]] = {}  # cluster_id -> [anchor_idx, ...]
    cluster_sims: dict[int, dict[int, float]] = {}  # cluster_id -> {node_idx: sim_to_anchor}
    next_cid = 0
    max_cluster_unique = 40

    if n >= 2 and edges:
        for sc, i, j in edges:
            ci = assigned.get(i)
            cj = assigned.get(j)
            if ci is None and cj is None:
                cid = next_cid
                next_cid += 1
                assigned[i] = cid
                assigned[j] = cid
                clusters[cid] = [i, j]
                cluster_sims[cid] = {i: sc, j: sc}
            elif ci is not None and cj is None:
                if len(clusters[ci]) < max_cluster_unique:
                    anchor = clusters[ci][0]
                    sim_to_anchor = float(mat[j] @ mat[anchor])
                    if sim_to_anchor >= threshold - 0.02:
                        assigned[j] = ci
                        clusters[ci].append(j)
                        cluster_sims[ci][j] = sim_to_anchor
            elif cj is not None and ci is None:
                if len(clusters[cj]) < max_cluster_unique:
                    anchor = clusters[cj][0]
                    sim_to_anchor = float(mat[i] @ mat[anchor])
                    if sim_to_anchor >= threshold - 0.02:
                        assigned[i] = cj
                        clusters[cj].append(i)
                        cluster_sims[cj][i] = sim_to_anchor

    # Also include exact-hash duplicate groups (single unique hash with >=2 FileLocations)
    for idx, h in enumerate(unique_hashes):
        if idx not in assigned and len(hash_to_rows[h]) >= 2:
            cid = next_cid
            next_cid += 1
            clusters[cid] = [idx]
            cluster_sims[cid] = {idx: 1.0}

    groups: list[dict[str, Any]] = []
    gid = 1
    for cid, idxs in clusters.items():
        cluster_rows: list[tuple[FileLocation, MediaContent, Volume, float]] = []
        for idx in idxs:
            h = unique_hashes[idx]
            sim_val = round(float(cluster_sims[cid].get(idx, 1.0)), 4)
            for loc, mc, vol in hash_to_rows[h]:
                cluster_rows.append((loc, mc, vol, sim_val))

        if len(cluster_rows) < 2:
            continue
        if req.ignore_same_folder and len({c[0].dir_path for c in cluster_rows}) < 2:
            continue

        avg_sim = round(sum(c[3] for c in cluster_rows) / len(cluster_rows), 4)
        cluster_rows.sort(key=lambda c: (c[1].width * c[1].height, c[0].file_size), reverse=True)
        groups.append(
            {
                "group_id": gid,
                "match_type": "exact" if len(idxs) == 1 else req.mode,
                "avg_similarity": avg_sim,
                "items": [_serialize_item(loc, mc, vol, sim) for loc, mc, vol, sim in cluster_rows],
            }
        )
        gid += 1
        if len(groups) >= req.max_groups:
            break

    groups.sort(key=lambda g: g["avg_similarity"], reverse=True)
    for i, g in enumerate(groups, start=1):
        g["group_id"] = i
    return groups


def run_selection_assistant(db: Session, req: SelectionAssistantRequest) -> dict[str, Any]:
    """
    Duplicate Cleaner Pro 5 style Selection Assistant:
    - by_group: keep 1 best item per group based on ordered preference rules, mark the rest.
    - by_text: mark/unmark matching filename, dir_path, or AI tag (supports regex).
    - by_dir: mark duplicates outside a master folder (protect master) or inside a temp folder.
    Respects protected scan roots (never auto-marks protected files).
    """
    all_ids = [lid for g in req.groups for lid in g]
    if not all_ids:
        return {"marked_ids": list(req.existing_marked)}

    rows = (
        db.query(FileLocation, MediaContent)
        .join(MediaContent, FileLocation.content_hash == MediaContent.content_hash)
        .filter(FileLocation.id.in_(all_ids))
        .all()
    )
    loc_map: dict[int, tuple[FileLocation, MediaContent]] = {loc.id: (loc, mc) for loc, mc in rows}
    protected_roots = get_protected_roots(db)

    marked: set[int] = set(req.existing_marked) if req.keep_existing else set()

    def _can_mark(lid: int) -> bool:
        pair = loc_map.get(lid)
        if not pair:
            return False
        return not is_path_protected(pair[0].file_path, protected_roots)

    if req.action == "by_group":
        active_rules = [r for r in req.rules if r.enabled]
        for group in req.groups:
            valid = [lid for lid in group if lid in loc_map]
            if len(valid) < 2:
                continue

            # Score each item: higher score = MORE preferred to be MARKED for deletion
            def _mark_priority(lid: int) -> tuple:
                loc, mc = loc_map[lid]
                pixels = mc.width * mc.height
                keys: list[Any] = []
                # Protected items should NEVER be marked if avoidable
                keys.append(0 if is_path_protected(loc.file_path, protected_roots) else 1)
                for r in active_rules:
                    if r.rule == "smallest_resolution":
                        keys.append(-pixels)
                    elif r.rule == "largest_resolution":
                        keys.append(pixels)
                    elif r.rule == "earliest_mtime":
                        keys.append(-loc.mtime)
                    elif r.rule == "latest_mtime":
                        keys.append(loc.mtime)
                    elif r.rule == "smallest_size":
                        keys.append(-loc.file_size)
                    elif r.rule == "largest_size":
                        keys.append(loc.file_size)
                    elif r.rule == "longest_filename":
                        keys.append(len(loc.filename))
                    elif r.rule == "longest_path":
                        keys.append(len(loc.file_path))
                    elif r.rule == "highest_ai_score":
                        keys.append(mc.ai_score)
                    elif r.rule == "filename_contains":
                        keys.append(1 if r.value and r.value.lower() in loc.filename.lower() else 0)
                    elif r.rule == "filename_not_contains":
                        keys.append(1 if r.value and r.value.lower() not in loc.filename.lower() else 0)
                keys.append(lid)
                return tuple(keys)

            # Sort ascending by mark priority -> index 0 is the 1 keeper; index 1..N are marked!
            ordered = sorted(valid, key=_mark_priority)
            for lid in ordered[1:]:
                if _can_mark(lid):
                    marked.add(lid)

    elif req.action == "by_text" and req.text_pattern:
        flags = 0 if req.case_sensitive else re.IGNORECASE
        pattern = re.compile(req.text_pattern if req.use_regex else re.escape(req.text_pattern), flags)

        tags_by_hash: dict[str, list[str]] = defaultdict(list)
        if req.text_field == "tag":
            hashes = list({mc.content_hash for _, mc in loc_map.values()})
            trows = (
                db.query(MediaTag.content_hash, MediaTag.tag_name)
                .filter(MediaTag.content_hash.in_(hashes), MediaTag.source_type != "manual_remove")
                .all()
            )
            for h, tn in trows:
                tags_by_hash[h].append(tn)

        for lid, (loc, mc) in loc_map.items():
            if req.text_field == "filename":
                matched = bool(pattern.search(loc.filename))
            elif req.text_field == "dir_path":
                matched = bool(pattern.search(loc.dir_path))
            else:
                matched = any(pattern.search(t) for t in tags_by_hash.get(mc.content_hash, []))
            if matched:
                if req.unmark_mode:
                    marked.discard(lid)
                elif _can_mark(lid):
                    marked.add(lid)

    elif req.action == "by_dir" and req.target_dir:
        norm_target = normalize_path(req.target_dir)
        t_cmp = norm_target.lower() if os.name == "nt" else norm_target

        def _in_target(dir_path: str) -> bool:
            d = normalize_path(dir_path)
            d_cmp = d.lower() if os.name == "nt" else d
            if req.include_subdirs:
                return d_cmp == t_cmp or d_cmp.startswith(t_cmp.rstrip("/\\") + os.sep)
            return d_cmp == t_cmp

        for group in req.groups:
            in_ids = [lid for lid in group if lid in loc_map and _in_target(loc_map[lid][0].dir_path)]
            out_ids = [lid for lid in group if lid in loc_map and not _in_target(loc_map[lid][0].dir_path)]
            if not in_ids or not out_ids:
                continue
            if req.dir_mode == "mark_outside":
                for lid in out_ids:
                    if _can_mark(lid):
                        marked.add(lid)
            else:
                for lid in in_ids:
                    if _can_mark(lid):
                        marked.add(lid)

    return {"marked_ids": sorted(marked)}


def generate_diff_heatmap_png(
    path_a: str | Path,
    path_b: str | Path,
    mode: str = "pixel",  # pixel | structural
    max_dim: int = 960,
) -> bytes:
    """
    Generate a transparent RGBA PNG heatmap highlighting where two images differ most!
    - mode='pixel': aligns both images and highlights pixel/local-variance differences (ideal for diffs, expressions, watermarks).
    - mode='structural': compares Sobel edge structure maps on a coarse patch grid (ideal for lineart vs finished art!).
    """
    with Image.open(path_a) as ia, Image.open(path_b) as ib:
        im_a = ImageOps.exif_transpose(ia).convert("RGB")
        im_b = ImageOps.exif_transpose(ib).convert("RGB")

    # Align to image A's aspect ratio (capped at max_dim)
    im_a.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    w, h = im_a.size
    im_b = im_b.resize((w, h), Image.Resampling.LANCZOS)

    arr_a = np.asarray(im_a, dtype=np.float32) / 255.0
    arr_b = np.asarray(im_b, dtype=np.float32) / 255.0

    if mode == "structural":
        # Edge magnitude comparison — ignores pure color fills, focuses on line/pose/object changes!
        ga = np.asarray(im_a.convert("L").filter(ImageFilter.FIND_EDGES), dtype=np.float32) / 255.0
        gb = np.asarray(im_b.convert("L").filter(ImageFilter.FIND_EDGES), dtype=np.float32) / 255.0
        ga = ga / (float(np.percentile(ga, 95)) + 1e-4)
        gb = gb / (float(np.percentile(gb, 95)) + 1e-4)
        raw_diff = np.abs(np.clip(ga, 0, 1) - np.clip(gb, 0, 1))
        # Smooth into coarse patch heatmap
        patch_img = Image.fromarray(np.uint8(np.clip(raw_diff * 255, 0, 255))).resize((32, 32), Image.Resampling.BILINEAR)
        patch_img = patch_img.resize((w, h), Image.Resampling.BICUBIC)
        diff = np.asarray(patch_img, dtype=np.float32) / 255.0
    else:
        # Pixel L1 + max-channel difference with slight Gaussian blur to suppress JPEG mosquito noise
        delta = np.abs(arr_a - arr_b)
        raw_diff = 0.6 * delta.mean(axis=2) + 0.4 * delta.max(axis=2)
        blur_img = Image.fromarray(np.uint8(np.clip(raw_diff * 255, 0, 255))).filter(ImageFilter.GaussianBlur(radius=3))
        diff = np.asarray(blur_img, dtype=np.float32) / 255.0

    # Normalize against 99th percentile so subtle differences pop clearly
    peak = max(float(np.percentile(diff, 99)), 0.08)
    norm = np.clip((diff - 0.03) / peak, 0.0, 1.0)

    # Colormap: transparent -> amber/yellow -> bright crimson red
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, 0] = np.uint8(np.clip(255 * np.power(norm, 0.5), 0, 255))  # R
    rgba[:, :, 1] = np.uint8(np.clip(255 * (1.0 - norm) * (norm > 0.08), 0, 220))  # G
    rgba[:, :, 2] = np.uint8(np.clip(40 * (1.0 - norm), 0, 255))  # B
    rgba[:, :, 3] = np.uint8(np.clip(norm * 225, 0, 225))  # Alpha

    out = Image.fromarray(rgba, mode="RGBA")
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()
