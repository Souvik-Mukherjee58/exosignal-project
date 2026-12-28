"""Request correlation IDs, structured JSON logging and the error response body (moved from app.observability).

The correlation ID lives in a context variable, so every log line of a request carries it, including lines written
from worker threads of the same request context."""

import contextvars
import json
import logging
import re
import sys
import uuid
from typing import Any, Dict, Optional

from starlette.requests import Request
from starlette.responses import JSONResponse

# Context variable for request correlation ID across async task execution
request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")

HTTP_STATUS_TO_CODE = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMIT_EXCEEDED",
    500: "INTERNAL_SERVER_ERROR",
    502: "BAD_GATEWAY",
    503: "SERVICE_UNAVAILABLE",
}


# A client-supplied request ID is echoed in a header and written to logs, so it must be short and plain.
_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")


def resolve_request_id(request: Request) -> str:
    """The client's X-Request-ID when it is well formed; otherwise the current one, or a new one."""
    supplied = request.headers.get("X-Request-ID", "")
    if _REQUEST_ID_PATTERN.fullmatch(supplied):
        return supplied
    return request_id_ctx.get() or str(uuid.uuid4())[:8]


class JSONFormatter(logging.Formatter):
    """
    Structured JSON log formatter for production log aggregation pipelines.

    Output format:
        {"timestamp": "...", "level": "INFO", "logger": "app.main", "message": "...", "request_id": "...", ...}
    """

    def format(self, record: logging.LogRecord) -> str:
        log_entry: Dict[str, Any] = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        # Include request_id from contextvar if not explicitly passed on record
        ctx_req_id = request_id_ctx.get()
        if ctx_req_id:
            log_entry["request_id"] = ctx_req_id

        # Include exception info if present
        if record.exc_info and record.exc_info[0]:
            log_entry["exception"] = self.formatException(record.exc_info)

        # Include any extra fields attached to the record
        for key in ("event", "request_id", "method", "path", "status_code", "duration_ms", "client_ip", "user_agent"):
            val = getattr(record, key, None)
            if val is not None:
                log_entry[key] = val

        return json.dumps(log_entry, default=str)


def configure_logging(level: str = "INFO", json_output: bool = True) -> None:
    """
    Configure application-wide logging.

    Args:
        level: Log level string (DEBUG, INFO, WARNING, ERROR).
        json_output: If True, use JSON formatter; otherwise use human-readable format.
    """
    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    # Remove existing handlers to prevent duplicate output
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)

    handler = logging.StreamHandler(sys.stdout)

    if json_output:
        handler.setFormatter(JSONFormatter(datefmt="%Y-%m-%dT%H:%M:%S"))
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%Y-%m-%dT%H:%M:%S")
        )

    root_logger.addHandler(handler)

    # Suppress noisy third-party loggers
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.error").setLevel(logging.INFO)


UNEXPECTED_ERROR_MESSAGE = "An unexpected server error occurred while processing the request"


def build_error_response(
    status_code: int, message: str, detail: Any, request_id: Optional[str], details: Any = None
) -> JSONResponse:
    """The one error body of the API: {"detail": ..., "error": {code, message, status_code, request_id, details}}."""
    return JSONResponse(
        status_code=status_code,
        headers={"X-Request-ID": request_id} if request_id else None,
        content={
            "detail": detail,
            "error": {
                "code": HTTP_STATUS_TO_CODE.get(status_code, "ERROR"),
                "message": message,
                "status_code": status_code,
                "request_id": request_id,
                "details": details,
            },
        },
    )
