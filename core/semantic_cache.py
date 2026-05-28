"""
Semantic Query Cache
====================
Caches SQL pipeline results using vector-similarity search.
Identical or near-identical questions are served instantly from cache,
skipping SQL generation, execution, and interpretation entirely.

Uses the existing Qdrant local-disk client and nomic-embed-text embeddings
— no new service connections required.
"""
import json, uuid, os, logging
from typing import Optional

from qdrant_client.models import Distance, VectorParams, PointStruct

logger = logging.getLogger(__name__)

CACHE_COLLECTION = "query_cache"
DEFAULT_THRESHOLD = float(os.getenv("CACHE_SIMILARITY_THRESHOLD", "0.93"))
MAX_CACHE_SIZE    = int(os.getenv("MAX_CACHE_SIZE", "500"))

# Keys excluded when serialising state to cache (non-JSON-serialisable)
_EXCLUDED_KEYS = {"_dataframe"}


class SemanticCache:
    """
    Vector-similarity cache for the SQL agent pipeline.

    Stores question embeddings + full pipeline state JSON in a dedicated
    Qdrant collection.  On lookup, cosine similarity is used; if the
    best match exceeds DEFAULT_THRESHOLD the cached state is returned
    directly, enriched with cache metadata.
    """

    def __init__(self, qdrant_client, embeddings, embedding_dim: int = 768):
        """
        Args:
            qdrant_client:  Active QdrantClient (reuse from QdrantStore).
            embeddings:     OllamaEmbeddings instance (reuse from QdrantStore).
            embedding_dim:  Vector dimension — must match the embeddings model.
        """
        self.client        = qdrant_client
        self.embeddings    = embeddings
        self.embedding_dim = embedding_dim
        self._init_collection()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def _init_collection(self):
        existing = {c.name for c in self.client.get_collections().collections}
        if CACHE_COLLECTION not in existing:
            self.client.create_collection(
                collection_name=CACHE_COLLECTION,
                vectors_config=VectorParams(
                    size=self.embedding_dim,
                    distance=Distance.COSINE,
                ),
            )
            logger.info(f"SemanticCache: created collection '{CACHE_COLLECTION}'")

    # ------------------------------------------------------------------
    # Core operations
    # ------------------------------------------------------------------

    def get(self, question: str, threshold: float = DEFAULT_THRESHOLD) -> Optional[dict]:
        """
        Return a cached pipeline state if a sufficiently similar question
        was answered before.

        Args:
            question:  Incoming natural-language question.
            threshold: Cosine-similarity threshold (0–1).  Default 0.93.

        Returns:
            dict with full cached state + cache_hit / cache_score fields,
            or None on cache miss.
        """
        try:
            qv = self.embeddings.embed_text(question)
            results = self.client.query_points(
                collection_name=CACHE_COLLECTION,
                query=qv,
                limit=1,
                score_threshold=threshold,
            ).points
            if results:
                hit = results[0]
                payload = hit.payload or {}
                raw_state = payload.get("state_json", "{}")
                cached = json.loads(raw_state)
                cached["cache_hit"]      = True
                cached["cache_score"]    = round(hit.score, 4)
                cached["cached_question"] = payload.get("question", "")
                logger.info(
                    f"SemanticCache HIT  score={hit.score:.4f} "
                    f"q='{question[:60]}'"
                )
                return cached
        except Exception as exc:
            logger.warning(f"SemanticCache.get error: {exc}")
        return None

    def put(self, question: str, state: dict):
        """
        Store a successfully completed pipeline state in the cache.

        Args:
            question: The original question (used as the embedding key).
            state:    Full AgentState dict (internal keys are stripped).
        """
        try:
            qv = self.embeddings.embed_text(question)
            safe_state = {k: v for k, v in state.items() if k not in _EXCLUDED_KEYS}
            pid = str(uuid.uuid4())
            self.client.upsert(
                collection_name=CACHE_COLLECTION,
                points=[
                    PointStruct(
                        id=pid,
                        vector=qv,
                        payload={
                            "question":   question,
                            "state_json": json.dumps(safe_state, default=str),
                        },
                    )
                ],
            )
            logger.info(f"SemanticCache STORE  q='{question[:60]}'")
            self._evict_if_needed()
        except Exception as exc:
            logger.warning(f"SemanticCache.put error: {exc}")

    # ------------------------------------------------------------------
    # Maintenance
    # ------------------------------------------------------------------

    def _evict_if_needed(self):
        """Simple LRU-style eviction: remove oldest 50 entries when over cap."""
        try:
            count = self.client.count(collection_name=CACHE_COLLECTION).count
            if count > MAX_CACHE_SIZE:
                items, _ = self.client.scroll(
                    collection_name=CACHE_COLLECTION,
                    limit=50,
                    with_vectors=False,
                    with_payload=False,
                )
                ids = [str(p.id) for p in items]
                if ids:
                    self.client.delete(
                        collection_name=CACHE_COLLECTION,
                        points_selector=ids,
                    )
                    logger.info(f"SemanticCache evicted {len(ids)} old entries")
        except Exception as exc:
            logger.warning(f"SemanticCache eviction error: {exc}")

    def clear(self):
        """Delete all cached entries and re-create the collection."""
        try:
            self.client.delete_collection(CACHE_COLLECTION)
            self._init_collection()
            logger.info("SemanticCache cleared")
        except Exception as exc:
            logger.error(f"SemanticCache.clear error: {exc}")

    def stats(self) -> dict:
        """Return cache statistics."""
        try:
            count = self.client.count(collection_name=CACHE_COLLECTION).count
            return {
                "collection": CACHE_COLLECTION,
                "size":       count,
                "max_size":   MAX_CACHE_SIZE,
                "threshold":  DEFAULT_THRESHOLD,
            }
        except Exception:
            return {"collection": CACHE_COLLECTION, "size": 0}
