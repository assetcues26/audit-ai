"""FastAPI app. Run locally with:  uvicorn app.main:app --reload --port 8001

Importing app.main first runs app/__init__.py, which checks the Python version.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.core import config
from app.utils.logging_utils import setup_logging

setup_logging(config.LOG_LEVEL)

app = FastAPI(title="Audit AI", version="1.0.0")

# CORS: lets a browser frontend (a local file, or a page on another host or port) call this service.
# No cookies or logins are used, so credentials are never allowed.
_cors_origins = [o.strip() for o in config.CORS_ALLOW_ORIGINS.split(",") if o.strip()] or ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

app.include_router(router)
