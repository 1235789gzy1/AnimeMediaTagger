from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import csv
import gc
import json
import os
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
from PIL import Image


def _prepare_windows_cuda_dlls() -> None:
    if os.name != "nt":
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


KNOWN_REPOS: dict[str, dict[str, Any]] = {
    "wd-vit-tagger-v3": {
        "repo_id": "SmilingWolf/wd-vit-tagger-v3",
        "model_file": "model.onnx",
        "tags_file": "selected_tags.csv",
        "input_size": 448,
    },
    "wd-swinv2-tagger-v3": {
        "repo_id": "SmilingWolf/wd-swinv2-tagger-v3",
        "model_file": "model.onnx",
        "tags_file": "selected_tags.csv",
        "input_size": 448,
    },
    "wd-eva02-large-tagger-v3": {
        "repo_id": "SmilingWolf/wd-eva02-large-tagger-v3",
        "model_file": "model.onnx",
        "tags_file": "selected_tags.csv",
        "input_size": 448,
    },
    "camie-tagger-v2": {
        "repo_id": "Camais03/camie-tagger-v2",
        "model_file": "camie-tagger-v2.onnx",
        "tags_file": "camie-tagger-v2-metadata.json",
        "input_size": 512,
    },
    "pixai-tagger-v0.9": {
        "repo_id": "deepghs/pixai-tagger-v0.9-onnx",
        "model_file": "model.onnx",
        "tags_file": "selected_tags.csv",
        "input_size": 448,
    },
    "ai-anime-detector-vit": {
        "repo_id": "onnx-community/AI-Anime-Image-Detector-ViT-ONNX",
        "model_file": "onnx/model.onnx",
        "tags_file": "",
        "input_size": 512,
        "role": "ai_detector",
    },
}

DANBOORU_CAT_MAP = {
    "0": "general",
    "4": "character",
    "3": "copyright",
    "1": "artist",
    "5": "meta",
    "9": "rating",
}


def compute_structural_embedding(img: Image.Image) -> np.ndarray:
    """Identical zero-centered 368-D edge+structure descriptor v2 as Master."""
    rgb = img.convert("RGB")
    gray = np.asarray(rgb.convert("L").resize((128, 128), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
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
    ang = (np.arctan2(gy, gx) + np.pi) % np.pi

    h, w = mag.shape
    gh, gw = h // 4, w // 4
    hog_list: list[float] = []
    for r in range(4):
        for c in range(4):
            m_cell = mag[r * gh : (r + 1) * gh, c * gw : (c + 1) * gw]
            a_cell = ang[r * gh : (r + 1) * gh, c * gw : (c + 1) * gw]
            hist, _ = np.histogram(a_cell, bins=8, range=(0.0, np.pi), weights=m_cell)
            hist = hist.astype(np.float32)
            hist = hist - hist.mean()
            hog_list.extend(hist.tolist())
    hog = np.asarray(hog_list, dtype=np.float32)
    hog = hog - hog.mean()
    hog = hog / (float(np.linalg.norm(hog)) + 1e-6)

    eh, ew = h // 12, w // 12
    edge_map = mag[: eh * 12, : ew * 12].reshape(12, eh, 12, ew).mean(axis=(1, 3)).flatten().astype(np.float32)
    edge_map = edge_map - edge_map.mean()
    edge_map = edge_map / (float(np.linalg.norm(edge_map)) + 1e-6)

    lum8 = np.asarray(rgb.convert("L").resize((8, 8), Image.Resampling.BILINEAR), dtype=np.float32).flatten()
    lum8 = lum8 - lum8.mean()
    lum8 = lum8 / (float(np.linalg.norm(lum8)) + 1e-6)

    arr4 = np.asarray(rgb.resize((4, 4), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    rg = (arr4[:, :, 0] - arr4[:, :, 1]).flatten()
    yb = (0.5 * (arr4[:, :, 0] + arr4[:, :, 1]) - arr4[:, :, 2]).flatten()
    chroma = np.concatenate([rg - rg.mean(), yb - yb.mean()]).astype(np.float32)
    chroma = chroma / (float(np.linalg.norm(chroma)) + 1e-6)

    vec = np.concatenate([hog * 1.15, edge_map * 1.35, lum8 * 0.55, chroma * 0.30])
    vec = vec / (float(np.linalg.norm(vec)) + 1e-8)
    return vec.astype(np.float32)


def _pad_square_bgr(img: Image.Image, target_size: int) -> np.ndarray:
    rgb = img.convert("RGB")
    w, h = rgb.size
    m = max(w, h)
    canvas = Image.new("RGB", (m, m), (255, 255, 255))
    canvas.paste(rgb, ((m - w) // 2, (m - h) // 2))
    resized = canvas.resize((target_size, target_size), Image.Resampling.BICUBIC)
    arr = np.asarray(resized, dtype=np.float32)[:, :, ::-1]
    return np.expand_dims(arr, axis=0)


class WorkerInferenceEngine:
    def __init__(
        self,
        models_dir: str | Path,
        device: str = "auto",
        gpu_mem_limit_mb: int = 0,
        hf_endpoint: str = "https://hf-mirror.com",
    ) -> None:
        self.models_dir = Path(models_dir)
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.device = device
        self.gpu_mem_limit_mb = gpu_mem_limit_mb
        if hf_endpoint:
            os.environ["HF_ENDPOINT"] = hf_endpoint
        self._sessions: dict[str, ort.InferenceSession] = {}
        self._tag_tables: dict[str, list[tuple[str, str]]] = {}
        self._ocr_engine: Any = None

    def select_providers(self) -> tuple[list[Any], str]:
        avail = ort.get_available_providers()
        if self.device == "cpu":
            return ["CPUExecutionProvider"], "cpu"

        if (self.device in ("auto", "cuda")) and "CUDAExecutionProvider" in avail:
            opts: dict[str, Any] = {}
            if self.gpu_mem_limit_mb > 0:
                opts["gpu_mem_limit"] = self.gpu_mem_limit_mb * 1024 * 1024
            return [("CUDAExecutionProvider", opts), "CPUExecutionProvider"], "cuda"

        if (self.device in ("auto", "directml")) and "DmlExecutionProvider" in avail:
            return ["DmlExecutionProvider", "CPUExecutionProvider"], "directml"

        return ["CPUExecutionProvider"], "cpu"

    def _ensure_model_files(self, model_id: str) -> tuple[Path, Path, int]:
        meta = KNOWN_REPOS.get(model_id)
        target_dir = self.models_dir / model_id
        target_dir.mkdir(parents=True, exist_ok=True)
        model_file = meta["model_file"] if meta else "model.onnx"
        tags_file = meta["tags_file"] if meta else "selected_tags.csv"
        input_size = int(meta["input_size"]) if meta else 448

        onnx_path = target_dir / model_file
        csv_path = (target_dir / tags_file) if tags_file else (target_dir / "_no_tags_")

        if (not onnx_path.exists() or (tags_file and not csv_path.exists())) and meta:
            from huggingface_hub import hf_hub_download

            print(f"[Worker] 正在下载模型 {model_id} ({meta['repo_id']})...")
            if not onnx_path.exists():
                hf_hub_download(repo_id=meta["repo_id"], filename=model_file, local_dir=str(target_dir))
            if tags_file and not csv_path.exists():
                hf_hub_download(repo_id=meta["repo_id"], filename=tags_file, local_dir=str(target_dir))

        if not onnx_path.exists():
            raise FileNotFoundError(f"找不到模型文件 {onnx_path}，请将自定义 ONNX 模型放入 {target_dir}")
        return onnx_path, csv_path, input_size

    def _load_session(self, model_id: str) -> tuple[ort.InferenceSession, list[tuple[str, str]], int]:
        if model_id in self._sessions:
            meta = KNOWN_REPOS.get(model_id)
            return self._sessions[model_id], self._tag_tables[model_id], int(meta["input_size"]) if meta else 448

        # Evict any other loaded GPU ONNX session (or OCR CUDA session) before loading a new model
        # so 6GB VRAM cards NEVER stack two models into shared RAM!
        if self._sessions or self._ocr_engine is not None:
            old_keys = list(self._sessions.keys()) + (["rapidocr"] if self._ocr_engine is not None else [])
            print(f"[Worker] 切换模型，先释放旧显存会话: {old_keys}")
            self._sessions.clear()
            self._ocr_engine = None
            gc.collect()

        onnx_path, csv_path, input_size = self._ensure_model_files(model_id)
        providers, dev_kind = self.select_providers()
        print(f"[Worker] 正在加载模型 {model_id} 到设备: {dev_kind} ({providers[0]})")
        sess = ort.InferenceSession(str(onnx_path), providers=providers)

        table: list[tuple[str, str]] = []
        if csv_path.exists() and csv_path.suffix.lower() == ".json":
            data = json.loads(csv_path.read_text(encoding="utf-8"))
            tm = (data.get("dataset_info") or {}).get("tag_mapping") or {}
            idx_to_tag = tm.get("idx_to_tag") or {}
            tag_to_cat = tm.get("tag_to_category") or {}
            if idx_to_tag:
                mx = max(int(k) for k in idx_to_tag.keys())
                table = [("", "general")] * (mx + 1)
                for k, rn in idx_to_tag.items():
                    cat = str(tag_to_cat.get(rn) or "general").strip().lower()
                    table[int(k)] = (str(rn).strip().lower(), "meta" if cat == "year" else cat)
        elif csv_path.exists():
            with csv_path.open("r", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    name = (row.get("name") or "").strip().lower()
                    cat = DANBOORU_CAT_MAP.get(str(row.get("category") or "0").strip(), "general")
                    # Always preserve placeholder rows (e.g. PixAI v0.9 row #8968) to keep indices aligned!
                    table.append((name, cat))

        self._sessions[model_id] = sess
        self._tag_tables[model_id] = table
        return sess, table, input_size

    def _preprocess_one(self, im: Image.Image, mid: str, input_size: int) -> np.ndarray:
        rgb = im.convert("RGB")
        if "camie" in mid:
            w, h = rgb.size
            ar = w / max(h, 1)
            nw, nh = (input_size, max(1, int(input_size / ar))) if ar > 1 else (max(1, int(input_size * ar)), input_size)
            canvas = Image.new("RGB", (input_size, input_size), (124, 116, 104))
            canvas.paste(rgb.resize((nw, nh), Image.Resampling.LANCZOS), ((input_size - nw) // 2, (input_size - nh) // 2))
            arr = (
                np.asarray(canvas, dtype=np.float32) / 255.0
                - np.array([0.485, 0.456, 0.406], dtype=np.float32)
            ) / np.array([0.229, 0.224, 0.225], dtype=np.float32)
            return np.transpose(arr, (2, 0, 1)).astype(np.float32)
        if "pixai" in mid:
            arr = (np.asarray(rgb.resize((input_size, input_size), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0 - 0.5) / 0.5
            return np.transpose(arr, (2, 0, 1)).astype(np.float32)
        return _pad_square_bgr(rgb, input_size)[0]

    def _decode_one_probs(
        self,
        agg_probs: np.ndarray,
        table: list[tuple[str, str]],
        model_id: str,
        gen_th: float,
        char_th: float,
        images: list[Image.Image],
    ) -> dict[str, Any]:
        eff_char_th = max(char_th, 0.78) if "pixai" in model_id.lower() else char_th
        tags: list[dict[str, Any]] = []
        rating_scores: dict[str, float] = {}
        for idx, (tag_name, cat) in enumerate(table):
            if idx >= len(agg_probs):
                break
            if not tag_name:
                continue
            score = float(agg_probs[idx])
            if cat == "rating":
                rating_scores[tag_name.replace("rating_", "").replace("rating:", "")] = score
            elif cat == "character":
                if score >= eff_char_th:
                    tags.append({"tag_name": tag_name, "category": cat, "confidence": round(score, 4)})
            elif score >= gen_th:
                tags.append({"tag_name": tag_name, "category": cat, "confidence": round(score, 4)})

        rating: str | None = None
        nsfw_score: float | None = None
        if rating_scores:
            rating = max(rating_scores.items(), key=lambda kv: kv[1])[0]
            nsfw_score = round(float(max(rating_scores.get("explicit", 0.0), rating_scores.get("questionable", 0.0) * 0.75)), 4)
            for rn, rs in rating_scores.items():
                if rs >= 0.20:
                    tags.append({"tag_name": f"rating:{rn}", "category": "rating", "confidence": round(rs, 4)})

        vecs = [compute_structural_embedding(im) for im in images[:3]]
        avg_vec = np.mean(vecs, axis=0)
        avg_vec /= float(np.linalg.norm(avg_vec)) + 1e-8

        return {
            "model_id": model_id,
            "tags": tags,
            "rating": rating,
            "nsfw_score": round(nsfw_score, 4) if nsfw_score is not None else None,
            "embedding": avg_vec.astype(np.float32).tolist(),
            "embedding_model": "builtin-structural-v2",
        }

    def infer_batch(
        self,
        batch_images: list[list[Image.Image]],
        model_id: str = "wd-vit-tagger-v3",
        gen_th: float = 0.35,
        char_th: float = 0.60,
        max_gpu_sub_batch: int = 4,
    ) -> list[dict[str, Any]]:
        """True GPU-batched inference: stacks all frames into one tensor and runs CUDA in big chunks."""
        if not batch_images:
            return []
        sess, table, input_size = self._load_session(model_id)
        input_name = sess.get_inputs()[0].name
        mid = model_id.lower()

        out_metas = sess.get_outputs()
        out_names = [o.name for o in out_metas]
        chosen_out: str | None = None
        for preferred in ("refined_predictions", "prediction", "predictions", "probabilities", "probs"):
            if preferred in out_names:
                chosen_out = preferred
                break
        if chosen_out is None and "camie" in mid and len(out_names) >= 2:
            chosen_out = out_names[1]
        if chosen_out is None:
            non_emb = [o for o in out_metas if "embed" not in o.name.lower()]
            chosen_out = non_emb[-1].name if non_emb else out_names[0]

        # Flatten all frames across tasks, preprocess in parallel on CPU threads
        flat_imgs: list[Image.Image] = []
        slices: list[tuple[int, int]] = []
        for imgs in batch_images:
            start = len(flat_imgs)
            flat_imgs.extend(imgs)
            slices.append((start, len(flat_imgs)))

        with ThreadPoolExecutor(max_workers=min(6, max(1, len(flat_imgs)))) as pool:
            pre_arrs = list(pool.map(lambda im: self._preprocess_one(im, mid, input_size), flat_imgs))

        # Run GPU inference in sub-batches (prevents VRAM OOM on 6GB cards while saturating CUDA cores!)
        prob_chunks: list[np.ndarray] = []
        for s_i in range(0, len(pre_arrs), max_gpu_sub_batch):
            batch_np = np.stack(pre_arrs[s_i : s_i + max_gpu_sub_batch], axis=0).astype(np.float32)
            raw = np.asarray(sess.run([chosen_out], {input_name: batch_np})[0], dtype=np.float32)
            if float(raw.min()) < -0.05 or float(raw.max()) > 1.05:
                probs = 1.0 / (1.0 + np.exp(-np.clip(raw, -30.0, 30.0)))
            else:
                probs = raw
            prob_chunks.append(probs)

        all_probs = np.concatenate(prob_chunks, axis=0)

        def _finish_one(idx_item: int) -> dict[str, Any]:
            st, ed = slices[idx_item]
            agg = np.max(all_probs[st:ed], axis=0)
            return self._decode_one_probs(agg, table, model_id, gen_th, char_th, batch_images[idx_item])

        with ThreadPoolExecutor(max_workers=min(6, max(1, len(batch_images)))) as pool:
            return list(pool.map(_finish_one, range(len(batch_images))))

    def infer_frames(
        self,
        images: list[Image.Image],
        model_id: str = "wd-vit-tagger-v3",
        gen_th: float = 0.35,
        char_th: float = 0.60,
    ) -> dict[str, Any]:
        return self.infer_batch([images], model_id=model_id, gen_th=gen_th, char_th=char_th)[0]

    def infer_ai_score_batch(
        self,
        batch_images: list[list[Image.Image]],
        model_id: str = "ai-anime-detector-vit",
        max_gpu_sub_batch: int = 4,
    ) -> list[float | None]:
        """Run visual AI-image detector (e.g. AI-Anime-Detector ViT) on GPU in sub-batches."""
        if not batch_images:
            return []
        sess, _table, input_size = self._load_session(model_id)
        input_name = sess.get_inputs()[0].name
        size = input_size or 512

        rep_arrs: list[np.ndarray | None] = []
        valid_indices: list[int] = []
        for idx, frames in enumerate(batch_images):
            if not frames:
                rep_arrs.append(None)
                continue
            im = frames[len(frames) // 2].convert("RGB").resize((size, size), Image.Resampling.BILINEAR)
            arr = np.asarray(im, dtype=np.float32) / 255.0
            arr = (arr - 0.5) / 0.5
            arr = np.transpose(arr, (2, 0, 1))
            rep_arrs.append(arr)
            valid_indices.append(idx)

        scores: list[float | None] = [None for _ in batch_images]
        if not valid_indices:
            return scores

        step = max(1, int(max_gpu_sub_batch))
        for i in range(0, len(valid_indices), step):
            sub_idx = valid_indices[i : i + step]
            batch_np = np.stack([rep_arrs[k] for k in sub_idx], axis=0).astype(np.float32)  # type: ignore
            logits = np.asarray(sess.run(None, {input_name: batch_np})[0], dtype=np.float32)
            shifted = logits - np.max(logits, axis=1, keepdims=True)
            exps = np.exp(shifted)
            probs = exps / np.sum(exps, axis=1, keepdims=True)
            for row_i, orig_idx in enumerate(sub_idx):
                ai_prob = float(probs[row_i, 1]) if probs.shape[1] >= 2 else float(probs[row_i, 0])
                scores[orig_idx] = round(ai_prob, 4)

        return scores

    def _get_ocr_engine(self) -> Any:
        if self._ocr_engine is not None:
            return self._ocr_engine
        from rapidocr_onnxruntime import RapidOCR

        # Free any loaded tagger/ViT GPU session first so RapidOCR gets clean, uncontested CUDA VRAM (~400MB)
        if self._sessions:
            print(f"[Worker] 切换至 OCR，先释放旧显存会话: {list(self._sessions.keys())}")
            self._sessions.clear()
            gc.collect()

        _, dev_kind = self.select_providers()
        use_cuda = dev_kind == "cuda"
        try:
            print(f"[Worker] 正在加载 RapidOCR 识字引擎 (cuda={use_cuda})...")
            self._ocr_engine = RapidOCR(det_use_cuda=use_cuda, cls_use_cuda=use_cuda, rec_use_cuda=use_cuda)
        except Exception as exc:
            print(f"[Worker] RapidOCR CUDA 初始化失败 ({exc})，自动回退 CPU 模式")
            self._ocr_engine = RapidOCR()
        return self._ocr_engine

    def infer_ocr_batch(self, batch_images: list[list[Image.Image]]) -> list[str]:
        """
        Run RapidOCR on GPU (CUDA) with fixed 512x512 letterbox canvas.
        Fixed input resolution prevents ONNX Runtime CUDA BFC arena from fragmenting
        across hundreds of dynamic meme aspect ratios and ballooning to 6GB VRAM!
        """
        if not batch_images:
            return []
        ocr = self._get_ocr_engine()
        texts: list[str] = []
        target = 512
        for frames in batch_images:
            if not frames:
                texts.append("")
                continue
            try:
                im = frames[len(frames) // 2].convert("RGB")
                w, h = im.size
                scale = min(target / max(1, w), target / max(1, h))
                nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
                resized = im.resize((nw, nh), Image.Resampling.BILINEAR)
                canvas = Image.new("RGB", (target, target), (255, 255, 255))
                canvas.paste(resized, (0, 0))
                arr = np.asarray(canvas, dtype=np.uint8)[:, :, ::-1]
                res, _ = ocr(arr)
                if not res:
                    texts.append("")
                else:
                    lines = [str(r[1]).strip() for r in res if len(r) >= 2 and str(r[1]).strip()]
                    texts.append(" ".join(lines)[:1000])
            except Exception:
                texts.append("")
        return texts
