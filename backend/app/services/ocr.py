from __future__ import annotations

import logging
import threading
from pathlib import Path

from PIL import Image

logger = logging.getLogger(__name__)


class OCREngine:
    """Lazy-loaded RapidOCR (ONNX PaddleOCR) for meme captions, dialogue, and screenshots."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engine = None
        self._init_error: str | None = None

    def _get_engine(self):
        with self._lock:
            if self._engine is not None:
                return self._engine
            try:
                from rapidocr_onnxruntime import RapidOCR

                self._engine = RapidOCR()
                self._init_error = None
                logger.info("RapidOCR (ONNX) initialized successfully.")
                return self._engine
            except Exception as exc:
                self._init_error = str(exc)
                logger.warning("RapidOCR unavailable: %s", exc)
                return None

    def extract_text(self, image_or_path: str | Path | Image.Image) -> str:
        engine = self._get_engine()
        if engine is None:
            return ""
        try:
            if isinstance(image_or_path, Image.Image):
                import numpy as np

                img = image_or_path.convert("RGB")
                # Cap max side at 1280 for fast, accurate meme OCR
                if max(img.size) > 1280:
                    img = img.copy()
                    img.thumbnail((1280, 1280), Image.Resampling.BILINEAR)
                arr = np.asarray(img)
                result, _ = engine(arr)
            else:
                result, _ = engine(str(image_or_path))
            if not result:
                return ""
            lines: list[str] = []
            for item in result:
                # RapidOCR returns [box, text, score]
                if len(item) >= 3:
                    txt = str(item[1]).strip()
                    score = float(item[2])
                    if txt and score >= 0.45:
                        lines.append(txt)
            return " ".join(lines).strip()
        except Exception as exc:
            logger.debug("OCR failed: %s", exc)
            return ""


ocr_engine = OCREngine()
