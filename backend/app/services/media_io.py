from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

_FFMPEG_HWACCELS_CACHE: set[str] | None = None
_FFMPEG_ENCODERS_CACHE: set[str] | None = None
_LAST_FFMPEG_HWACCEL: str = ""
_LAST_FFMPEG_ENCODER: str = ""

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif", ".avif"}
ANIMATED_EXTS = {".gif", ".apng"}
VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v", ".wmv", ".flv"}
SUPPORTED_MEDIA_EXTS = IMAGE_EXTS | ANIMATED_EXTS | VIDEO_EXTS
TEMP_IGNORE_SUFFIXES = (".part", ".tmp", ".crdownload", ".download", ".partial", ".!qb")


def classify_media_type(file_path: str | Path) -> str | None:
    p = Path(file_path)
    name_low = p.name.lower()
    if any(name_low.endswith(suf) for suf in TEMP_IGNORE_SUFFIXES) or name_low.startswith("~$"):
        return None
    ext = p.suffix.lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in ANIMATED_EXTS:
        return "gif"
    if ext in IMAGE_EXTS:
        return "image"
    return None


def compute_dhash(img: Image.Image, hash_size: int = 8) -> str:
    """Compute 64-bit difference hash (dHash) hex string."""
    gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    arr = np.asarray(gray, dtype=np.int16)
    diff = arr[:, 1:] > arr[:, :-1]
    bits = "".join("1" if b else "0" for b in diff.flatten())
    return f"{int(bits, 2):016x}"


def _thumb_rel_path(content_hash: str) -> str:
    return f"thumbs/{content_hash[:2]}/{content_hash[2:4]}/{content_hash}.webp"


def _has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _has_vaapi() -> bool:
    return os.name != "nt" and Path("/dev/dri/renderD128").exists()


def _has_linux_nvidia() -> bool:
    return os.name != "nt" and (Path("/dev/nvidia0").exists() or shutil.which("nvidia-smi") is not None)


def get_ffmpeg_hwaccels() -> set[str]:
    """Probe and cache available FFmpeg hardware acceleration methods."""
    global _FFMPEG_HWACCELS_CACHE
    if _FFMPEG_HWACCELS_CACHE is not None:
        return _FFMPEG_HWACCELS_CACHE
    if not _has_ffmpeg():
        _FFMPEG_HWACCELS_CACHE = set()
        return _FFMPEG_HWACCELS_CACHE
    try:
        res = subprocess.run(["ffmpeg", "-hide_banner", "-hwaccels"], capture_output=True, text=True, timeout=8)
        methods: set[str] = set()
        for line in (res.stdout or "").splitlines():
            s = line.strip().lower()
            if s and not s.startswith("hardware acceleration") and " " not in s:
                methods.add(s)
        _FFMPEG_HWACCELS_CACHE = methods
    except Exception:
        _FFMPEG_HWACCELS_CACHE = set()
    return _FFMPEG_HWACCELS_CACHE


def resolve_ffmpeg_hwaccel_candidates(infer_device: str = "auto") -> list[tuple[str, list[str]]]:
    """
    Map the user's `local_infer_device` setting to ordered FFmpeg hwaccel candidates.
    Always ends with CPU software decode as a safe fallback for unsupported codecs.
    """
    dev = (infer_device or "auto").strip().lower()
    avail = get_ffmpeg_hwaccels()
    cands: list[tuple[str, list[str]]] = []

    def _add(name: str, extra: list[str] | None = None) -> None:
        if name not in avail:
            return
        if any(c[0] == name for c in cands):
            return
        args = ["-hwaccel", name]
        if extra:
            args.extend(extra)
        cands.append((name, args))

    vaapi_extra = ["-hwaccel_device", "/dev/dri/renderD128"]

    if dev in ("cpu", "openvino_cpu"):
        return [("cpu", [])]

    if dev == "cuda":
        _add("cuda")
        if os.name == "nt":
            _add("d3d11va")
        elif _has_vaapi():
            _add("vaapi", vaapi_extra)
    elif dev == "directml":
        if os.name == "nt":
            _add("d3d11va")
            _add("dxva2")
            _add("qsv")
        else:
            if _has_vaapi():
                _add("vaapi", vaapi_extra)
            _add("qsv")
    elif dev == "openvino_gpu":
        if os.name == "nt":
            _add("qsv")
            _add("d3d11va")
        else:
            if _has_vaapi():
                _add("vaapi", vaapi_extra)
                _add("qsv")
    else:  # "auto"
        if os.name == "nt":
            _add("cuda")
            _add("d3d11va")
            _add("qsv")
        else:
            if _has_linux_nvidia():
                _add("cuda")
            if _has_vaapi():
                _add("vaapi", vaapi_extra)
                _add("qsv")

    cands.append(("cpu", []))
    return cands


def get_ffmpeg_h264_encoders() -> set[str]:
    """Probe and cache available FFmpeg H.264 encoders (nvenc / qsv / amf / vaapi / libx264)."""
    global _FFMPEG_ENCODERS_CACHE
    if _FFMPEG_ENCODERS_CACHE is not None:
        return _FFMPEG_ENCODERS_CACHE
    if not _has_ffmpeg():
        _FFMPEG_ENCODERS_CACHE = set()
        return _FFMPEG_ENCODERS_CACHE
    wanted = {"h264_nvenc", "h264_qsv", "h264_amf", "h264_vaapi", "libx264"}
    found: set[str] = set()
    try:
        res = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=8)
        for line in (res.stdout or "").splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1] in wanted:
                found.add(parts[1])
    except Exception:
        pass
    _FFMPEG_ENCODERS_CACHE = found
    return found


def build_video_transcode_commands(
    file_path: str | Path,
    max_height: int = 1080,
    fps: int = 30,
    start_sec: float = 0.0,
    infer_device: str = "auto",
    cpu_threads: int = 4,
) -> list[tuple[str, list[str]]]:
    """
    Build ordered (encoder_name, ffmpeg_cmd) candidates for real-time fragmented-MP4
    preview streaming, following `local_infer_device` with automatic fallback to `libx264`.
    """
    dev = (infer_device or "auto").strip().lower()
    encs = get_ffmpeg_h264_encoders()
    hwaccels = get_ffmpeg_hwaccels()
    max_h = max(360, min(2160, int(max_height)))
    fps_val = max(15, min(60, int(fps)))
    bitrate_m = "6M" if max_h >= 1080 else "3M"
    maxrate_m = "9M" if max_h >= 1080 else "4.5M"
    bufsize_m = "12M" if max_h >= 1080 else "6M"

    # Preserve aspect ratio, never upscale, guarantee even width & height
    scale_vf = (
        f"scale='if(gt(ih,{max_h}),-2,iw)':'if(gt(ih,{max_h}),{max_h},ih)',"
        f"pad='ceil(iw/2)*2':'ceil(ih/2)*2'"
    )
    seek_args = ["-ss", f"{start_sec:.3f}"] if start_sec > 0.05 else []
    tail_args = [
        "-r", str(fps_val),
        "-g", str(fps_val * 2),
        "-c:a", "aac",
        "-b:a", "128k",
        "-ac", "2",
        "-movflags", "frag_keyframe+empty_moov+default_base_moof",
        "-f", "mp4",
        "pipe:1",
    ]

    def _nvenc_cmd() -> list[str]:
        hw = ["-hwaccel", "cuda"] if "cuda" in hwaccels else []
        return [
            "ffmpeg", "-hide_banner", "-v", "error",
            *hw, *seek_args, "-i", str(file_path),
            "-vf", f"{scale_vf},format=yuv420p",
            "-c:v", "h264_nvenc", "-preset", "p3", "-tune", "ll",
            "-rc", "vbr", "-cq", "23", "-b:v", bitrate_m, "-maxrate", maxrate_m, "-bufsize", bufsize_m,
            *tail_args,
        ]

    def _vaapi_cmd() -> list[str]:
        return [
            "ffmpeg", "-hide_banner", "-v", "error",
            "-vaapi_device", "/dev/dri/renderD128",
            *seek_args, "-i", str(file_path),
            "-vf", f"{scale_vf},format=nv12,hwupload",
            "-c:v", "h264_vaapi", "-qp", "23", "-b:v", bitrate_m, "-maxrate", maxrate_m,
            *tail_args,
        ]

    def _qsv_cmd() -> list[str]:
        hw = ["-hwaccel", "qsv"] if "qsv" in hwaccels else []
        return [
            "ffmpeg", "-hide_banner", "-v", "error",
            *hw, *seek_args, "-i", str(file_path),
            "-vf", f"{scale_vf},format=nv12",
            "-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "23",
            "-b:v", bitrate_m, "-maxrate", maxrate_m,
            *tail_args,
        ]

    def _amf_cmd() -> list[str]:
        hw = ["-hwaccel", "d3d11va"] if "d3d11va" in hwaccels else []
        return [
            "ffmpeg", "-hide_banner", "-v", "error",
            *hw, *seek_args, "-i", str(file_path),
            "-vf", f"{scale_vf},format=yuv420p",
            "-c:v", "h264_amf", "-quality", "speed",
            "-b:v", bitrate_m, "-maxrate", maxrate_m,
            *tail_args,
        ]

    def _x264_cmd() -> list[str]:
        thr = ["-threads", str(max(1, cpu_threads))] if cpu_threads > 0 else []
        return [
            "ffmpeg", "-hide_banner", "-v", "error",
            *thr, *seek_args, "-i", str(file_path),
            "-vf", f"{scale_vf},format=yuv420p",
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
            "-crf", "23", "-maxrate", maxrate_m, "-bufsize", bufsize_m,
            *tail_args,
        ]

    cands: list[tuple[str, list[str]]] = []

    def _add(name: str, builder) -> None:
        if name not in encs:
            return
        if any(c[0] == name for c in cands):
            return
        cands.append((name, builder()))

    if dev in ("cpu", "openvino_cpu"):
        _add("libx264", _x264_cmd)
        return cands

    if dev == "cuda":
        _add("h264_nvenc", _nvenc_cmd)
    elif dev == "directml":
        if os.name == "nt":
            _add("h264_nvenc", _nvenc_cmd)
            _add("h264_qsv", _qsv_cmd)
            _add("h264_amf", _amf_cmd)
        elif _has_vaapi():
            _add("h264_vaapi", _vaapi_cmd)
            _add("h264_qsv", _qsv_cmd)
    elif dev == "openvino_gpu":
        if os.name == "nt":
            _add("h264_qsv", _qsv_cmd)
        elif _has_vaapi():
            _add("h264_vaapi", _vaapi_cmd)
            _add("h264_qsv", _qsv_cmd)
    else:  # auto
        if os.name == "nt":
            _add("h264_nvenc", _nvenc_cmd)
            _add("h264_qsv", _qsv_cmd)
            _add("h264_amf", _amf_cmd)
        else:
            if _has_linux_nvidia():
                _add("h264_nvenc", _nvenc_cmd)
            if _has_vaapi():
                _add("h264_vaapi", _vaapi_cmd)
                _add("h264_qsv", _qsv_cmd)

    _add("libx264", _x264_cmd)
    return cands


def set_last_ffmpeg_encoder(name: str) -> None:
    global _LAST_FFMPEG_ENCODER
    _LAST_FFMPEG_ENCODER = name


def get_ffmpeg_hwaccel_info(infer_device: str = "auto") -> dict[str, Any]:
    cands = resolve_ffmpeg_hwaccel_candidates(infer_device)
    return {
        "ffmpeg_available": _has_ffmpeg(),
        "ffmpeg_hwaccels": sorted(get_ffmpeg_hwaccels()),
        "ffmpeg_hwaccel_plan": [name for name, _ in cands],
        "ffmpeg_hwaccel_primary": cands[0][0] if cands else "cpu",
        "ffmpeg_last_used": _LAST_FFMPEG_HWACCEL,
        "ffmpeg_h264_encoders": sorted(get_ffmpeg_h264_encoders()),
        "ffmpeg_last_encoder": _LAST_FFMPEG_ENCODER,
    }


def probe_video(file_path: str | Path) -> dict[str, Any]:
    """Use ffprobe to validate video integrity and extract width, height, duration."""
    if not _has_ffmpeg():
        return {"ok": False, "error": "ffmpeg/ffprobe not installed"}
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,nb_frames,duration:format=duration",
        "-of",
        "json",
        str(file_path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        if res.returncode != 0:
            return {"ok": False, "error": res.stderr.strip() or "ffprobe failed"}
        data = json.loads(res.stdout or "{}")
        streams = data.get("streams") or []
        if not streams:
            return {"ok": False, "error": "no video stream"}
        st = streams[0]
        width = int(st.get("width") or 0)
        height = int(st.get("height") or 0)
        dur = float(st.get("duration") or data.get("format", {}).get("duration") or 0.0)
        if width <= 0 or height <= 0:
            return {"ok": False, "error": "invalid video dimensions"}
        return {"ok": True, "width": width, "height": height, "duration": dur}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _run_ffmpeg_extract(
    file_path: str | Path,
    out_pattern: str,
    hw_args: list[str],
    fps_expr: str,
    count: int,
    nokey_only: bool = False,
    cpu_threads: int = 0,
) -> bool:
    cmd = ["ffmpeg", "-hide_banner", "-v", "error", "-y"]
    if hw_args:
        cmd.extend(hw_args)
    elif cpu_threads > 0:
        cmd.extend(["-threads", str(cpu_threads)])
    if nokey_only:
        cmd.extend(["-skip_frame", "nokey"])
    cmd.extend(
        [
            "-i",
            str(file_path),
            "-vf",
            f"fps={fps_expr},scale='min(640,iw)':-2",
        ]
    )
    if nokey_only:
        cmd.extend(["-vsync", "vfr"])
    cmd.extend(
        [
            "-frames:v",
            str(count),
            "-q:v",
            "3",
            out_pattern,
        ]
    )
    res = subprocess.run(cmd, capture_output=True, timeout=60)
    return res.returncode == 0


def extract_video_frames(
    file_path: str | Path,
    max_frames: int = 10,
    duration: float = 0.0,
    infer_device: str = "auto",
    cpu_threads: int = 0,
) -> list[Image.Image]:
    """
    Extract evenly spaced keyframes from a video, honoring `local_infer_device` for GPU/iGPU
    hardware decoding (CUDA / D3D11VA / QSV / VA-API) with single-process `-skip_frame nokey`
    fast keyframe decoding (~10x faster on long MMD videos) and automatic CPU fallback.
    """
    global _LAST_FFMPEG_HWACCEL
    if not _has_ffmpeg():
        return []

    if duration <= 0:
        info = probe_video(file_path)
        if not info.get("ok"):
            return []
        duration = float(info.get("duration") or 0.0)

    count = max(1, min(max_frames, int(max(3, min(max_frames, duration / 2.0))) if duration > 0 else 4))
    fps_expr = f"{count / max(duration, 1.0):.4f}" if duration > 1.0 else "1"
    candidates = resolve_ffmpeg_hwaccel_candidates(infer_device)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        # 1. Fast path for videos > 3s: single FFmpeg process with GPU/iGPU hwaccel + `-skip_frame nokey`
        # Decodes ONLY I-frames with 1 single hardware context (~0.8s for 30s 1080p vs 10s+ full decode).
        if duration > 3.0:
            out_nokey = str(tmp_path / "key_%03d.jpg")
            for name, hw_args in candidates:
                for old in tmp_path.glob("key_*.jpg"):
                    old.unlink(missing_ok=True)
                ok = _run_ffmpeg_extract(
                    file_path,
                    out_nokey,
                    hw_args,
                    fps_expr,
                    count,
                    nokey_only=True,
                    cpu_threads=cpu_threads,
                )
                extracted = sorted(tmp_path.glob("key_*.jpg"))
                if ok and len(extracted) >= min(2, count):
                    _LAST_FFMPEG_HWACCEL = name
                    frames: list[Image.Image] = []
                    for fp in extracted:
                        try:
                            with Image.open(fp) as im:
                                frames.append(im.convert("RGB"))
                        except Exception:
                            continue
                    if frames:
                        return frames

        # 2. Short videos (<= 3s) or sparse-keyframe fallback: single-pass full decode with hwaccel
        out_pattern = str(tmp_path / "pass_%03d.jpg")
        for name, hw_args in candidates:
            for old in tmp_path.glob("pass_*.jpg"):
                old.unlink(missing_ok=True)
            ok = _run_ffmpeg_extract(
                file_path,
                out_pattern,
                hw_args,
                fps_expr,
                count,
                nokey_only=False,
                cpu_threads=cpu_threads,
            )
            extracted = sorted(tmp_path.glob("pass_*.jpg"))
            if ok and extracted:
                _LAST_FFMPEG_HWACCEL = name
                frames = []
                for fp in extracted:
                    try:
                        with Image.open(fp) as im:
                            frames.append(im.convert("RGB"))
                    except Exception:
                        continue
                if frames:
                    return frames
        return []


def extract_media_frames(
    file_path: str | Path,
    media_type: str,
    max_frames: int = 10,
    infer_device: str = "auto",
    cpu_threads: int = 0,
) -> list[Image.Image]:
    """Return 1 RGB image for static images, or up to max_frames sampled frames for GIF/WebP/Video."""
    p = Path(file_path)
    if media_type == "video":
        return extract_video_frames(
            p,
            max_frames=max_frames,
            infer_device=infer_device,
            cpu_threads=cpu_threads,
        )

    with Image.open(p) as img:
        n_frames = getattr(img, "n_frames", 1)
        if n_frames <= 1:
            fixed = ImageOps.exif_transpose(img)
            return [fixed.convert("RGB")]
        indices = np.linspace(0, n_frames - 1, min(n_frames, max_frames), dtype=int)
        frames: list[Image.Image] = []
        for idx in sorted(set(indices.tolist())):
            img.seek(idx)
            frames.append(img.convert("RGB"))
        return frames


def generate_thumbnail_and_probe(
    file_path: str | Path,
    content_hash: str,
    media_type: str,
    cache_dir: str | Path,
    thumb_max_size: int = 512,
    infer_device: str = "auto",
    cpu_threads: int = 0,
) -> dict[str, Any]:
    """
    Validate file completeness, extract dimensions/duration/pHash, and save a lightweight WebP thumbnail.
    Returns dict with ok=True/False, width, height, duration_sec, frame_count, phash, thumb_rel_path, error.
    """
    p = Path(file_path)
    rel = _thumb_rel_path(content_hash)
    abs_thumb = Path(cache_dir) / rel
    abs_thumb.parent.mkdir(parents=True, exist_ok=True)

    if media_type == "video":
        info = probe_video(p)
        if not info.get("ok"):
            return {"ok": False, "incomplete": True, "error": info.get("error", "incomplete video")}
        frames = extract_video_frames(
            p,
            max_frames=3,
            duration=float(info.get("duration") or 0.0),
            infer_device=infer_device,
            cpu_threads=cpu_threads,
        )
        if not frames:
            return {"ok": False, "incomplete": True, "error": "unable to decode video frames"}
        rep = frames[len(frames) // 2]
        phash = compute_dhash(rep)
        thumb = rep.copy()
        thumb.thumbnail((thumb_max_size, thumb_max_size), Image.Resampling.BILINEAR)
        thumb.save(abs_thumb, "WEBP", quality=80, method=1)
        return {
            "ok": True,
            "width": info["width"],
            "height": info["height"],
            "duration_sec": info["duration"],
            "frame_count": len(frames),
            "phash": phash,
            "thumb_rel_path": rel,
        }

    # Image or animated GIF/WebP
    try:
        with Image.open(p) as img:
            width, height = img.size
            n_frames = getattr(img, "n_frames", 1)
            actual_type = "gif" if n_frames > 1 else media_type
            # Speed up huge JPEG decoding via libjpeg draft mode when generating thumbnails
            if img.format == "JPEG" and max(width, height) > thumb_max_size * 2:
                try:
                    img.draft("RGB", (thumb_max_size * 2, thumb_max_size * 2))
                except Exception:
                    pass
            img.load()  # Verifies file isn't truncated mid-transfer!
            fixed = ImageOps.exif_transpose(img)
            # Re-check orientation-swapped dimensions if exif transpose rotated 90/270 deg
            if fixed.size[0] != fixed.size[1] and (width > height) != (fixed.size[0] > fixed.size[1]):
                width, height = height, width
            rgb = fixed.convert("RGB")
            phash = compute_dhash(rgb)
            thumb = rgb.copy()
            thumb.thumbnail((thumb_max_size, thumb_max_size), Image.Resampling.BILINEAR)
            thumb.save(abs_thumb, "WEBP", quality=80, method=1)
            return {
                "ok": True,
                "media_type": actual_type,
                "width": width,
                "height": height,
                "duration_sec": 0.0,
                "frame_count": n_frames,
                "phash": phash,
                "thumb_rel_path": rel,
            }
    except Exception as exc:
        return {"ok": False, "incomplete": True, "error": str(exc)}
