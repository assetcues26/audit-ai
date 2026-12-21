"""The routes: POST /api/audit-ai, JSON (base64) or form-data (files), chosen by Content-Type,
and GET /api/health."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.core import config
from app.core.exceptions import AuditTimeout, RequestError
from app.core.models import parse_form, parse_json_body
from app.services.pipeline import run_audit
from app.utils.debug_file import write_debug_file

logger = logging.getLogger("audit")
router = APIRouter()

# Large enough for a base64 photo sent as a form-data text field (10 MB photo ~ 13.4 MB text).
_FORM_MAX_PART_SIZE = 16 * 1024 * 1024


def _bad_request(message: str) -> JSONResponse:
    return JSONResponse(status_code=400, content={"error": "BAD_REQUEST", "msg": message})


def _too_large() -> JSONResponse:
    logger.warning(f"request refused: larger than {config.MAX_REQUEST_MB} MB")
    return JSONResponse(
        status_code=413,
        content={
            "error": "PAYLOAD_TOO_LARGE",
            "msg": f"The request is larger than {config.MAX_REQUEST_MB} MB. Upload fewer or smaller photos.",
        },
    )


@router.get("/api/health")
async def health():
    """Liveness only: the server is up. It makes no Gemini call and shows no settings."""
    return {"status": "healthy", "service": "audit-ai-singlecall"}


@router.post("/api/audit-ai")
async def audit_ai(request: Request, background_tasks: BackgroundTasks):
    content_type = request.headers.get("content-type", "").lower()
    # The whole request (all photos together) may be at most MAX_REQUEST_MB.
    max_bytes = config.MAX_REQUEST_MB * 1024 * 1024
    declared = request.headers.get("content-length", "")
    if max_bytes > 0 and declared.isdigit() and int(declared) > max_bytes:
        return _too_large()
    try:
        if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
            try:
                try:
                    form = await request.form(max_part_size=_FORM_MAX_PART_SIZE)
                except TypeError:  # older Starlette without max_part_size
                    form = await request.form()
            except HTTPException as e:  # a broken form-data body: the caller's mistake, not ours
                logger.warning(f"form-data body not valid: {e.detail}")
                raise RequestError(
                    "The form-data (multipart) body is not valid. Check the upload and send the request again."
                )
            req = await parse_form(form)
        else:
            if max_bytes > 0 and len(await request.body()) > max_bytes:  # sent without a Content-Length
                return _too_large()
            try:
                body = await request.json()
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
                raise RequestError("The request body must be JSON or form-data.")
            req = parse_json_body(body)
        response, debug = await run_audit(req)
    except RequestError as e:
        logger.warning(f"bad request: {e.message}")
        return _bad_request(e.message)
    except AuditTimeout:
        return JSONResponse(
            status_code=504,
            content={
                "error": "AUDIT_TIMEOUT",
                "msg": "The audit could not be completed in time. "
                       "This is a processing issue, not a problem with the uploaded photos.",
            },
        )
    except Exception:
        logger.exception("audit failed with an internal error")
        return JSONResponse(
            status_code=500,
            content={
                "error": "INTERNAL_ERROR",
                "msg": "The audit could not be completed because of an internal error. "
                       "This is a processing issue, not a problem with the uploaded photos.",
            },
        )
    if debug is not None:
        background_tasks.add_task(write_debug_file, debug, Path(debug["path"]))
    return JSONResponse(content=response)
