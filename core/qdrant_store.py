"""
Qdrant Vector Store (Local Disk Mode)
=====================================
3 collections: ddl_schemas, documentation, sql_examples
Persists to ./qdrant_data/ — no Docker needed.
"""
import uuid, os, logging
from typing import Optional
from dataclasses import dataclass, field
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams, PointStruct


def _nearest_points(
    client: QdrantClient,
    *,
    collection_name: str,
    query_vector: list[float],
    limit: int,
    score_threshold: float | None = None,
):
    """
    Nearest-neighbor search. qdrant-client 1.12+ removed QdrantClient.search();
    query_points accepts a dense vector as `query`.
    """
    kwargs: dict = {
        "collection_name": collection_name,
        "query": query_vector,
        "limit": limit,
    }
    if score_threshold is not None:
        kwargs["score_threshold"] = score_threshold
    return client.query_points(**kwargs).points
from core.embeddings import OllamaEmbeddings

logger = logging.getLogger(__name__)
DDL_COLLECTION = "ddl_schemas"
DOC_COLLECTION = "documentation"
SQL_COLLECTION = "sql_examples"
ALL_COLLECTIONS = [DDL_COLLECTION, DOC_COLLECTION, SQL_COLLECTION]


@dataclass
class RetrievedContext:
    ddl_items: list[dict] = field(default_factory=list)
    doc_items: list[dict] = field(default_factory=list)
    sql_items: list[dict] = field(default_factory=list)

    def format_schema(self) -> str:
        if not self.ddl_items:
            return "No schema information available."
        return "\n\n".join(i.get("content", "") for i in self.ddl_items)

    def format_documentation(self) -> str:
        return "\n\n".join(i.get("content", "") for i in self.doc_items)

    def format_sql_examples(self) -> str:
        parts = []
        for i in self.sql_items:
            parts.append(f"Q: {i.get('question','')}\nSQL: {i.get('sql','')}")
        return "\n\n".join(parts)


class QdrantStore:
    def __init__(self, path: Optional[str] = None,
                 embeddings: Optional[OllamaEmbeddings] = None,
                 embedding_dim: int = 768):
        self.path = path or os.getenv("QDRANT_PATH", "./qdrant_data")
        self.embedding_dim = int(os.getenv("EMBEDDING_DIMENSION", str(embedding_dim)))
        self.embeddings = embeddings or OllamaEmbeddings()
        os.makedirs(self.path, exist_ok=True)
        self.client = QdrantClient(path=self.path)
        self._init_collections()

    def _init_collections(self):
        existing = {c.name for c in self.client.get_collections().collections}
        for name in ALL_COLLECTIONS:
            if name not in existing:
                self.client.create_collection(
                    collection_name=name,
                    vectors_config=VectorParams(size=self.embedding_dim, distance=Distance.COSINE))
                logger.info(f"Created collection: {name}")

    def add_ddl(self, ddl_text: str, table_name: str = "") -> str:
        pid = str(uuid.uuid4())
        vec = self.embeddings.embed_text(ddl_text)
        self.client.upsert(collection_name=DDL_COLLECTION, points=[
            PointStruct(id=pid, vector=vec,
                        payload={"content": ddl_text, "table_name": table_name, "type": "ddl"})])
        logger.info(f"Added DDL: {table_name} ({pid[:8]})")
        return pid

    def add_documentation(self, doc_text: str, topic: str = "") -> str:
        pid = str(uuid.uuid4())
        vec = self.embeddings.embed_text(doc_text)
        self.client.upsert(collection_name=DOC_COLLECTION, points=[
            PointStruct(id=pid, vector=vec,
                        payload={"content": doc_text, "topic": topic, "type": "documentation"})])
        logger.info(f"Added doc: {topic} ({pid[:8]})")
        return pid

    def add_sql_example(self, question: str, sql: str) -> str:
        pid = str(uuid.uuid4())
        vec = self.embeddings.embed_text(question)
        self.client.upsert(collection_name=SQL_COLLECTION, points=[
            PointStruct(id=pid, vector=vec,
                        payload={"question": question, "sql": sql,
                                 "content": f"Q: {question}\nSQL: {sql}", "type": "sql_example"})])
        logger.info(f"Added SQL example ({pid[:8]}): {question[:50]}")
        return pid

    def get_relevant_context(self, question: str, top_k: int = 5) -> RetrievedContext:
        qv = self.embeddings.embed_text(question)
        return RetrievedContext(
            ddl_items=self._search(DDL_COLLECTION, qv, top_k),
            doc_items=self._search(DOC_COLLECTION, qv, top_k),
            sql_items=self._search(SQL_COLLECTION, qv, top_k))

    def _search(self, coll: str, qv: list[float], top_k: int) -> list[dict]:
        try:
            results = _nearest_points(
                self.client,
                collection_name=coll,
                query_vector=qv,
                limit=top_k,
                score_threshold=0.3,
            )
            return [{**(h.payload or {}), "score": h.score, "id": h.id} for h in results]
        except Exception as e:
            logger.warning(f"Search error {coll}: {e}")
            return []

    def get_training_data(self) -> dict:
        result = {}
        for name in ALL_COLLECTIONS:
            try:
                count = self.client.count(collection_name=name).count
                all_items = []
                offset = None
                while True:
                    batch, offset = self.client.scroll(
                        collection_name=name, limit=250,
                        offset=offset, with_payload=True, with_vectors=False)
                    all_items.extend(batch)
                    if offset is None:
                        break
                result[name] = {"count": count,
                                "items": [{"id": str(p.id), **p.payload} for p in all_items]}
            except Exception as e:
                result[name] = {"count": 0, "error": str(e), "items": []}
        return result

    def remove_training_data(self, collection_name: str, point_id: str) -> bool:
        if collection_name not in ALL_COLLECTIONS:
            raise ValueError(f"Unknown collection: {collection_name}")
        try:
            self.client.delete(collection_name=collection_name, points_selector=[point_id])
            return True
        except Exception as e:
            logger.error(f"Remove failed: {e}")
            return False

    def clear_all(self):
        for name in ALL_COLLECTIONS:
            self.client.delete_collection(collection_name=name)
        self._init_collections()

    def get_stats(self) -> dict:
        stats = {}
        for name in ALL_COLLECTIONS:
            try:
                info = self.client.get_collection(collection_name=name)
                stats[name] = {"count": info.points_count, "status": str(info.status)}
            except Exception as e:
                stats[name] = {"error": str(e)}
        return stats

    def health_check(self) -> dict:
        try:
            colls = [c.name for c in self.client.get_collections().collections]
            return {"status": "healthy", "mode": "local_disk",
                    "path": self.path, "collections": colls, "stats": self.get_stats()}
        except Exception as e:
            return {"status": "unhealthy", "error": str(e)}
