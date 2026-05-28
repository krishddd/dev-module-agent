"""
Ollama Embedding Generator
==========================
Uses Ollama's /api/embed endpoint with nomic-embed-text model
to generate 768-dimensional vectors for RAG storage in Qdrant.
"""

import httpx
import os
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class OllamaEmbeddings:
    """Generate embeddings via local Ollama instance."""

    def __init__(
        self,
        host: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = 30.0,
    ):
        self.host = (host or os.getenv("OLLAMA_HOST", "http://localhost:11434")).rstrip("/")
        self.model = model or os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
        self.timeout = timeout
        self._dimension: Optional[int] = None
        logger.info(f"OllamaEmbeddings initialized: host={self.host}, model={self.model}")

    @property
    def dimension(self) -> int:
        """Return embedding dimension (cached after first call)."""
        if self._dimension is None:
            test_vec = self.embed_text("test")
            self._dimension = len(test_vec)
        return self._dimension

    def embed_text(self, text: str) -> list[float]:
        """Embed a single text string.

        Args:
            text: The text to embed.

        Returns:
            A list of floats representing the embedding vector.
        """
        if not text or not text.strip():
            raise ValueError("Cannot embed empty text")

        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.post(
                    f"{self.host}/api/embed",
                    json={"model": self.model, "input": text},
                )
                response.raise_for_status()
                data = response.json()

                # Ollama returns {"embeddings": [[...]]}
                embeddings = data.get("embeddings")
                if embeddings and len(embeddings) > 0:
                    return embeddings[0]

                raise ValueError(f"No embeddings returned: {data}")

        except httpx.HTTPStatusError as e:
            logger.error(f"Ollama embed HTTP error: {e.response.status_code} - {e.response.text}")
            raise
        except httpx.ConnectError:
            logger.error(f"Cannot connect to Ollama at {self.host}. Is it running?")
            raise ConnectionError(f"Ollama not reachable at {self.host}")

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Embed multiple texts.

        Args:
            texts: List of text strings to embed.

        Returns:
            List of embedding vectors.
        """
        if not texts:
            return []

        # Filter empty strings
        clean_texts = [t for t in texts if t and t.strip()]
        if not clean_texts:
            return []

        try:
            with httpx.Client(timeout=self.timeout * 2) as client:
                response = client.post(
                    f"{self.host}/api/embed",
                    json={"model": self.model, "input": clean_texts},
                )
                response.raise_for_status()
                data = response.json()

                embeddings = data.get("embeddings", [])
                if len(embeddings) != len(clean_texts):
                    logger.warning(
                        f"Expected {len(clean_texts)} embeddings, got {len(embeddings)}"
                    )

                return embeddings

        except httpx.HTTPStatusError as e:
            logger.error(f"Ollama batch embed error: {e.response.status_code}")
            raise
        except httpx.ConnectError:
            raise ConnectionError(f"Ollama not reachable at {self.host}")

    def health_check(self) -> dict:
        """Check if Ollama embedding service is healthy."""
        try:
            with httpx.Client(timeout=5.0) as client:
                r = client.get(f"{self.host}/api/tags")
                r.raise_for_status()
                models = [m["name"] for m in r.json().get("models", [])]
                has_model = any(self.model in m for m in models)
                return {
                    "status": "healthy" if has_model else "model_missing",
                    "host": self.host,
                    "model": self.model,
                    "available_models": models,
                    "model_loaded": has_model,
                }
        except Exception as e:
            return {"status": "unhealthy", "error": str(e)}
