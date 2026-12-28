"""The service's own endpoints: root, liveness, readiness and metrics (moved from app.main).

app.main registers them, in the same order as before; these are plain functions. Their log records keep the logger
name app.main."""

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

from fastapi import status
from fastapi.responses import JSONResponse
from starlette.requests import Request

from app.config import APP_VERSION, resolve_artifacts_dir, settings
from app.events import Event, log_event
from app.ml.model_consistency import ExplanationsUnavailable
from app.services.query_engine import CatalogQueryEngine

# The log records of these endpoints have always had the logger name app.main.
logger = logging.getLogger("app.main")

_env = os.environ.get("EXOSIGNAL_ENV", settings.EXOSIGNAL_ENV)

# Set once at startup by record_promotion_history (docs/design/d2-safe-promotion.md, Observability).
_STARTUP: Dict[str, Any] = {"model_promotion_history_valid": None}


def record_promotion_history(artifacts_dir: Path) -> None:
    """Verify the promotion history once, read-only, and keep the result for /metrics. Never stops startup: the
    served version is the checked pointer either way; a broken history is an alarm (exit 4 for the CLI)."""
    from app.ml.model_registry import ModelRegistry

    try:
        report = ModelRegistry(artifacts_dir=str(artifacts_dir)).verify_history()
    except Exception:  # noqa: BLE001 - logged; reported as 0
        message = "The promotion history could not be checked (model_promotion_history_valid=0)"
        log_event(logger, logging.ERROR, Event.PROMOTION_HISTORY_INVALID, message, exc_info=True)
        _STARTUP["model_promotion_history_valid"] = 0
        return
    _STARTUP["model_promotion_history_valid"] = 1 if report.ok else 0
    if not report.ok:
        log_event(
            logger,
            logging.ERROR,
            Event.PROMOTION_HISTORY_INVALID,
            "The promotion history does not verify: %s (model_promotion_history_valid=0; "
            "runbook docs/runbooks/model-promotion.md)",
            report.problem,
        )


# ---------------------------------------------------------------------------
# Core System Endpoints
# ---------------------------------------------------------------------------


async def root() -> Dict[str, Any]:
    return {
        "message": "ExoSignal API",
        "version": APP_VERSION,
        "description": "Exoplanet Follow-Up Target Prioritization Platform",
        "engine": "DuckDB Vectorized Analytical Engine",
        "environment": _env,
    }


# Probes query DuckDB and read files: plain `def`, so FastAPI runs them in its thread pool, not on the event loop.
def health() -> Dict[str, Any]:
    """Liveness probe: verifies process is alive and returns basic service status."""
    try:
        engine = CatalogQueryEngine.get_instance()
        count = engine.count_records()
        return {
            "status": "ok",
            "service": "exosignal",
            "version": APP_VERSION,
            "query_engine": "DuckDB Vectorized Parquet Engine",
            "artifact_version": engine.active_version,
            "catalog_records": count,
            "environment": _env,
        }
    except Exception:
        logger.exception("Health probe failed")
        return {"status": "degraded", "error": "query engine unavailable", "environment": _env}


def _readiness() -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """What /ready reports: (problem, None) when not ready, else (None, facts). Also used for the startup log."""
    try:
        engine = CatalogQueryEngine.get_instance()
        if engine.conn is None:
            return {"error": "DuckDB connection is not initialized"}, {}

        count = engine.count_records()
        if count <= 0:
            return {"error": "Catalog contains zero records"}, {}

        # A deployment whose explanation model is not the catalog's model must not go live.
        from app.ml.explainability import SHAPExplainer

        try:
            SHAPExplainer.get_instance()
        except ExplanationsUnavailable as exc:
            return {
                "error": "explanation model does not match the served catalog",
                "problems": list(exc.report.problems),
            }, {}
        except Exception:  # noqa: BLE001 - logged with traceback; the catalog itself is ready (as before this check)
            logger.warning("Readiness: explainer unavailable", exc_info=True)

        return None, {"artifact_version": engine.active_version, "catalog_records": count}
    except Exception:
        logger.exception("Readiness probe failed")
        return {"error": "query engine unavailable"}, {}


def ready() -> Union[Dict[str, Any], JSONResponse]:
    """
    Readiness probe: verifies that the artifact version is loaded into memory,
    DuckDB can execute queries, and the ML subsystems are ready to serve traffic.
    """
    problem, facts = _readiness()
    if problem is not None:
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content={"status": "not_ready", **problem})
    return {
        "status": "ready",
        "artifact_version": facts["artifact_version"],
        "duckdb": "ok",
        "catalog_records": facts["catalog_records"],
        "environment": _env,
    }


def metrics(request: Request) -> Dict[str, Any]:
    """
    Lightweight operational metrics endpoint for monitoring dashboards.
    Returns subsystem health, artifact metadata, and model registry summary.
    """
    subsystems: Dict[str, Dict[str, Any]] = {}
    result: Dict[str, Any] = {
        "service": "exosignal",
        "version": APP_VERSION,
        "environment": _env,
        "subsystems": subsystems,
    }

    # DuckDB health
    try:
        engine = CatalogQueryEngine.get_instance()
        count = engine.count_records()
        subsystems["duckdb"] = {
            "status": "ok",
            "artifact_version": engine.active_version,
            "catalog_records": count,
        }
    except Exception:
        logger.exception("Metrics: query engine unavailable")
        subsystems["duckdb"] = {"status": "error"}

    # SHAP explainer health
    try:
        from app.ml.explainability import SHAPExplainer

        explainer = SHAPExplainer.get_instance()
        subsystems["shap_explainer"] = {
            "status": "ok",
            "model_file": Path(str(explainer.model_path)).name,
            "n_features": len(explainer.feature_names),
            "model_check": explainer.consistency.as_dict() if explainer.consistency else None,
        }
    except ExplanationsUnavailable as exc:
        subsystems["shap_explainer"] = {"status": "model_mismatch", "model_check": exc.report.as_dict()}
    except Exception:
        logger.exception("Metrics: explainer unavailable")
        subsystems["shap_explainer"] = {"status": "unavailable"}

    # Model registry
    try:
        registry_path = resolve_artifacts_dir() / "registry.json"

        if registry_path.exists():
            with open(registry_path, "r", encoding="utf-8") as f:
                reg = json.load(f)
            subsystems["model_registry"] = {
                "status": "ok",
                "registered_versions": len(reg.get("versions", {})),
                "promotions": len(reg.get("promotion_history", [])),
            }
        else:
            subsystems["model_registry"] = {"status": "not_initialized"}
    except Exception:
        logger.exception("Metrics: model registry unreadable")
        subsystems["model_registry"] = {"status": "error"}
    served = subsystems["duckdb"].get("artifact_version")
    subsystems["model_registry"]["model_promotion_history_valid"] = _STARTUP["model_promotion_history_valid"]
    subsystems["model_registry"]["model_active_version_info"] = {"version": served}

    limiter = getattr(request.app.state, "rate_limiter", None)
    subsystems["rate_limit"] = limiter.metrics_snapshot() if limiter is not None else {"scope": "per_worker"}
    return result
