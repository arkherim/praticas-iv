"""Compatibilidade com o antigo comando `uvicorn src.web.app:app`."""

from src.api.app import app

__all__ = ["app"]
