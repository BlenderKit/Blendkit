"""Search price lookup helper."""

from __future__ import annotations

import logging
import time
import uuid
from typing import Iterable, List, Optional, Tuple

from . import client_lib, paths, utils


bk_logger = logging.getLogger(__name__)

# Simple in-memory cache to avoid repeated price lookups per version UUID.
# TTL keeps cache fresh-ish while drastically reducing chatter on paged searches.
_PRICE_CACHE: dict[str, tuple[float, dict]] = {}
_PRICE_CACHE_TTL_SEC = 300.0  # 5 minutes is plenty for session-level reuse

# The server rejects price lookups of more version UUIDs (MAX_BULK_PRICE_UUIDS).
_MAX_UUIDS_PER_REQUEST = 100


def _cache_get(uuid: str) -> Optional[dict]:
    entry = _PRICE_CACHE.get(uuid)
    if not entry:
        return None
    ts, payload = entry
    if time.perf_counter() - ts > _PRICE_CACHE_TTL_SEC:
        _PRICE_CACHE.pop(uuid, None)
        return None
    return payload


def _cache_put(uuid: str, payload: dict) -> None:
    _PRICE_CACHE[uuid] = (time.perf_counter(), payload)


def clear_price_cache() -> None:
    """Clear cached price responses (e.g. on login/logout/user switch)."""
    _PRICE_CACHE.clear()


def _is_version_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _normalize_version_uuid_list(values: Optional[Iterable[str]]) -> List[str]:
    """Unique version UUIDs out of ``values``.

    Anything else is dropped: one non-UUID (e.g. an author's numeric id among
    search results) makes the server refuse the whole lookup.
    """
    if values is None:
        return []

    normalized: List[str] = []
    for value in values:
        if not value:
            continue
        as_str = str(value)
        if not _is_version_uuid(as_str):
            bk_logger.debug("Price lookup skips a non-UUID id: %s", as_str)
            continue
        if as_str not in normalized:
            normalized.append(as_str)
    return normalized


def _fetch_prices(
    version_uuids: list[str], timeout: Tuple[float, float]
) -> Optional[list[dict]]:
    """Fetch prices of up to ``_MAX_UUIDS_PER_REQUEST`` asset versions.

    Args:
        version_uuids: Version UUIDs to look up.
        timeout: Connect and read timeout in seconds.

    Returns:
        An entry per version the server has a price for; None if it refused.
    """
    headers = utils.get_simple_headers()
    headers.setdefault("Content-Type", "application/json")
    response = client_lib.blocking_request(
        f"{paths.BLENDKIT_API}/cart/request-price-bulk/",
        "POST",
        headers,
        json_data={"version_uuids": version_uuids},
        timeout=timeout,
    )
    if response.status_code != 200:
        bk_logger.warning(
            "Price lookup failed (%s): %s", response.status_code, response.text[:200]
        )
        return None
    return response.json() or []


def query_user_price(
    version_uuids: list[str] = [],
    page_size: int = 15,
    timeout: Tuple[float, float] = (1, 30),
) -> list[dict]:
    """Return results for price lookup of multiple asset versions.

    The server endpoint now expects a POST body with `version_uuids`, so we keep
    the helper focused on returning the correct URL alongside the JSON payload
    that should be sent in the request.
    """

    if isinstance(version_uuids, str):
        version_uuids = [version_uuids]

    if not version_uuids:
        raise ValueError("No version UUIDs provided for price lookup.")

    version_uuid_list = _normalize_version_uuid_list(version_uuids)
    if page_size > 0:
        version_uuid_list = version_uuid_list[:page_size]

    # Pull cached entries first.
    fresh_uuids: list[str] = []
    cached_results: list[dict] = []
    for vu in version_uuid_list:
        cached = _cache_get(vu)
        if cached is None:
            fresh_uuids.append(vu)
        elif cached:  # empty for versions without a price
            cached_results.append(cached)

    fetched_results: list[dict] = []
    for start in range(0, len(fresh_uuids), _MAX_UUIDS_PER_REQUEST):
        batch = fresh_uuids[start : start + _MAX_UUIDS_PER_REQUEST]
        entries = _fetch_prices(batch, timeout)
        if entries is None:
            break  # keep the prices we have, the next search tries again
        bk_logger.debug("Fetched price for %d version UUIDs", len(entries))
        fetched_results.extend(entries)

        # Remember versions without a price too, or every further page of
        # results would ask for them again.
        by_uuid = {str(entry.get("versionUuid")): entry for entry in entries}
        for version_uuid in batch:
            _cache_put(version_uuid, by_uuid.get(version_uuid, {}))

    # Merge cached + fetched for the caller; order doesn't matter.
    merged = []
    merged.extend(cached_results)
    merged.extend(fetched_results)
    return merged
