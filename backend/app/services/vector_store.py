from __future__ import annotations

import logging
import uuid
from typing import Any

import numpy as np
from sqlalchemy.orm import Session

from ..config import settings
from ..models import MediaContent

logger = logging.getLogger(__name__)

try:
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, PointStruct, VectorParams
except ImportError:
    QdrantClient = None  # type: ignore


def _hash_to_uuid(content_hash: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, content_hash))


class VectorStore:
    """
    Hybrid Vector Store:
    - Uses Qdrant when QDRANT_URL is configured and reachable (recommended on TrueNAS SCALE for 200k+ images).
    - Automatically falls back to local NumPy cosine similarity over MediaContent.embedding_blob for zero-setup Windows dev.
    """

    def __init__(self) -> None:
        self._client = None
        self._qdrant_ready = False
        self._dim: int | None = None
        if settings.qdrant_url and QdrantClient is not None:
            try:
                self._client = QdrantClient(url=settings.qdrant_url, timeout=5.0)
                self._client.get_collections()
                self._qdrant_ready = True
                logger.info("Connected to Qdrant at %s", settings.qdrant_url)
            except Exception as exc:
                logger.warning("Qdrant unavailable (%s); falling back to local NumPy vector search.", exc)
                self._client = None
                self._qdrant_ready = False

    @property
    def backend_name(self) -> str:
        return "qdrant" if self._qdrant_ready else "local_numpy"

    def _ensure_collection(self, dim: int) -> None:
        if not self._qdrant_ready or self._client is None:
            return
        if self._dim == dim:
            return
        col = settings.qdrant_collection
        names = [c.name for c in self._client.get_collections().collections]
        if col not in names:
            self._client.create_collection(
                collection_name=col,
                vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
            )
        self._dim = dim

    def upsert(self, db: Session, content_hash: str, vector: np.ndarray, model_id: str) -> None:
        vec = np.asarray(vector, dtype=np.float32).flatten()
        norm = float(np.linalg.norm(vec))
        if norm > 1e-8:
            vec = vec / norm

        # Always store compact float32 blob in DB as portable backup / fallback
        mc = db.get(MediaContent, content_hash)
        if mc is not None:
            mc.embedding_blob = vec.tobytes()
            mc.embedding_dim = int(vec.shape[0])
            mc.embedding_model = model_id

        if self._qdrant_ready and self._client is not None:
            try:
                self._ensure_collection(int(vec.shape[0]))
                self._client.upsert(
                    collection_name=settings.qdrant_collection,
                    points=[
                        PointStruct(
                            id=_hash_to_uuid(content_hash),
                            vector=vec.tolist(),
                            payload={"content_hash": content_hash, "model_id": model_id},
                        )
                    ],
                )
            except Exception as exc:
                logger.warning("Qdrant upsert failed for %s: %s", content_hash, exc)

    def delete(self, content_hashes: list[str]) -> None:
        if not content_hashes or not self._qdrant_ready or self._client is None:
            return
        try:
            self._client.delete(
                collection_name=settings.qdrant_collection,
                points_selector=[_hash_to_uuid(h) for h in content_hashes],
            )
        except Exception as exc:
            logger.warning("Qdrant delete failed: %s", exc)

    def search_similar(
        self,
        db: Session,
        query_vector: np.ndarray,
        top_k: int = 40,
        min_score: float = 0.5,
        model_id: str | None = None,
    ) -> list[tuple[str, float]]:
        vec = np.asarray(query_vector, dtype=np.float32).flatten()
        norm = float(np.linalg.norm(vec))
        if norm > 1e-8:
            vec = vec / norm

        if self._qdrant_ready and self._client is not None:
            try:
                self._ensure_collection(int(vec.shape[0]))
                hits = self._client.search(
                    collection_name=settings.qdrant_collection,
                    query_vector=vec.tolist(),
                    limit=top_k,
                    score_threshold=min_score,
                )
                return [
                    (str(h.payload.get("content_hash", "")), float(h.score))
                    for h in hits
                    if h.payload and h.payload.get("content_hash")
                ]
            except Exception as exc:
                logger.warning("Qdrant search failed, falling back to NumPy: %s", exc)

        # Fallback: vectorized NumPy cosine similarity
        q = db.query(MediaContent.content_hash, MediaContent.embedding_blob, MediaContent.embedding_dim).filter(
            MediaContent.embedding_blob.is_not(None),
            MediaContent.embedding_dim == int(vec.shape[0]),
        )
        if model_id:
            q = q.filter(MediaContent.embedding_model == model_id)
        rows = q.all()
        if not rows:
            return []

        hashes = [r[0] for r in rows]
        mat = np.vstack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
        scores = mat @ vec
        order = np.argsort(-scores)[:top_k]
        out: list[tuple[str, float]] = []
        for idx in order:
            sc = float(scores[idx])
            if sc >= min_score:
                out.append((hashes[int(idx)], sc))
        return out


vector_store = VectorStore()
