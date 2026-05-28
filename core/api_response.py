"""Consistent JSON responses for FastAPI (datetime / numpy safe)."""
from typing import Any

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse


def api_json(content: Any, status_code: int = 200) -> JSONResponse:
    """Return JSON-serializable payloads across all endpoints."""
    return JSONResponse(content=jsonable_encoder(content), status_code=status_code)
