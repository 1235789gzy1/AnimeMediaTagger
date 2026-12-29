from __future__ import annotations

import hashlib
import json
from pathlib import Path
from PIL import Image

try:
    import blake3 as _blake3
except ImportError:
    _blake3 = None


CHUNK_SIZE = 1024 * 1024  # 1 MiB


def compute_content_hash(file_path: str | Path) -> str:
    """Compute ultra-fast BLAKE3 content hash (falls back to SHA256 if blake3 unavailable)."""
    p = Path(file_path)
    if _blake3 is not None:
        h = _blake3.blake3()
        with p.open("rb") as f:
            while True:
                chunk = f.read(CHUNK_SIZE)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()

    h = hashlib.sha256()
    with p.open("rb") as f:
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def compute_bytes_hash(data: bytes) -> str:
    if _blake3 is not None:
        return _blake3.blake3(data).hexdigest()
    return hashlib.sha256(data).hexdigest()


def inspect_ai_metadata(file_path: str | Path) -> tuple[str, float, str | None]:
    """
    Layer 1 AI-generated image detection (zero compute, 100% precision when metadata present).
    Inspects PNG text chunks, EXIF UserComment, and XMP headers for SD WebUI / NovelAI / ComfyUI / Midjourney.
    Returns (ai_source, ai_score, summary_str).
    """
    p = Path(file_path)
    ext = p.suffix.lower()
    if ext not in {".png", ".jpg", ".jpeg", ".webp", ".avif"}:
        return "none", 0.0, None

    try:
        with Image.open(p) as img:
            info = img.info or {}

            # 1. Stable Diffusion WebUI / Forge / A1111
            params = info.get("parameters") or info.get("Parameters")
            if isinstance(params, str) and ("Steps:" in params or "Sampler:" in params or "CFG scale:" in params):
                return "metadata_sd", 1.0, params[:400]

            # 2. NovelAI
            software = str(info.get("Software", ""))
            source = str(info.get("Source", ""))
            comment = str(info.get("Comment", ""))
            if "NovelAI" in software or "NovelAI" in source or ("uc" in comment and "steps" in comment and "scale" in comment):
                summary = f"NovelAI {source} | {comment[:300]}".strip()
                return "metadata_nai", 1.0, summary[:400]

            # 3. ComfyUI
            prompt_raw = info.get("prompt")
            workflow_raw = info.get("workflow")
            if prompt_raw or workflow_raw:
                combined = str(prompt_raw or "") + str(workflow_raw or "")
                if any(k in combined for k in ("KSampler", "CLIPTextEncode", "CheckpointLoader", "class_type")):
                    return "metadata_comfy", 1.0, f"ComfyUI workflow detected ({len(combined)} chars)"

            # 4. InvokeAI / Dream / Midjourney text tags
            for key, val in info.items():
                if key in ("exif", "icc_profile", "xmp"):
                    continue
                val_str = str(val)
                low_k = key.lower()
                if low_k in ("sd-metadata", "invokeai_metadata", "dream"):
                    return "metadata_sd", 1.0, f"{key}: {val_str[:300]}"
                if "midjourney" in val_str.lower() or "stable diffusion" in val_str.lower():
                    return "metadata_other", 1.0, f"{key}: {val_str[:300]}"

            # 5. EXIF UserComment (JPEG / WebP from SD WebUI / ComfyUI)
            exif = img.getexif()
            if exif:
                for tag_id, val in exif.items():
                    if isinstance(val, bytes):
                        try:
                            text = val.decode("utf-8", errors="ignore")
                        except Exception:
                            text = ""
                    else:
                        text = str(val)
                    if "Steps:" in text and ("Sampler:" in text or "CFG scale:" in text):
                        return "metadata_sd", 1.0, text[:400]
                    if "NovelAI" in text:
                        return "metadata_nai", 1.0, text[:400]
                    if '"class_type"' in text and "KSampler" in text:
                        return "metadata_comfy", 1.0, text[:400]

            # 6. Raw XMP bytes check (lightweight)
            xmp = info.get("xmp")
            if isinstance(xmp, (bytes, str)):
                xmp_text = xmp.decode("utf-8", errors="ignore") if isinstance(xmp, bytes) else xmp
                if any(sig in xmp_text for sig in ("NovelAI", "Stable Diffusion", "ComfyUI", "Midjourney")):
                    return "metadata_xmp", 1.0, "XMP AI generator signature detected"

    except Exception:
        return "none", 0.0, None

    return "none", 0.0, None
