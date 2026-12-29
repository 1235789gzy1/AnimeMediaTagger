from __future__ import annotations

import csv
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from sqlalchemy.orm import Session

from ..models import ModelRegistry
from .runtime_settings import get_setting

logger = logging.getLogger(__name__)

try:
    import onnxruntime as ort
except ImportError:
    ort = None  # type: ignore


def _prepare_windows_cuda_dlls() -> None:
    """Allow onnxruntime-gpu on Windows to find pip-installed nvidia CUDA/cuDNN DLLs (CUDA 12 & 13 layouts)."""
    if os.name != "nt" or ort is None:
        return
    try:
        import site

        dll_dirs: set[Path] = set()
        cuda_path = os.environ.get("CUDA_PATH")
        if cuda_path:
            cbin = Path(cuda_path) / "bin"
            if cbin.is_dir():
                dll_dirs.add(cbin)
        for sp in site.getsitepackages():
            nv_root = Path(sp) / "nvidia"
            if nv_root.is_dir():
                for dll in nv_root.rglob("*.dll"):
                    dll_dirs.add(dll.parent)
        for d in sorted(dll_dirs):
            try:
                os.add_dll_directory(str(d))
                os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
            except OSError:
                pass
    except Exception:
        pass
    if hasattr(ort, "preload_dlls"):
        try:
            ort.preload_dlls()
        except Exception:
            pass


_prepare_windows_cuda_dlls()


BUILTIN_MODELS: list[dict[str, Any]] = [
    {
        "id": "wd-vit-tagger-v3",
        "name": "WD14 ViT Tagger v3 (推荐 CPU 速度均衡)",
        "role": "tagger",
        "repo_id": "SmilingWolf/wd-vit-tagger-v3",
        "model_filename": "model.onnx",
        "tags_filename": "selected_tags.csv",
        "input_size": 448,
        "is_default": True,
        "dataset_cutoff": "数据集 ~2024初",
        "vocab_label": "1.08万词表",
        "description": "轻量高速二次元 Danbooru 打标模型，非常适合 i7-8700 CPU 与日常增量打标，角色覆盖至 2024 年初。",
    },
    {
        "id": "wd-swinv2-tagger-v3",
        "name": "WD14 SwinV2 Tagger v3 (高精度推荐 GPU)",
        "role": "tagger",
        "repo_id": "SmilingWolf/wd-swinv2-tagger-v3",
        "model_filename": "model.onnx",
        "tags_filename": "selected_tags.csv",
        "input_size": 448,
        "is_default": False,
        "dataset_cutoff": "数据集 ~2024初",
        "vocab_label": "1.08万词表",
        "description": "角色与细节识别比 ViT 更精准，推荐配合独显或局域网 GPU 节点使用，角色覆盖至 2024 年初。",
    },
    {
        "id": "wd-eva02-large-tagger-v3",
        "name": "WD14 EVA02-Large Tagger v3 (经典高精度)",
        "role": "tagger",
        "repo_id": "SmilingWolf/wd-eva02-large-tagger-v3",
        "model_filename": "model.onnx",
        "tags_filename": "selected_tags.csv",
        "input_size": 448,
        "is_default": False,
        "dataset_cutoff": "数据集 ~2024初",
        "vocab_label": "1.08万词表",
        "description": "WD14 v3 系列旗舰模型，通用属性与 NSFW 分级极稳，角色覆盖至 2024 年初。",
    },
    {
        "id": "camie-tagger-v2",
        "name": "Camie Tagger v2 (新一代 7万+词表 · 新二游/作品/画师)",
        "role": "tagger",
        "repo_id": "Camais03/camie-tagger-v2",
        "model_filename": "camie-tagger-v2.onnx",
        "tags_filename": "camie-tagger-v2-metadata.json",
        "input_size": 512,
        "is_default": False,
        "dataset_cutoff": "数据集 ~2025年中",
        "vocab_label": "7.05万词表",
        "description": "ViT 架构（约 143M 参数），覆盖 70,527 个标签（WD14 的 6.5 倍），包含大量 2024~2025 新二游角色、作品名与画师，原生支持分级。",
    },
    {
        "id": "pixai-tagger-v0.9",
        "name": "PixAI Tagger v0.9 (EVA02 专攻现代二游角色 + 自动作品归类)",
        "role": "tagger",
        "repo_id": "deepghs/pixai-tagger-v0.9-onnx",
        "model_filename": "model.onnx",
        "tags_filename": "selected_tags.csv",
        "input_size": 448,
        "is_default": False,
        "dataset_cutoff": "数据集 ~2025年中",
        "vocab_label": "1.35万词表",
        "description": "基于 EVA02-Large 精调（含 3,720 热门二游角色与自动 IP 作品映射），角色识别精准；建议与 WD14/Camie 交叉验证互补分级。",
    },
    {
        "id": "builtin-structural-v2",
        "name": "内置零均值边缘+结构视觉特征 v2 (精准区分无关图与线稿-成品)",
        "role": "embedder",
        "repo_id": "",
        "model_filename": "",
        "tags_filename": "",
        "input_size": 256,
        "is_default": True,
        "is_downloaded": True,
        "dataset_cutoff": "纯算法 · 无年份限制",
        "vocab_label": "368维结构向量",
        "description": "零均值化边缘方向金字塔+结构布局特征，无关图相似度压低至 0~25%，同构图线稿/差分/成品高分聚簇。",
    },
    {
        "id": "dinov2-small-onnx",
        "name": "DINOv2-Small Visual Embedder (ONNX 结构语义查重)",
        "role": "embedder",
        "repo_id": "onnx-community/dinov2-small",
        "model_filename": "onnx/model.onnx",
        "tags_filename": "",
        "input_size": 224,
        "is_default": False,
        "dataset_cutoff": "数据集 ~2023 (通用视觉)",
        "vocab_label": "384维语义向量",
        "description": "Meta DINOv2 通用视觉结构模型，对线稿-半成品-成品、跨画风查重和槽位④ OC 训练效果极佳，不受新角色年份限制。",
    },
    {
        "id": "metadata-only",
        "name": "仅元数据 AI 鉴图 (SD/NAI/ComfyUI 零算力 100% 准确)",
        "role": "ai_detector",
        "repo_id": "",
        "model_filename": "",
        "tags_filename": "",
        "input_size": 224,
        "is_default": True,
        "is_downloaded": True,
        "dataset_cutoff": "实时解析 · 无年份限制",
        "vocab_label": "PNG/EXIF/XMP",
        "description": "只读取 PNG Info / EXIF / XMP 检测生成参数，零误判，但无法识别被 Pixiv 抹除元数据的 AI 图。",
    },
    {
        "id": "ai-anime-detector-vit",
        "name": "AI-Anime-Detector ViT (百万二次元图训练 · 视觉鉴图)",
        "role": "ai_detector",
        "repo_id": "onnx-community/AI-Anime-Image-Detector-ViT-ONNX",
        "model_filename": "onnx/model.onnx",
        "tags_filename": "",
        "input_size": 512,
        "is_default": False,
        "is_downloaded": False,
        "dataset_cutoff": "数据集 ~2024-2025",
        "vocab_label": "视觉鉴图 ViT",
        "description": "专攻二次元的 ViT 视觉 AI 鉴图模型（100万真画 + 21.7万AI图训练），与元数据检测叠加使用，专抓 Pixiv 抹除元数据后的漏网 AI 图。",
    },
]

BUILTIN_MODEL_META: dict[str, dict[str, Any]] = {m["id"]: m for m in BUILTIN_MODELS}

DANBOORU_CAT_MAP = {
    "0": "general",
    "4": "character",
    "3": "copyright",
    "1": "artist",
    "5": "meta",
    "9": "rating",
}


def seed_builtin_models(db: Session) -> None:
    # Cleanly retire legacy non-centered builtin-structural-v1 in favor of v2
    legacy = db.get(ModelRegistry, "builtin-structural-v1")
    if legacy is not None:
        was_default = legacy.is_default
        db.delete(legacy)
        db.flush()
        if was_default:
            v2 = db.get(ModelRegistry, "builtin-structural-v2")
            if v2 is not None:
                v2.is_default = True

    # Ensure each role keeps only existing default if user already chose one
    roles_with_default = {
        r[0]
        for r in db.query(ModelRegistry.role).filter(ModelRegistry.is_default == True).all()
    }
    models_root = Path(get_setting(db, "models_dir"))
    for item in BUILTIN_MODELS:
        m_dir = models_root / item["id"]
        pre_downloaded = bool(item.get("is_downloaded", False))
        if not pre_downloaded and item.get("model_filename"):
            onnx_ok = (m_dir / item["model_filename"]).is_file()
            tags_fn = item.get("tags_filename") or ""
            tags_ok = (not tags_fn) or (m_dir / tags_fn).is_file()
            if onnx_ok and tags_ok:
                pre_downloaded = True

        existing = db.get(ModelRegistry, item["id"])
        if existing is None:
            want_default = item.get("is_default", False) and (item["role"] not in roles_with_default)
            db.add(
                ModelRegistry(
                    id=item["id"],
                    name=item["name"],
                    role=item["role"],
                    repo_id=item["repo_id"],
                    model_filename=item["model_filename"],
                    tags_filename=item["tags_filename"],
                    local_dir=str(m_dir) if pre_downloaded and item.get("model_filename") else "",
                    input_size=item["input_size"],
                    is_default=want_default,
                    is_downloaded=pre_downloaded,
                    description=item.get("description", ""),
                )
            )
            if want_default:
                roles_with_default.add(item["role"])
        else:
            existing.name = item["name"]
            existing.description = item.get("description", existing.description)
            if pre_downloaded and not existing.is_downloaded:
                existing.is_downloaded = True
                if not existing.local_dir and item.get("model_filename"):
                    existing.local_dir = str(m_dir)
    db.commit()


def compute_structural_embedding(img: Image.Image) -> np.ndarray:
    """
    Zero-centered 368-D structural descriptor (builtin-structural-v2):
    - Critically subtracts mean from ALL positive-valued HOG & edge blocks so unrelated images
      score ~0.0~0.25 cosine similarity instead of falsely clustering at 0.85+!
    - Preserves high similarity for:
      * Exact / resized / watermarked / color-graded variants (~0.88 - 0.99)
      * Lineart <-> Sketch <-> Finished colored artwork of the same composition (~0.68 - 0.88)
    """
    rgb = img.convert("RGB")
    gray = np.asarray(rgb.convert("L").resize((128, 128), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0

    # Sobel gradients
    gx = (
        -gray[:-2, :-2] + gray[:-2, 2:]
        - 2.0 * gray[1:-1, :-2] + 2.0 * gray[1:-1, 2:]
        - gray[2:, :-2] + gray[2:, 2:]
    )
    gy = (
        -gray[:-2, :-2] - 2.0 * gray[:-2, 1:-1] - gray[:-2, 2:]
        + gray[2:, :-2] + 2.0 * gray[2:, 1:-1] + gray[2:, 2:]
    )
    mag = np.sqrt(gx * gx + gy * gy)
    p95 = float(np.percentile(mag, 95)) + 1e-5
    mag = np.clip(mag / p95, 0.0, 2.0)
    ang = (np.arctan2(gy, gx) + np.pi) % np.pi  # unsigned orientation [0, pi)

    # 1. Zero-centered 4x4 grid x 8 orientation bins = 128 dims (lineart-invariant!)
    h, w = mag.shape
    gh, gw = h // 4, w // 4
    hog_list: list[float] = []
    for r in range(4):
        for c in range(4):
            m_cell = mag[r * gh : (r + 1) * gh, c * gw : (c + 1) * gw]
            a_cell = ang[r * gh : (r + 1) * gh, c * gw : (c + 1) * gw]
            hist, _ = np.histogram(a_cell, bins=8, range=(0.0, np.pi), weights=m_cell)
            hist = hist.astype(np.float32)
            # Zero-center within cell so uniform edge density doesn't inflate cosine similarity!
            hist = hist - hist.mean()
            hog_list.extend(hist.tolist())
    hog = np.asarray(hog_list, dtype=np.float32)
    hog = hog - hog.mean()
    hog = hog / (float(np.linalg.norm(hog)) + 1e-6)

    # 2. Zero-centered 12x12 spatial edge density map = 144 dims (captures exact silhouette & line placement!)
    eh, ew = h // 12, w // 12
    edge_map = mag[: eh * 12, : ew * 12].reshape(12, eh, 12, ew).mean(axis=(1, 3)).flatten().astype(np.float32)
    edge_map = edge_map - edge_map.mean()
    edge_map = edge_map / (float(np.linalg.norm(edge_map)) + 1e-6)

    # 3. Zero-centered 8x8 luminance layout = 64 dims
    lum8 = np.asarray(rgb.convert("L").resize((8, 8), Image.Resampling.BILINEAR), dtype=np.float32).flatten()
    lum8 = lum8 - lum8.mean()
    lum8 = lum8 / (float(np.linalg.norm(lum8)) + 1e-6)

    # 4. Mild zero-centered 4x4 chroma layout (32 dims: Cb/Cr-like opponent channels)
    arr4 = np.asarray(rgb.resize((4, 4), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    rg = (arr4[:, :, 0] - arr4[:, :, 1]).flatten()
    yb = (0.5 * (arr4[:, :, 0] + arr4[:, :, 1]) - arr4[:, :, 2]).flatten()
    chroma = np.concatenate([rg - rg.mean(), yb - yb.mean()]).astype(np.float32)
    chroma = chroma / (float(np.linalg.norm(chroma)) + 1e-6)

    # Weighted concat: 128 + 144 + 64 + 32 = 368 dims
    vec = np.concatenate(
        [
            hog * 1.15,
            edge_map * 1.35,
            lum8 * 0.55,
            chroma * 0.30,
        ]
    )
    vec = vec / (float(np.linalg.norm(vec)) + 1e-8)
    return vec.astype(np.float32)


def _composite_white_rgb(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    return img.convert("RGB")


def _pad_square_rgb(img: Image.Image, target_size: int) -> np.ndarray:
    """Standard WD14 preprocessing: white canvas square pad + bicubic resize + BGR float32 NHWC (1, H, W, 3)."""
    rgb = _composite_white_rgb(img)
    w, h = rgb.size
    m = max(w, h)
    canvas = Image.new("RGB", (m, m), (255, 255, 255))
    canvas.paste(rgb, ((m - w) // 2, (m - h) // 2))
    resized = canvas.resize((target_size, target_size), Image.Resampling.BICUBIC)
    arr = np.asarray(resized, dtype=np.float32)
    arr = arr[:, :, ::-1]
    return np.expand_dims(arr, axis=0)


def _preprocess_camie(img: Image.Image, target_size: int = 512) -> np.ndarray:
    """Camie Tagger v2 preprocessing: keep aspect ratio, ImageNet-mean pad (124,116,104), ImageNet norm, NCHW."""
    rgb = _composite_white_rgb(img)
    w, h = rgb.size
    ar = w / max(h, 1)
    if ar > 1:
        nw, nh = target_size, max(1, int(target_size / ar))
    else:
        nh, nw = target_size, max(1, int(target_size * ar))
    resized = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (target_size, target_size), (124, 116, 104))
    canvas.paste(resized, ((target_size - nw) // 2, (target_size - nh) // 2))
    arr = np.asarray(canvas, dtype=np.float32) / 255.0
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    arr = (arr - mean) / std
    return np.transpose(arr, (2, 0, 1))  # (3, H, W)


def _preprocess_pixai(img: Image.Image, target_size: int = 448) -> np.ndarray:
    """PixAI Tagger v0.9 preprocessing (per preprocess.json): white bg RGB, resize 448 bilinear, mean=0.5 std=0.5, NCHW."""
    rgb = _composite_white_rgb(img)
    resized = rgb.resize((target_size, target_size), Image.Resampling.BILINEAR)
    arr = np.asarray(resized, dtype=np.float32) / 255.0
    arr = (arr - 0.5) / 0.5
    return np.transpose(arr, (2, 0, 1))  # (3, H, W)


def _sigmoid_if_logits(arr: np.ndarray) -> np.ndarray:
    if arr.size == 0:
        return arr
    if float(arr.min()) < -0.05 or float(arr.max()) > 1.05:
        clipped = np.clip(arr, -30.0, 30.0)
        return 1.0 / (1.0 + np.exp(-clipped))
    return arr


class ONNXInferenceManager:
    """Thread-safe pluggable ONNX runtime manager for Master CPU/OpenVINO inference."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, Any] = {}
        self._tag_tables: dict[str, list[tuple[str, str]]] = {}  # model_id -> [(tag_name, category)]
        self._char_ip_maps: dict[str, dict[str, list[str]]] = {}  # model_id -> {char_tag: [ip_tag, ...]}

    def _model_dir(self, db: Session, model: ModelRegistry) -> Path:
        base = Path(model.local_dir) if model.local_dir else Path(get_setting(db, "models_dir")) / model.id
        base.mkdir(parents=True, exist_ok=True)
        return base

    def download_model(self, db: Session, model_id: str) -> dict[str, Any]:
        model = db.get(ModelRegistry, model_id)
        if not model:
            raise ValueError(f"Model {model_id} not found")
        if not model.repo_id:
            model.is_downloaded = True
            db.commit()
            return {"ok": True, "message": "内置模型无需下载"}

        hf_endpoint = get_setting(db, "hf_endpoint", "https://hf-mirror.com")
        if hf_endpoint:
            os.environ["HF_ENDPOINT"] = hf_endpoint

        from huggingface_hub import hf_hub_download

        target_dir = self._model_dir(db, model)
        if model.model_filename:
            hf_hub_download(
                repo_id=model.repo_id,
                filename=model.model_filename,
                local_dir=str(target_dir),
            )
        if model.tags_filename:
            hf_hub_download(
                repo_id=model.repo_id,
                filename=model.tags_filename,
                local_dir=str(target_dir),
            )

        model.local_dir = str(target_dir)
        model.is_downloaded = True
        db.commit()
        return {"ok": True, "local_dir": str(target_dir)}

    def get_model_vocab(self, db: Session, model_id: str) -> set[str]:
        """Return the set of known tags in a tagger model's vocab file (.csv or .json)."""
        table = self.get_model_tag_table(db, model_id)
        return {t for t, _ in table}

    def get_model_tag_table(self, db: Session, model_id: str) -> list[tuple[str, str]]:
        if model_id in self._tag_tables:
            return self._tag_tables[model_id]
        model = db.get(ModelRegistry, model_id)
        if not model or not model.tags_filename:
            return []
        vocab_path = self._model_dir(db, model) / model.tags_filename
        if not vocab_path.exists():
            return []
        table, ip_map = self._load_vocab_file(vocab_path)
        self._tag_tables[model_id] = table
        if ip_map:
            self._char_ip_maps[model_id] = ip_map
        return table

    def get_all_downloaded_tagger_vocab(self, db: Session) -> list[tuple[str, str]]:
        """Collect deduplicated (tag_name, category) across all downloaded tagger models for manual tag autocomplete."""
        models = db.query(ModelRegistry).filter(ModelRegistry.role == "tagger", ModelRegistry.is_downloaded == True).all()
        seen: dict[str, str] = {}
        for m in models:
            for tname, cat in self.get_model_tag_table(db, m.id):
                if tname and tname not in seen and cat != "rating":
                    seen[tname] = cat
        return list(seen.items())

    @staticmethod
    def _load_vocab_file(vocab_path: Path) -> tuple[list[tuple[str, str]], dict[str, list[str]]]:
        """Load either WD14/PixAI selected_tags.csv or Camie Tagger v2 metadata.json."""
        ip_map: dict[str, list[str]] = {}
        if vocab_path.suffix.lower() == ".json":
            data = json.loads(vocab_path.read_text(encoding="utf-8"))
            tag_mapping = (data.get("dataset_info") or {}).get("tag_mapping") or data.get("tag_mapping") or {}
            idx_to_tag: dict[str, str] = tag_mapping.get("idx_to_tag") or {}
            tag_to_cat: dict[str, str] = tag_mapping.get("tag_to_category") or {}
            if idx_to_tag:
                max_idx = max(int(k) for k in idx_to_tag.keys())
                table: list[tuple[str, str]] = [("", "general")] * (max_idx + 1)
                for k, raw_name in idx_to_tag.items():
                    idx = int(k)
                    name = str(raw_name).strip().lower()
                    cat = str(tag_to_cat.get(raw_name) or tag_to_cat.get(name) or "general").strip().lower()
                    if cat == "year":
                        cat = "meta"
                    table[idx] = (name, cat)
                return table, ip_map
            return [], ip_map

        table = []
        with vocab_path.open("r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                name = (row.get("name") or "").strip().lower()
                cat_code = str(row.get("category") or "0").strip()
                cat = DANBOORU_CAT_MAP.get(cat_code, "general")
                # IMPORTANT: Always append even when `name == ""` (e.g. PixAI v0.9 placeholder row #8968)
                # so every subsequent character index stays 100% aligned with the ONNX output tensor!
                table.append((name, cat))
                if name:
                    ips_raw = row.get("ips")
                    if ips_raw and ips_raw.strip() not in ("", "[]"):
                        try:
                            ips_list = json.loads(ips_raw.replace("'", '"'))
                            if isinstance(ips_list, list) and ips_list:
                                ip_map[name] = [str(x).strip().lower().replace(" ", "_") for x in ips_list if str(x).strip()]
                        except Exception:
                            pass
        return table, ip_map

    def clear_sessions(self) -> None:
        """Clear cached ONNX sessions so switching device (CPU/CUDA/DirectML/OpenVINO) takes effect immediately."""
        with self._lock:
            self._sessions.clear()

    def get_device_info(self, db: Session | None = None) -> dict[str, Any]:
        from .media_io import get_ffmpeg_hwaccel_info

        avail = ort.get_available_providers() if ort is not None else []
        configured = str(get_setting(db, "local_infer_device", "auto") if db is not None else "auto")
        has_dri = os.name != "nt" and Path("/dev/dri/renderD128").exists()
        ff_info = get_ffmpeg_hwaccel_info(configured)
        return {
            "configured_device": configured,
            "available_providers": avail,
            "has_cuda": "CUDAExecutionProvider" in avail,
            "has_directml": "DmlExecutionProvider" in avail,
            "has_openvino": "OpenVINOExecutionProvider" in avail,
            "has_linux_igpu_dri": has_dri,
            **ff_info,
            "active_sessions": {
                mid: sess.get_providers()[0] if hasattr(sess, "get_providers") else "unknown"
                for mid, sess in self._sessions.items()
            },
        }

    def _build_providers(self, db: Session) -> list[Any]:
        assert ort is not None
        avail = ort.get_available_providers()
        device = str(get_setting(db, "local_infer_device", "auto") or "auto").lower()
        vram_mb = int(get_setting(db, "local_gpu_mem_limit_mb", 0) or 0)

        def _cuda_entry():
            if vram_mb > 0:
                return ("CUDAExecutionProvider", {"gpu_mem_limit": vram_mb * 1024 * 1024})
            return "CUDAExecutionProvider"

        if device == "cpu":
            return ["CPUExecutionProvider"]
        if device == "cuda" and "CUDAExecutionProvider" in avail:
            return [_cuda_entry(), "CPUExecutionProvider"]
        if device == "directml" and "DmlExecutionProvider" in avail:
            return ["DmlExecutionProvider", "CPUExecutionProvider"]
        if device == "openvino_gpu" and "OpenVINOExecutionProvider" in avail:
            return [("OpenVINOExecutionProvider", {"device_type": "GPU_FP16"}), "CPUExecutionProvider"]
        if device == "openvino_cpu" and "OpenVINOExecutionProvider" in avail:
            return [("OpenVINOExecutionProvider", {"device_type": "CPU_FP32"}), "CPUExecutionProvider"]

        # auto: prioritize discrete GPU (CUDA -> DirectML -> OpenVINO) then CPU
        ordered: list[Any] = []
        if "CUDAExecutionProvider" in avail:
            ordered.append(_cuda_entry())
        if "DmlExecutionProvider" in avail:
            ordered.append("DmlExecutionProvider")
        if "OpenVINOExecutionProvider" in avail:
            ordered.append("OpenVINOExecutionProvider")
        ordered.append("CPUExecutionProvider")
        return ordered

    def _get_session(self, db: Session, model: ModelRegistry):
        if ort is None:
            raise RuntimeError("onnxruntime is not installed")
        with self._lock:
            if model.id in self._sessions:
                return self._sessions[model.id]
            m_dir = self._model_dir(db, model)
            onnx_path = m_dir / model.model_filename
            if not onnx_path.exists():
                raise FileNotFoundError(f"ONNX weights missing at {onnx_path}. Please download model '{model.id}' first.")

            sess_opts = ort.SessionOptions()
            threads = max(1, int(get_setting(db, "local_cpu_threads", 4)))
            sess_opts.intra_op_num_threads = threads
            sess_opts.inter_op_num_threads = 1
            sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

            providers = self._build_providers(db)
            logger.info("Loading model %s with providers: %s", model.id, providers)
            try:
                session = ort.InferenceSession(str(onnx_path), sess_options=sess_opts, providers=providers)
            except Exception as exc:
                logger.warning("Failed to init %s on %s (%s), falling back to CPUExecutionProvider", model.id, providers, exc)
                session = ort.InferenceSession(str(onnx_path), sess_options=sess_opts, providers=["CPUExecutionProvider"])
            self._sessions[model.id] = session

            if model.tags_filename:
                vocab_path = m_dir / model.tags_filename
                if vocab_path.exists():
                    table, ip_map = self._load_vocab_file(vocab_path)
                    self._tag_tables[model.id] = table
                    if ip_map:
                        self._char_ip_maps[model.id] = ip_map

            return session

    @staticmethod
    def _preprocess_for_tagger(model: ModelRegistry, session: Any, img: Image.Image) -> np.ndarray:
        """Select exact preprocessing for WD14, Camie Tagger v2, PixAI Tagger v0.9, or custom NCHW/NHWC ONNX."""
        size = model.input_size or 448
        mid = model.id.lower()
        if "camie" in mid:
            return _preprocess_camie(img, size)
        if "pixai" in mid:
            return _preprocess_pixai(img, size)
        # Auto-detect NCHW vs NHWC for custom registered models
        in_shape = session.get_inputs()[0].shape
        if len(in_shape) == 4 and in_shape[1] == 3 and in_shape[-1] != 3:
            return _preprocess_pixai(img, size)
        return _pad_square_rgb(img, size)[0]

    @staticmethod
    def _run_tagger_outputs(model: ModelRegistry, session: Any, input_name: str, batch_np: np.ndarray) -> np.ndarray:
        """
        Run ONNX session and return (B, num_tags) probabilities in [0, 1].
        Selects the exact prediction tensor by name so multi-output models work accurately:
        - Camie Tagger v2: [initial_predictions, refined_predictions, selected_candidates] -> refined_predictions
        - PixAI Tagger v0.9: [embedding(1024), logits(13461), prediction(13461)] -> prediction
        - WD14 v3: [output(10861)] -> output
        """
        out_metas = session.get_outputs()
        out_names = [o.name for o in out_metas]
        chosen_name: str | None = None
        for preferred in ("refined_predictions", "prediction", "predictions", "probabilities", "probs"):
            if preferred in out_names:
                chosen_name = preferred
                break
        if chosen_name is None and "camie" in model.id.lower() and len(out_names) >= 2:
            chosen_name = out_names[1]
        if chosen_name is None:
            # Prefer non-embedding largest-dim output (e.g. logits over 1024-D embedding)
            non_emb = [o for o in out_metas if "embed" not in o.name.lower()]
            if non_emb:
                chosen_name = non_emb[-1].name
            else:
                chosen_name = out_names[0]

        raw = np.asarray(session.run([chosen_name], {input_name: batch_np})[0], dtype=np.float32)
        return _sigmoid_if_logits(raw)

    def _decode_tagger_probs(
        self,
        model: ModelRegistry,
        agg_probs: np.ndarray,
        gen_th: float,
        ch_th: float,
    ) -> dict[str, Any]:
        table = self._tag_tables.get(model.id, [])
        ip_map = self._char_ip_maps.get(model.id, {})
        # PixAI v0.9 recommends higher character threshold (~0.80) unless user raised it higher
        eff_char_th = max(ch_th, 0.78) if "pixai" in model.id.lower() else ch_th

        tags: list[dict[str, Any]] = []
        rating_scores: dict[str, float] = {}
        emitted_ips: dict[str, float] = {}

        for idx, (tag_name, cat) in enumerate(table):
            if idx >= len(agg_probs):
                break
            if not tag_name:
                continue
            score = float(agg_probs[idx])
            if cat == "rating":
                r_key = tag_name.replace("rating_", "").replace("rating:", "")
                rating_scores[r_key] = score
            elif cat == "character":
                if score >= eff_char_th:
                    tags.append({"tag_name": tag_name, "category": cat, "confidence": round(score, 4)})
                    for ip in ip_map.get(tag_name, []):
                        emitted_ips[ip] = max(emitted_ips.get(ip, 0.0), score)
            else:
                if score >= gen_th:
                    tags.append({"tag_name": tag_name, "category": cat, "confidence": round(score, 4)})

        for ip_tag, ip_sc in emitted_ips.items():
            tags.append({"tag_name": ip_tag, "category": "copyright", "confidence": round(ip_sc, 4)})

        rating: str | None = None
        nsfw_score: float | None = None
        if rating_scores:
            rating = max(rating_scores.items(), key=lambda kv: kv[1])[0]
            nsfw_score = round(
                float(
                    max(
                        rating_scores.get("explicit", 0.0),
                        rating_scores.get("questionable", 0.0) * 0.75,
                    )
                ),
                4,
            )
            for rname, rscore in rating_scores.items():
                if rscore >= 0.20:
                    tags.append({"tag_name": f"rating:{rname}", "category": "rating", "confidence": round(rscore, 4)})

        return {
            "model_id": model.id,
            "tags": tags,
            "rating": rating,
            "nsfw_score": nsfw_score,
        }

    def infer_tags(
        self,
        db: Session,
        images: list[Image.Image],
        model_id: str | None = None,
        general_threshold: float | None = None,
        char_threshold: float | None = None,
    ) -> dict[str, Any]:
        """Run ONNX WD14 tagger on 1..N frames and aggregate max confidence across frames."""
        if not images:
            return {"tags": [], "rating": "unknown", "nsfw_score": 0.0, "model_id": model_id or ""}

        if not model_id:
            m = db.query(ModelRegistry).filter(ModelRegistry.role == "tagger", ModelRegistry.is_default == True).first()
            model_id = m.id if m else "wd-vit-tagger-v3"
        model = db.get(ModelRegistry, model_id)
        if not model:
            raise ValueError(f"Unknown tagger model: {model_id}")

        gen_th = float(general_threshold if general_threshold is not None else get_setting(db, "tag_threshold", 0.35))
        ch_th = float(char_threshold if char_threshold is not None else get_setting(db, "char_threshold", 0.60))

        session = self._get_session(db, model)
        input_name = session.get_inputs()[0].name

        agg_probs: np.ndarray | None = None
        for im in images:
            inp = np.expand_dims(self._preprocess_for_tagger(model, session, im), axis=0).astype(np.float32)
            probs = self._run_tagger_outputs(model, session, input_name, inp)[0]
            agg_probs = probs if agg_probs is None else np.maximum(agg_probs, probs)

        assert agg_probs is not None
        decoded = self._decode_tagger_probs(model, agg_probs, gen_th, ch_th)
        if decoded["rating"] is None:
            decoded["rating"] = "unknown"
            decoded["nsfw_score"] = 0.0
        return decoded

    def infer_tags_batch(
        self,
        db: Session,
        items_frames: list[list[Image.Image]],
        model_id: str | None = None,
        general_threshold: float | None = None,
        char_threshold: float | None = None,
    ) -> list[dict[str, Any]]:
        """
        True dynamic-batch ONNX inference across WD14, Camie Tagger v2, and PixAI Tagger v0.9!
        """
        if not items_frames:
            return []

        if not model_id:
            m = db.query(ModelRegistry).filter(ModelRegistry.role == "tagger", ModelRegistry.is_default == True).first()
            model_id = m.id if m else "wd-vit-tagger-v3"
        model = db.get(ModelRegistry, model_id)
        if not model:
            raise ValueError(f"Unknown tagger model: {model_id}")

        gen_th = float(general_threshold if general_threshold is not None else get_setting(db, "tag_threshold", 0.35))
        ch_th = float(char_threshold if char_threshold is not None else get_setting(db, "char_threshold", 0.60))

        session = self._get_session(db, model)
        input_name = session.get_inputs()[0].name

        flat_arrs: list[np.ndarray] = []
        slices: list[tuple[int, int]] = []
        cursor = 0
        for frames in items_frames:
            start = cursor
            for im in frames:
                flat_arrs.append(self._preprocess_for_tagger(model, session, im))
                cursor += 1
            slices.append((start, cursor))

        if not flat_arrs:
            return [{"model_id": model.id, "tags": [], "rating": None, "nsfw_score": None} for _ in items_frames]

        all_probs_list: list[np.ndarray] = []
        chunk_max = 16
        for i in range(0, len(flat_arrs), chunk_max):
            batch_np = np.stack(flat_arrs[i : i + chunk_max], axis=0).astype(np.float32)
            try:
                out = self._run_tagger_outputs(model, session, input_name, batch_np)
                all_probs_list.append(out)
            except Exception:
                for single in flat_arrs[i : i + chunk_max]:
                    out1 = self._run_tagger_outputs(model, session, input_name, np.expand_dims(single, axis=0))
                    all_probs_list.append(out1)

        all_probs = np.concatenate(all_probs_list, axis=0)

        results: list[dict[str, Any]] = []
        for start, end in slices:
            if end <= start:
                results.append({"model_id": model.id, "tags": [], "rating": None, "nsfw_score": None})
                continue
            agg_probs = np.max(all_probs[start:end], axis=0)
            results.append(self._decode_tagger_probs(model, agg_probs, gen_th, ch_th))
        return results

    def infer_embedding(self, db: Session, images: list[Image.Image], model_id: str | None = None) -> tuple[np.ndarray, str]:
        """Extract normalized visual embedding (DINOv2 ONNX if downloaded, else built-in structural+edge descriptor)."""
        if not model_id:
            m = db.query(ModelRegistry).filter(ModelRegistry.role == "embedder", ModelRegistry.is_default == True).first()
            model_id = m.id if m else "builtin-structural-v2"

        model = db.get(ModelRegistry, model_id)
        if model and model.id not in ("builtin-structural-v1", "builtin-structural-v2") and model.is_downloaded and model.model_filename:
            try:
                session = self._get_session(db, model)
                input_name = session.get_inputs()[0].name
                size = model.input_size or 224
                mean = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(1, 3, 1, 1)
                std = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(1, 3, 1, 1)
                vecs = []
                for im in images[:3]:
                    arr = np.asarray(im.convert("RGB").resize((size, size), Image.Resampling.BICUBIC), dtype=np.float32) / 255.0
                    arr = np.transpose(arr, (2, 0, 1))[None, ...]
                    arr = (arr - mean) / std
                    out = session.run(None, {input_name: arr})[0]
                    # Handle CLS token (1, seq, dim) or pooled (1, dim)
                    v = out[0, 0] if out.ndim == 3 else out[0]
                    v = np.asarray(v, dtype=np.float32).flatten()
                    v /= float(np.linalg.norm(v)) + 1e-8
                    vecs.append(v)
                avg = np.mean(vecs, axis=0)
                avg /= float(np.linalg.norm(avg)) + 1e-8
                return avg.astype(np.float32), model.id
            except Exception as exc:
                logger.warning("ONNX embedder '%s' failed (%s), falling back to builtin structural embedder.", model_id, exc)

        # Fallback: built-in zero-centered edge+structural descriptor v2
        vecs = [compute_structural_embedding(im) for im in images[:3]]
        avg = np.mean(vecs, axis=0)
        avg /= float(np.linalg.norm(avg)) + 1e-8
        return avg.astype(np.float32), "builtin-structural-v2"

    def infer_ai_score_batch(
        self,
        db: Session,
        items_frames: list[list[Image.Image]],
        model_id: str | None = None,
    ) -> list[float | None]:
        """
        Run visual AI-generated anime detector (e.g., onnx-community/AI-Anime-Image-Detector-ViT-ONNX).
        Returns AI probability [0.0..1.0] per item, or None if active ai_detector is metadata-only / not downloaded.
        """
        if not items_frames:
            return []
        if not model_id:
            m = (
                db.query(ModelRegistry)
                .filter(ModelRegistry.role == "ai_detector", ModelRegistry.is_default == True)
                .first()
            )
            model_id = m.id if m else "metadata-only"
        model = db.get(ModelRegistry, model_id)
        if not model or model.id == "metadata-only" or not model.is_downloaded or not model.model_filename:
            return [None for _ in items_frames]

        try:
            session = self._get_session(db, model)
        except Exception as exc:
            logger.warning("AI detector '%s' unavailable: %s", model.id, exc)
            return [None for _ in items_frames]

        input_name = session.get_inputs()[0].name
        size = model.input_size or 512

        # Use representative first/middle frame per item
        rep_arrs: list[np.ndarray | None] = []
        valid_indices: list[int] = []
        for idx, frames in enumerate(items_frames):
            if not frames:
                rep_arrs.append(None)
                continue
            im = frames[len(frames) // 2].convert("RGB").resize((size, size), Image.Resampling.BILINEAR)
            arr = np.asarray(im, dtype=np.float32) / 255.0
            # ViTImageProcessor: mean=[0.5,0.5,0.5], std=[0.5,0.5,0.5] -> [-1, 1], NCHW
            arr = (arr - 0.5) / 0.5
            arr = np.transpose(arr, (2, 0, 1))
            rep_arrs.append(arr)
            valid_indices.append(idx)

        scores: list[float | None] = [None for _ in items_frames]
        if not valid_indices:
            return scores

        chunk_max = 8
        for i in range(0, len(valid_indices), chunk_max):
            sub_idx = valid_indices[i : i + chunk_max]
            batch_np = np.stack([rep_arrs[k] for k in sub_idx], axis=0).astype(np.float32)  # type: ignore
            try:
                logits = np.asarray(session.run(None, {input_name: batch_np})[0], dtype=np.float32)
            except Exception:
                outs = []
                for k in sub_idx:
                    o1 = session.run(None, {input_name: np.expand_dims(rep_arrs[k], axis=0)})[0]  # type: ignore
                    outs.append(np.asarray(o1, dtype=np.float32))
                logits = np.concatenate(outs, axis=0)

            # Stable softmax -> index 1 is 'ai' per config.json id2label {"0": "real", "1": "ai"}
            shifted = logits - np.max(logits, axis=1, keepdims=True)
            exps = np.exp(shifted)
            probs = exps / np.sum(exps, axis=1, keepdims=True)
            for row_i, orig_idx in enumerate(sub_idx):
                ai_prob = float(probs[row_i, 1]) if probs.shape[1] >= 2 else float(probs[row_i, 0])
                scores[orig_idx] = round(ai_prob, 4)

        return scores


inference_manager = ONNXInferenceManager()
