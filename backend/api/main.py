"""Compatibilidade: a app vive em backend.main (montagem única, sem app paralela)."""

from backend.main import app, create_app

__all__ = ["app", "create_app"]
