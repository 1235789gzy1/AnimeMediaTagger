from __future__ import annotations

import csv
import gzip
import json
import logging
import threading
import time
from pathlib import Path
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..database import SessionLocal
from ..models import MediaTag, TagAlias

logger = logging.getLogger(__name__)

# In-memory tag frequency cache so autocomplete NEVER full-scans 14M+ media_tags rows on keystrokes!
_TAG_CACHE_LOCK = threading.Lock()
_TAG_CACHE_TS: float = 0.0
_TAG_CACHE_REFRESHING: bool = False
_MANUAL_TAG_CACHE: list[tuple[str, str, int]] = []  # (tag_name, category, cnt)
_AI_TAG_CACHE: list[tuple[str, str, int]] = []      # (tag_name, category, cnt)


def _refresh_tag_freq_bg() -> None:
    global _TAG_CACHE_TS, _TAG_CACHE_REFRESHING, _MANUAL_TAG_CACHE, _AI_TAG_CACHE
    db = SessionLocal()
    try:
        rows = (
            db.query(
                MediaTag.tag_name,
                MediaTag.category,
                MediaTag.source_type,
                func.count(MediaTag.id).label("cnt"),
            )
            .filter(MediaTag.source_type.in_(["manual_add", "ai_model"]))
            .group_by(MediaTag.tag_name, MediaTag.category, MediaTag.source_type)
            .all()
        )
        m_list: list[tuple[str, str, int]] = []
        a_list: list[tuple[str, str, int]] = []
        for tn, cat, src, cnt in rows:
            if src == "manual_add":
                m_list.append((tn, cat, int(cnt)))
            elif src == "ai_model":
                a_list.append((tn, cat, int(cnt)))
        m_list.sort(key=lambda x: -x[2])
        a_list.sort(key=lambda x: -x[2])
        with _TAG_CACHE_LOCK:
            _MANUAL_TAG_CACHE = m_list
            _AI_TAG_CACHE = a_list
            _TAG_CACHE_TS = time.monotonic()
        logger.info("Refreshed tag frequency cache: %d manual, %d AI tags.", len(m_list), len(a_list))
    except Exception as exc:
        logger.warning("Tag frequency cache refresh failed: %s", exc)
    finally:
        db.close()
        with _TAG_CACHE_LOCK:
            _TAG_CACHE_REFRESHING = False


def _get_cached_tag_freqs() -> tuple[list[tuple[str, str, int]], list[tuple[str, str, int]]]:
    """Return cached (manual_tags, ai_tags) in O(1) without blocking; triggers background refresh every 5 min."""
    global _TAG_CACHE_REFRESHING
    now = time.monotonic()
    with _TAG_CACHE_LOCK:
        stale = (_TAG_CACHE_TS == 0.0) or ((now - _TAG_CACHE_TS) >= 300.0)
        if stale and not _TAG_CACHE_REFRESHING:
            _TAG_CACHE_REFRESHING = True
            threading.Thread(target=_refresh_tag_freq_bg, daemon=True, name="amt-tag-freq-cache").start()
        return _MANUAL_TAG_CACHE, _AI_TAG_CACHE

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
BUILTIN_FULL_GZ = DATA_DIR / "danbooru_zh_builtin.csv.gz"
BUILTIN_FALLBACK_JSON = DATA_DIR / "zh_tags_builtin.json"
CHAR_PINYIN_GZ = DATA_DIR / "char_pinyin.json.gz"

# Fast in-memory index loaded once at startup:
# tag_en -> (alias_zh, category, synonyms_zh)
_BUILTIN_MAP: dict[str, tuple[str, str, str]] = {}
# tag_en -> (full_pinyin_concat, initials_concat)
_BUILTIN_PINYIN: dict[str, tuple[str, str]] = {}
_CHAR_PINYIN: dict[str, str] = {}
_BUILTIN_LOADED = False


def _to_pinyin_pair(text: str) -> tuple[str, str]:
    """Convert Chinese text to (full_pinyin, initials) using zero-dep char table."""
    if not text or not _CHAR_PINYIN:
        return ("", "")
    full_parts: list[str] = []
    init_parts: list[str] = []
    for ch in text:
        py = _CHAR_PINYIN.get(ch)
        if py:
            full_parts.append(py)
            init_parts.append(py[0])
        elif ch.isascii() and ch.isalnum():
            c = ch.lower()
            full_parts.append(c)
            init_parts.append(c)
    return ("".join(full_parts), "".join(init_parts))


def _pinyin_matches(query_py: str, text: str) -> bool:
    """Check if ASCII pinyin query matches Chinese text's full pinyin or initials."""
    if not query_py or not text or not _CHAR_PINYIN:
        return False
    full_py, init_py = _to_pinyin_pair(text)
    if not full_py:
        return False
    return query_py in full_py or (len(query_py) >= 2 and query_py in init_py)


def _is_pinyin_query(term: str) -> bool:
    s = term.replace(" ", "").replace("_", "")
    return len(s) >= 2 and s.isascii() and s.isalpha()


def _ensure_builtin_loaded() -> None:
    global _BUILTIN_LOADED
    if _BUILTIN_LOADED:
        return
    _BUILTIN_LOADED = True

    if CHAR_PINYIN_GZ.exists():
        try:
            with gzip.open(CHAR_PINYIN_GZ, "rt", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    _CHAR_PINYIN.update(data)
            logger.info("Loaded %d CJK pinyin entries into memory.", len(_CHAR_PINYIN))
        except Exception as exc:
            logger.warning("Failed to load %s: %s", CHAR_PINYIN_GZ, exc)

    if BUILTIN_FULL_GZ.exists():
        try:
            with gzip.open(BUILTIN_FULL_GZ, "rt", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    t_en = (row.get("tag_en") or "").strip().lower()
                    zh = (row.get("alias_zh") or "").strip()
                    cat = (row.get("category") or "general").strip()
                    syns = (row.get("synonyms_zh") or "").strip()
                    if t_en and zh:
                        _BUILTIN_MAP[t_en] = (zh, cat, syns)
            logger.info("Loaded %d built-in Chinese Danbooru tags into memory.", len(_BUILTIN_MAP))
        except Exception as exc:
            logger.warning("Failed to load %s: %s", BUILTIN_FULL_GZ, exc)

    # Also merge curated fallback JSON (preserves handy custom overrides like 三次元/实拍照片)
    if BUILTIN_FALLBACK_JSON.exists():
        try:
            items = json.loads(BUILTIN_FALLBACK_JSON.read_text(encoding="utf-8"))
            for item in items:
                t_en = item["tag_en"].strip().lower()
                zh = item["alias_zh"].strip()
                cat = item.get("category", "general")
                if t_en not in _BUILTIN_MAP:
                    _BUILTIN_MAP[t_en] = (zh, cat, "")
                else:
                    # Keep curated zh in synonyms if different so both search cleanly
                    old_zh, old_cat, old_syn = _BUILTIN_MAP[t_en]
                    if zh != old_zh and zh not in old_syn:
                        merged_syn = f"{old_syn}|{zh}" if old_syn else zh
                        _BUILTIN_MAP[t_en] = (old_zh, old_cat, merged_syn)
        except Exception as exc:
            logger.warning("Failed to merge %s: %s", BUILTIN_FALLBACK_JSON, exc)

    # Pre-index pinyin for all built-in Chinese tags so pinyin autocomplete is O(N) string scan (~3ms)
    if _CHAR_PINYIN:
        for t_en, (zh, _cat, syns) in _BUILTIN_MAP.items():
            full_py, init_py = _to_pinyin_pair(zh)
            if syns:
                syn_full, syn_init = _to_pinyin_pair(syns.replace("|", " "))
                if syn_full:
                    full_py = f"{full_py}|{syn_full}" if full_py else syn_full
                    init_py = f"{init_py}|{syn_init}" if init_py else syn_init
            if full_py:
                _BUILTIN_PINYIN[t_en] = (full_py, init_py)


def seed_builtin_tag_aliases(_db: Session) -> int:
    """Warm up the 42,500+ in-memory Chinese Danbooru tag dictionary (custom user aliases live in TagAlias table)."""
    _ensure_builtin_loaded()
    return len(_BUILTIN_MAP)


def get_zh_map(db: Session, en_tags: list[str]) -> dict[str, str]:
    """O(1) lookup from 42,500+ built-in Chinese tags, overlaid with user custom TagAlias overrides."""
    _ensure_builtin_loaded()
    if not en_tags:
        return {}
    unique = list(set(en_tags))
    out: dict[str, str] = {}
    for t in unique:
        hit = _BUILTIN_MAP.get(t)
        if hit:
            out[t] = hit[0]

    # User custom DB aliases take highest precedence
    rows = db.query(TagAlias).filter(TagAlias.tag_en.in_(unique), TagAlias.is_custom == True).all()
    for r in rows:
        out[r.tag_en] = r.alias_zh
    return out


def resolve_query_token_to_en_tags(db: Session, token: str) -> list[str]:
    """
    Resolve a user search token (Chinese main name, Chinese synonym, or English) to canonical Danbooru tags.
    Example: '雷电将军' -> ['raiden_shogun'], '打码' -> ['censored', 'mosaic_censoring'], '欧派' -> ['breasts'].
    """
    _ensure_builtin_loaded()
    tok = token.strip()
    if not tok:
        return []
    low = tok.lower().replace(" ", "_")

    resolved: list[str] = []

    # 1. Custom DB aliases first
    custom_rows = (
        db.query(TagAlias.tag_en)
        .filter(
            TagAlias.is_custom == True,
            or_(TagAlias.alias_zh.ilike(f"%{tok}%"), TagAlias.tag_en.ilike(f"%{low}%")),
        )
        .limit(20)
        .all()
    )
    for (t_en,) in custom_rows:
        resolved.append(t_en)

    # 2. Exact built-in zh/synonym matches, then substring/pinyin matches
    py_q = low.replace("_", "") if _is_pinyin_query(tok) else ""
    exact_hits: list[str] = []
    sub_hits: list[str] = []
    for t_en, (zh, _cat, syns) in _BUILTIN_MAP.items():
        if t_en == low or zh == tok or (syns and tok in syns.split("|")):
            exact_hits.append(t_en)
        elif tok in zh or (syns and tok in syns) or (len(low) >= 3 and low in t_en):
            if len(sub_hits) < 25:
                sub_hits.append(t_en)
        elif py_q:
            py_pair = _BUILTIN_PINYIN.get(t_en)
            if py_pair and (py_q == py_pair[0] or py_q == py_pair[1]):
                exact_hits.append(t_en)
            elif py_pair and (py_q in py_pair[0] or (len(py_q) >= 2 and py_q in py_pair[1])):
                if len(sub_hits) < 25:
                    sub_hits.append(t_en)

    resolved.extend(exact_hits)
    if not exact_hits:
        resolved.extend(sub_hits[:15])
    if low not in resolved:
        resolved.insert(0, low)
    return list(dict.fromkeys(resolved))[:30]


def autocomplete_tags(db: Session, q: str, limit: int = 25, mode: str = "search") -> list[dict]:
    """
    Tag autocomplete with strict priority tiers:
    - mode='manual':
        1. Tier 1 (`user_custom`): User's own manually-created tags (manual_add, custom OC models, custom aliases) — HIGHEST priority!
        2. Tier 2 (`model_vocab`): Tags from downloaded AI models' vocabularies & AI-tagged library tags!
        3. Tier 3 (`builtin_dict`): 42,512-entry Chinese/English Danbooru dictionary fallback.
    - mode='search': prioritizes real library tag frequency + user custom tags.
    """
    from ..models import CustomConceptModel
    from .inference import inference_manager

    _ensure_builtin_loaded()
    term = q.strip()
    low = term.lower().replace(" ", "_")
    py_q = low.replace("_", "") if _is_pinyin_query(term) else ""
    cand_en = set(resolve_query_token_to_en_tags(db, term)) if term else set()

    results: list[dict] = []
    seen: set[str] = set()

    def _matches(t_en: str, zh: str | None) -> bool:
        if not term:
            return True
        if low in t_en or t_en in cand_en:
            return True
        if zh and term.lower() in zh.lower():
            return True
        if py_q and zh and _pinyin_matches(py_q, zh):
            return True
        hit = _BUILTIN_MAP.get(t_en)
        if hit:
            b_zh, _b_cat, b_syn = hit
            if term in b_zh or (b_syn and term in b_syn):
                return True
            if py_q:
                py_pair = _BUILTIN_PINYIN.get(t_en)
                if py_pair and (py_q in py_pair[0] or py_q in py_pair[1]):
                    return True
        return False

    # ---------------- TIER 1: User-created tags (HIGHEST PRIORITY, zero full-table scan!) ----------------
    manual_rows, ai_cache_rows = _get_cached_tag_freqs()
    custom_aliases = db.query(TagAlias).filter(TagAlias.is_custom == True).all()
    custom_zh_map = {a.tag_en: a.alias_zh for a in custom_aliases}
    custom_oc_rows = db.query(CustomConceptModel).all()

    tier1_candidates: list[tuple[str, str, str | None, int]] = []
    t1_seen: set[str] = set()

    # 1a. Tags already manually added to images
    for tn, cat, cnt in manual_rows:
        zh = custom_zh_map.get(tn) or (_BUILTIN_MAP[tn][0] if tn in _BUILTIN_MAP else None)
        if _matches(tn, zh):
            t1_seen.add(tn)
            tier1_candidates.append((tn, cat, zh, int(cnt)))

    # 1b. Trained custom OC models
    for oc in custom_oc_rows:
        if oc.tag_name not in t1_seen:
            zh = oc.alias_zh or custom_zh_map.get(oc.tag_name)
            if _matches(oc.tag_name, zh):
                t1_seen.add(oc.tag_name)
                tier1_candidates.append((oc.tag_name, oc.category, zh, oc.positive_count))

    # 1c. User-created custom aliases in Settings
    for a in custom_aliases:
        if a.tag_en not in t1_seen and _matches(a.tag_en, a.alias_zh):
            t1_seen.add(a.tag_en)
            tier1_candidates.append((a.tag_en, a.category, a.alias_zh, 0))

    for tn, cat, zh, cnt in tier1_candidates:
        if len(results) >= limit:
            break
        seen.add(tn)
        results.append(
            {
                "tag_en": tn,
                "alias_zh": zh,
                "category": cat,
                "count": cnt,
                "source": "user_custom",
            }
        )

    # ---------------- TIER 2: Model-provided tags (In-memory frequency cache -> instant <2ms!) ----------------
    if len(results) < limit and ai_cache_rows:
        for tn, cat, cnt in ai_cache_rows:
            if len(results) >= limit:
                break
            if tn in seen:
                continue
            zh = custom_zh_map.get(tn) or (_BUILTIN_MAP[tn][0] if tn in _BUILTIN_MAP else None)
            if _matches(tn, zh):
                seen.add(tn)
                results.append(
                    {
                        "tag_en": tn,
                        "alias_zh": zh,
                        "category": cat,
                        "count": int(cnt),
                        "source": "model_vocab",
                    }
                )

    # 2b. Full vocabulary of downloaded ONNX tagger models (WD14 / Camie v2 / PixAI v0.9)
    if term and len(results) < limit:
        model_vocab = inference_manager.get_all_downloaded_tagger_vocab(db)
        exact_m: list[tuple[str, str, str | None]] = []
        sub_m: list[tuple[str, str, str | None]] = []
        for tn, cat in model_vocab:
            if tn in seen:
                continue
            hit = _BUILTIN_MAP.get(tn)
            zh = hit[0] if hit else None
            syns = hit[2] if hit else ""
            py_pair = _BUILTIN_PINYIN.get(tn) if py_q else None
            if tn == low or tn.startswith(low) or (zh and (zh == term or zh.startswith(term))) or (py_pair and (py_pair[0].startswith(py_q) or py_pair[1] == py_q)):
                exact_m.append((tn, cat, zh))
            elif low in tn or (zh and term in zh) or (syns and term in syns) or (py_pair and (py_q in py_pair[0] or py_q in py_pair[1])):
                if len(sub_m) < limit * 2:
                    sub_m.append((tn, cat, zh))

        for tn, cat, zh in exact_m + sub_m:
            if len(results) >= limit:
                break
            if tn in seen:
                continue
            seen.add(tn)
            results.append(
                {
                    "tag_en": tn,
                    "alias_zh": zh,
                    "category": cat,
                    "count": 0,
                    "source": "model_vocab",
                }
            )

    # ---------------- TIER 3: Built-in 42,512 Chinese Danbooru Dictionary fallback ----------------
    if term and len(results) < limit:
        for tn, (zh, cat, syns) in _BUILTIN_MAP.items():
            if len(results) >= limit:
                break
            if tn in seen:
                continue
            py_pair = _BUILTIN_PINYIN.get(tn) if py_q else None
            if term in zh or (syns and term in syns) or low in tn or (py_pair and (py_q in py_pair[0] or py_q in py_pair[1])):
                seen.add(tn)
                results.append(
                    {
                        "tag_en": tn,
                        "alias_zh": zh,
                        "category": cat,
                        "count": 0,
                        "source": "builtin_dict",
                    }
                )

    if mode == "search":
        # In gallery search, keep user_custom boosted slightly while sorting primarily by actual library count
        results.sort(key=lambda x: (0 if x["count"] > 0 else 1, -x["count"], 0 if x["source"] == "user_custom" else 1))
    # In mode='manual', preserve strict priority order: user_custom -> model_vocab -> builtin_dict!
    return results[:limit]


def search_builtin_dictionary(q: str = "", limit: int = 100) -> list[dict]:
    _ensure_builtin_loaded()
    term = q.strip()
    low = term.lower().replace(" ", "_")
    out: list[dict] = []
    for idx, (t_en, (zh, cat, syns)) in enumerate(_BUILTIN_MAP.items()):
        if not term or term in zh or (syns and term in syns) or low in t_en:
            out.append(
                {
                    "id": -(idx + 1),
                    "tag_en": t_en,
                    "alias_zh": zh,
                    "synonyms_zh": syns,
                    "category": cat,
                    "is_custom": False,
                }
            )
            if len(out) >= limit:
                break
    return out
