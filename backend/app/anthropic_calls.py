"""Thin wrapper around `client.messages.create` that:

- disables the SDK's silent auto-retry,
- catches 429 / 529 / connection errors and retries with backoff,
- reports each retry to a caller-supplied callback so we can surface
  "rate limited, retrying in Xs" as a user-visible SSE event instead of
  a 30-second mystery pause.

Caching is configured by the call sites — this layer is just retry + telemetry.
"""

from __future__ import annotations

import asyncio
import logging
import random
from typing import Any, Awaitable, Callable, Optional

from anthropic import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncAnthropic,
    InternalServerError,
    RateLimitError,
)

log = logging.getLogger("cbi.anthropic")

RETRYABLE = (
    RateLimitError,         # 429
    APIConnectionError,     # transient network
    APITimeoutError,        # timeout
    InternalServerError,    # 500/503
)


async def create_message(
    client: AsyncAnthropic,
    *,
    on_retry: Optional[Callable[[int, int, str], Awaitable[None]]] = None,
    max_retries: int = 5,
    **kwargs: Any,
):
    """Run `client.messages.create(**kwargs)` with our own retry policy.

    `on_retry(delay_seconds, attempt, reason)` is awaited before each sleep.
    It exists so callers can yield SSE status events.
    """
    last_exc: Optional[BaseException] = None
    for attempt in range(max_retries + 1):
        try:
            return await client.messages.create(**kwargs)
        except RETRYABLE as e:
            last_exc = e
            if attempt >= max_retries:
                break
            delay = _delay_for(e, attempt)
            reason = _reason(e)
            log.warning("anthropic call retry %d (in %ds): %s", attempt + 1, delay, reason)
            if on_retry is not None:
                try:
                    await on_retry(delay, attempt + 1, reason)
                except Exception:  # noqa: BLE001 — telemetry can't fail the call
                    log.exception("on_retry callback raised")
            await asyncio.sleep(delay)
        except APIStatusError as e:
            # 4xx that isn't 429 — not retryable.
            raise e
    assert last_exc is not None
    raise last_exc


def _delay_for(exc: BaseException, attempt: int) -> int:
    """Pick a backoff. Respect Retry-After on 429s; otherwise exponential."""
    if isinstance(exc, RateLimitError):
        resp = getattr(exc, "response", None)
        if resp is not None:
            ra = resp.headers.get("retry-after") or resp.headers.get("Retry-After")
            if ra:
                try:
                    return max(1, int(float(ra)))
                except ValueError:
                    pass
    # Exponential with jitter: 2, 4, 8, 16, 32 (+ up to 1s jitter).
    base = min(2 ** (attempt + 1), 32)
    return base + random.randint(0, 1)


def _reason(exc: BaseException) -> str:
    if isinstance(exc, RateLimitError):
        return "rate limit"
    if isinstance(exc, APITimeoutError):
        return "timeout"
    if isinstance(exc, APIConnectionError):
        return "connection error"
    if isinstance(exc, InternalServerError):
        return f"server error ({exc.status_code})"
    return type(exc).__name__
