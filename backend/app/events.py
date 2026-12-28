"""Named log events: what alerts match on, as the field `event` of a JSON log line (docs/runbooks/observability.md).

The message may be reworded; the name may not. Every event here has a row in the runbook and a test that makes it
happen (tests/test_observability_events.py).
"""

import logging
from enum import Enum
from typing import Any


class Event(str, Enum):
    RATE_LIMIT_STORE_FALLBACK = "rate_limit_store_fallback"
    RATE_LIMIT_STORE_RECREATED = "rate_limit_store_recreated"
    RATE_LIMIT_REDIS_DOWN = "rate_limit_redis_down"
    RATE_LIMIT_REDIS_UP = "rate_limit_redis_up"
    MODEL_PROMOTED = "model_promoted"
    MODEL_ROLLED_BACK = "model_rolled_back"
    MODEL_PROMOTION_FAILED = "model_promotion_failed"
    PROMOTION_HISTORY_INVALID = "promotion_history_invalid"
    ARTIFACT_LOAD_FAILED = "artifact_load_failed"


def log_event(
    logger: logging.Logger, level: int, event: Event, message: str, *args: Any, exc_info: bool = False
) -> None:
    logger.log(level, message, *args, exc_info=exc_info, extra={"event": event.value})
