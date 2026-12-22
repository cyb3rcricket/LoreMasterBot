"""Talk to Blizzard's Game Data API: login, search, fetch, and cache.

An API (Application Programming Interface) is a web address that returns
data when you send a correctly formed request. An HTTP request is that
message: GET reads data, POST sends a form such as a login.

This file is the only place that should contact blizzard.com / battle.net.
Handlers call these functions and turn the results into text for the model.
"""
from contextlib import contextmanager
import contextvars
from dataclasses import dataclass, field
import re
import threading
import time

import requests

from src import config as app_config
from src.config import CLIENT_ID, CLIENT_SECRET, redact_secrets


# How long to wait for Blizzard before giving up. Without a timeout, a hung
# network call can freeze the chat loop forever.
BLIZZARD_API_TIMEOUT = 10
# Time-to-live: how long a cached WoW Token price may be reused. Token gold
# value changes, so it cannot live in the permanent data_cache.
WOW_TOKEN_CACHE_TTL_SECONDS = 60
# Static Game Data cache bounds so long-lived hosted processes stay well within
# Render Free Tier's 512 MB RAM ceiling and refresh periodically.
STATIC_CACHE_MAX_ENTRIES = 500
STATIC_CACHE_TTL_SECONDS = 6 * 3600
# Maximum retry attempts on HTTP 429 / 502 / 503 / 504 (bounded to protect web latency).
BLIZZARD_MAX_TRANSIENT_RETRIES = 1
BLIZZARD_MAX_RETRY_DELAY_SECONDS = 2.0


@dataclass
class LookupState:
    """Request-scoped error classification and disambiguation candidates.

    Stored in a ContextVar so concurrent web requests never overwrite each
    other's error kind or ambiguous search candidates.
    """
    error_kind: str | None = None
    ambiguous_matches: list = field(default_factory=list)


_lookup_state_var: contextvars.ContextVar[LookupState | None] = contextvars.ContextVar(
    "blizzard_lookup_state",
    default=None,
)


def get_lookup_state():
    """Return the LookupState scoped to the current thread/context."""
    state = _lookup_state_var.get()
    if state is None:
        state = LookupState()
        _lookup_state_var.set(state)
    return state


@contextmanager
def lookup_scope():
    """Create an isolated LookupState for one handler invocation and restore on exit."""
    state = LookupState()
    token = _lookup_state_var.set(state)
    try:
        yield state
    finally:
        _lookup_state_var.reset(token)


def get_last_error_kind():
    """Return the current request context's Blizzard failure kind, or None."""
    return get_lookup_state().error_kind


def get_last_error_was_auth():
    """Return True when the current request context failed with HTTP 401/403."""
    return get_lookup_state().error_kind == "auth"


def get_last_ambiguous_matches():
    """Return a copy of the current request context's ambiguous search candidates."""
    return list(get_lookup_state().ambiguous_matches)


class BoundedTTLCache(dict):
    """Thread-safe, dict-compatible in-memory cache with max-entry eviction and TTL.

    Uses time.monotonic() so wall-clock jumps (or unit tests that patch
    time.time for WoW Token TTL checks) do not accidentally invalidate entries.
    """

    def __init__(self, maxsize=STATIC_CACHE_MAX_ENTRIES, ttl_seconds=STATIC_CACHE_TTL_SECONDS):
        super().__init__()
        self._maxsize = maxsize
        self._ttl_seconds = ttl_seconds
        self._timestamps = {}
        self._lock = threading.RLock()

    def _is_expired(self, key):
        ts = self._timestamps.get(key)
        if ts is None:
            return False
        elapsed = time.monotonic() - ts
        return elapsed < 0 or elapsed >= self._ttl_seconds

    def _purge_if_expired(self, key):
        if super().__contains__(key) and self._is_expired(key):
            super().__delitem__(key)
            self._timestamps.pop(key, None)
            return True
        return False

    def __setitem__(self, key, value):
        with self._lock:
            if super().__contains__(key):
                super().__delitem__(key)
            elif len(self) >= self._maxsize:
                oldest_key = next(iter(self))
                super().__delitem__(oldest_key)
                self._timestamps.pop(oldest_key, None)
            super().__setitem__(key, value)
            self._timestamps[key] = time.monotonic()

    def __contains__(self, key):
        with self._lock:
            if self._purge_if_expired(key):
                return False
            return super().__contains__(key)

    def __getitem__(self, key):
        with self._lock:
            if self._purge_if_expired(key):
                raise KeyError(key)
            return super().__getitem__(key)

    def get(self, key, default=None):
        with self._lock:
            if self._purge_if_expired(key):
                return default
            return super().get(key, default)

    def pop(self, key, *args):
        with self._lock:
            self._timestamps.pop(key, None)
            return super().pop(key, *args)

    def __delitem__(self, key):
        with self._lock:
            self._timestamps.pop(key, None)
            super().__delitem__(key)

    def clear(self):
        with self._lock:
            self._timestamps.clear()
            super().clear()


# Shared OAuth token state guarded by _token_lock so concurrent refreshes
# reuse a single fresh token instead of stomping on each other.
_token_lock = threading.RLock()
blizzard_token = None
token_expiry = 0   # Unix timestamp when the current token expires

# Legacy module attribute kept solely for backward compatibility with older
# tests that assign `blizzard.last_error_was_auth = False` during setup.
# Runtime lookup state is strictly request-scoped via ContextVar (`LookupState`).
last_error_was_auth = False

# Thread-safe shared caches.
# search_cache: key = (entity_type, search_term.lower()) -> id (unambiguous hits only)
# data_cache: key = (data_type, id) -> full json data (from detailed fetches)
# wow_token_cache: {"data": result, "timestamp": float} -> cached token price with TTL
_wow_token_lock = threading.RLock()
search_cache = BoundedTTLCache()
data_cache = BoundedTTLCache()
wow_token_cache = {"data": None, "timestamp": 0.0}

# Blizzard's name search misses some well-known legendaries. This map jumps
# straight to the official item ID. Keys stay lowercase so "Thunderfury" and
# "thunderfury" hit the same entry after search_blizzard normalizes the query.
famous_items = {
    "ashbringer": 13262,
    "thunderfury": 19019,
    "sulfuras": 17182,
    "atiesh": 22589,
    "val'anyr": 46017,
    "shadowmourne": 49623,
    "dragonwrath": 78495,
}


def _blizzard_region():
    region = getattr(app_config, "BLIZZARD_REGION", "us") or "us"
    region = str(region).strip().lower()
    return region if region in app_config.VALID_BLIZZARD_REGIONS else "us"


def _blizzard_locale():
    locale = getattr(app_config, "BLIZZARD_LOCALE", "en_US") or "en_US"
    return str(locale).strip() or "en_US"


def _api_base_url():
    return f"https://{_blizzard_region()}.api.blizzard.com/data/wow"


def _static_namespace():
    return f"static-{_blizzard_region()}"


def _dynamic_namespace():
    return f"dynamic-{_blizzard_region()}"


def _reset_lookup_state():
    """Clear the current request context's error and disambiguation state."""
    state = get_lookup_state()
    state.error_kind = None
    state.ambiguous_matches = []


def _record_error_kind(kind):
    """Record the failure classification in the current request context."""
    state = get_lookup_state()
    state.error_kind = kind


def _record_ambiguous_matches(candidates):
    """Record ambiguous search candidates in the current request context."""
    state = get_lookup_state()
    state.ambiguous_matches = list(candidates or [])


def _is_valid_expires_in(expires_in):
    """Return True only when expires_in is a positive int or float (never bool/None/str)."""
    return (
        not isinstance(expires_in, bool)
        and isinstance(expires_in, (int, float))
        and expires_in > 0
    )


def _response_status_code(exc, response=None):
    """Extract an HTTP status code from a response or requests exception if available."""
    if response is not None:
        code = getattr(response, "status_code", None)
        if isinstance(code, int):
            return code
    exc_response = getattr(exc, "response", None)
    if exc_response is not None:
        code = getattr(exc_response, "status_code", None)
        if isinstance(code, int):
            return code
    return None


def _is_unauthorized_error(exc, response=None):
    """Return True when a requests error or response represents HTTP 401 Unauthorized."""
    status = _response_status_code(exc, response)
    if status == 401:
        return True
    text = str(exc)
    return "401" in text or "unauthorized" in text.lower()


def _classify_request_error(exc, response=None):
    """Classify a Blizzard request failure into auth, rate_limit, temporary, or None (404)."""
    status = _response_status_code(exc, response)
    if status == 401 or status == 403 or _is_unauthorized_error(exc, response):
        return "auth"
    if status == 429:
        return "rate_limit"
    if status == 404:
        return None
    if status is not None and status >= 500:
        return "temporary"
    if isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError)):
        return "temporary"
    text = str(exc).lower()
    if status is None and ("404" in text or "not found" in text):
        return None
    if status is None and "429" in text:
        return "rate_limit"
    if isinstance(exc, requests.exceptions.RequestException) and status is None:
        return "temporary"
    return None


def _retry_delay_seconds(response):
    """Read a capped retry delay from Retry-After, falling back to 0.5 seconds."""
    headers = getattr(response, "headers", None)
    if isinstance(headers, dict):
        raw = headers.get("Retry-After") or headers.get("retry-after")
        if raw is not None:
            try:
                parsed = float(str(raw).strip())
                if parsed >= 0:
                    return min(parsed, BLIZZARD_MAX_RETRY_DELAY_SECONDS)
            except ValueError:
                pass
    return 0.5


def get_access_token():
    """Ask Battle.net for a new access token.

    OAuth here is a simple machine login: we send CLIENT_ID and CLIENT_SECRET
    and receive a temporary token. The function does not write the globals;
    ensure_valid_token() stores the result. Returns (token, expires_in_seconds)
    or (None, None) after three failed tries.

    Retries exist because a single timeout or 500 should not kill startup.
    """
    url = "https://oauth.battle.net/token"
    data = {"grant_type": "client_credentials"}
    auth = (CLIENT_ID, CLIENT_SECRET)

    # Retry logic: up to 3 attempts with 2-second delays between retries for resilience
    for attempt in range(3):
        try:
            response = requests.post(url, data=data, auth=auth, timeout=BLIZZARD_API_TIMEOUT)
            response.raise_for_status()
            json_data = response.json()
            if not isinstance(json_data, dict):
                raise ValueError("Expected a JSON object from token endpoint")
            token = json_data.get("access_token")
            expires_in = json_data.get("expires_in", 3600)
            if not isinstance(token, str) or not token.strip() or not _is_valid_expires_in(expires_in):
                raise ValueError("Invalid access_token or expires_in in token response")
            return token, expires_in
        except Exception as e:
            print(f"Error getting access token: {redact_secrets(e)}")
            status = _response_status_code(e)
            if status in (400, 401, 403):
                _record_error_kind("auth")
            if attempt < 2:
                print(f"⚠️ Token refresh failed, retrying (attempt {attempt+1}/3)...")
                time.sleep(2)
            else:
                print("❌ All token refresh attempts failed after 3 tries.")
                return None, None


def ensure_valid_token():
    """Return a usable token, refreshing thread-safely if missing or nearly expired.

    Tokens expire. Refreshing 60 seconds early avoids using a token that dies
    mid-request. Concurrent callers share _token_lock so only one thread hits
    the OAuth endpoint when a refresh is needed. If an early refresh fails while
    the current token has not actually expired yet, the current token is
    returned so lookups continue. Returns None if no valid token is available.
    """
    global blizzard_token, token_expiry

    with _token_lock:
        if not blizzard_token or time.time() >= token_expiry - 60:
            print("🔄 Refreshing Blizzard access token...")
            token, expires_in = get_access_token()

            if isinstance(token, str) and token.strip() and _is_valid_expires_in(expires_in):
                blizzard_token = token
                token_expiry = time.time() + expires_in
                print("✅ Token refreshed successfully!")
            else:
                print("❌ Failed to refresh Blizzard token")
                if blizzard_token and time.time() < token_expiry:
                    return blizzard_token
                blizzard_token = None
                token_expiry = 0
                return None

        return blizzard_token


def _refresh_after_unauthorized(failed_token):
    """Invalidate failed_token and refresh under _token_lock without clobbering newer tokens."""
    global blizzard_token, token_expiry
    with _token_lock:
        if (
            blizzard_token
            and blizzard_token != failed_token
            and time.time() < token_expiry - 60
        ):
            return blizzard_token
        if blizzard_token == failed_token:
            blizzard_token = None
            token_expiry = 0
        elif not blizzard_token:
            token_expiry = 0
        else:
            blizzard_token = None
            token_expiry = 0
        return ensure_valid_token()


def _invalidate_token_if_current(failed_token):
    """Clear the cached token only if it still matches the token that failed."""
    global blizzard_token, token_expiry
    with _token_lock:
        if blizzard_token is None or blizzard_token == failed_token:
            blizzard_token = None
            token_expiry = 0


def _authorized_get(url, params, access_token):
    """GET a Blizzard endpoint with thread-safe 401 refresh and bounded 429/502-504 retry."""
    _record_error_kind(None)
    current_token = access_token
    auth_retried = False
    transient_retries = 0

    while True:
        headers = {"Authorization": f"Bearer {current_token}"}
        response = None
        try:
            response = requests.get(url, params=params, headers=headers, timeout=BLIZZARD_API_TIMEOUT)
            response.raise_for_status()
            return response
        except Exception as exc:
            status = _response_status_code(exc, response)
            if _is_unauthorized_error(exc, response):
                if auth_retried:
                    _invalidate_token_if_current(current_token)
                    _record_error_kind("auth")
                    raise
                auth_retried = True
                new_token = _refresh_after_unauthorized(current_token)
                if not new_token or new_token == current_token:
                    _invalidate_token_if_current(current_token)
                    _record_error_kind("auth")
                    raise
                current_token = new_token
                continue

            if status in (429, 502, 503, 504) and transient_retries < BLIZZARD_MAX_TRANSIENT_RETRIES:
                transient_retries += 1
                time.sleep(_retry_delay_seconds(response))
                continue

            _record_error_kind(_classify_request_error(exc, response))
            raise


def _extract_localized_text(value):
    """Extract a localized display string from a str or locale dict."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, dict):
        locale = _blizzard_locale()
        for key in (locale, "en_US"):
            val = value.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        for val in value.values():
            if isinstance(val, str) and val.strip():
                return val.strip()
    return None


def _extract_search_entry_name(data_dict):
    """Extract the preferred display name string from one Blizzard search result's data dict."""
    if not isinstance(data_dict, dict):
        return None
    return _extract_localized_text(data_dict.get("name"))


def _extract_search_entry_details(data_dict):
    """Extract concise verified distinguishing details present in a Blizzard search record."""
    if not isinstance(data_dict, dict):
        return ""

    parts = []
    for field_name in ("quality", "item_class", "item_subclass", "type", "family", "instance", "area", "category"):
        raw = data_dict.get(field_name)
        if isinstance(raw, dict):
            label = _extract_localized_text(raw.get("name"))
            if label and label not in parts:
                parts.append(label)

    level = data_dict.get("level")
    if isinstance(level, int) and not isinstance(level, bool) and level > 0:
        parts.append(f"Item Level {level}" if "quality" in data_dict or "item_class" in data_dict else f"Level {level}")
    else:
        req_level = data_dict.get("required_level")
        if isinstance(req_level, int) and not isinstance(req_level, bool) and req_level > 0:
            parts.append(f"Req Level {req_level}")

    return ", ".join(parts[:3])


def _meaningful_tokens(text):
    """Return lowercase alphanumeric tokens of length >= 3 for plausibility matching."""
    return [tok for tok in re.findall(r"[a-z0-9]+", text.lower()) if len(tok) >= 3]


def _is_plausible_name_match(query_lower, candidate_name):
    """Return True when candidate_name plausibly corresponds to query_lower."""
    cand_lower = candidate_name.lower()
    if query_lower == cand_lower:
        return True
    if query_lower in cand_lower:
        return True
    if len(cand_lower) >= 3 and cand_lower in query_lower:
        return True
    tokens = _meaningful_tokens(query_lower)
    if tokens and all(tok in cand_lower for tok in tokens):
        return True
    return False


def _analyze_search_results(results, search_term):
    """Classify a Blizzard search result list without silently returning an ambiguous guess.

    Rules:
    - Duplicate representations of the same ID are deduplicated first.
    - An explicit numeric ID match resolves immediately.
    - A single distinct exact case-insensitive name match resolves normally.
    - Multiple distinct IDs sharing the exact same name require clarification.
    - Non-exact results resolve only when there is a single plausible match;
      multiple plausible matches require clarification and unrelated results
      return not_found.

    Returns a dict:
        {"status": "exact" | "unique_partial" | "ambiguous" | "not_found",
         "id": entity_id_or_None,
         "candidates": [{"id": ..., "name": ..., "details": ...}, ...]}
    """
    if not results or not isinstance(results, list):
        return {"status": "not_found", "id": None, "candidates": []}

    stripped = search_term.strip() if isinstance(search_term, str) else ""
    lowered = stripped.lower()

    entries = []
    seen_ids = set()
    for result in results:
        if not isinstance(result, dict):
            continue
        data = result.get("data")
        if not isinstance(data, dict):
            continue
        entity_id = data.get("id")
        if entity_id is None or entity_id in seen_ids:
            continue
        seen_ids.add(entity_id)
        entries.append({
            "id": entity_id,
            "name": _extract_search_entry_name(data),
            "details": _extract_search_entry_details(data),
        })

    if not entries:
        return {"status": "not_found", "id": None, "candidates": []}

    # 1. Explicit numeric ID match when a user supplies an ID string.
    if stripped.isdigit():
        for entry in entries:
            if str(entry["id"]) == stripped:
                return {"status": "exact", "id": entry["id"], "candidates": [entry]}

    # 2. Exact case-insensitive name match.
    exact_matches = [
        entry for entry in entries
        if entry["name"] and entry["name"].lower() == lowered
    ]
    if len(exact_matches) == 1:
        return {"status": "exact", "id": exact_matches[0]["id"], "candidates": exact_matches}
    if len(exact_matches) > 1:
        return {"status": "ambiguous", "id": None, "candidates": exact_matches[:5]}

    # 3. Partial/non-exact matches: only accept automatically when there is a
    # single plausible candidate. Multiple plausible hits ask for clarification.
    plausible = [
        entry for entry in entries
        if entry["name"] and _is_plausible_name_match(lowered, entry["name"])
    ]
    if len(plausible) == 1:
        return {"status": "unique_partial", "id": plausible[0]["id"], "candidates": plausible}
    if len(plausible) > 1:
        return {"status": "ambiguous", "id": None, "candidates": plausible[:5]}

    return {"status": "not_found", "id": None, "candidates": []}


def _pick_search_id(results, search_term):
    """Choose one unambiguous ID from a Blizzard search result list, or None.

    Prefers an explicit numeric ID or unique exact case-insensitive name match,
    accepts a single plausible partial match, and returns None when results are
    empty, unrelated, or ambiguous across multiple distinct entity IDs.
    """
    return _analyze_search_results(results, search_term)["id"]


def _search_request(url, params, headers):
    """One search GET. Raises on HTTP errors so the caller can retry or give up."""
    auth_header = (headers or {}).get("Authorization", "")
    token = auth_header[7:] if auth_header.startswith("Bearer ") else auth_header
    response = _authorized_get(url, params, token)
    payload = response.json()
    if not isinstance(payload, dict):
        return []
    return payload.get("results")


def search_blizzard_detailed(search_term, entity_type, access_token):
    """Search by name and return structured status, chosen ID, candidates, and error_kind.

    Statuses: "exact", "unique_partial", "ambiguous", "not_found", "error".
    """
    _reset_lookup_state()

    if not isinstance(search_term, str):
        return {"status": "not_found", "id": None, "candidates": [], "error_kind": None}

    normalized_type = entity_type.lower() if isinstance(entity_type, str) else str(entity_type)
    # "   " is truthy, so strip before the empty check. Otherwise a blank
    # name still becomes a Blizzard request.
    stripped_term = search_term.strip()
    normalized_term = stripped_term.lower()
    if not normalized_term:
        return {"status": "not_found", "id": None, "candidates": [], "error_kind": None}

    if normalized_type == "item" and normalized_term in famous_items:
        item_id = famous_items[normalized_term]
        key = (normalized_type, normalized_term)
        search_cache[key] = item_id
        return {
            "status": "exact",
            "id": item_id,
            "candidates": [{"id": item_id, "name": stripped_term, "details": ""}],
            "error_kind": None,
        }

    key = (normalized_type, normalized_term)
    cached_id = search_cache.get(key)
    if cached_id is not None:
        return {
            "status": "exact",
            "id": cached_id,
            "candidates": [{"id": cached_id, "name": stripped_term, "details": ""}],
            "error_kind": None,
        }

    locale = _blizzard_locale()
    url = f"{_api_base_url()}/search/{normalized_type}"
    base_params = {
        "namespace": _static_namespace(),
        "locale": locale,
        "_page": 1,
        "_pageSize": 5,
    }

    if normalized_type in ["quest", "achievement", "journal-encounter"]:
        search_attempts = (
            (f"name.{locale}", f"Error during search with name.{locale}"),
            ("name", "Error during search with name"),
        )
    else:
        search_attempts = ((f"name.{locale}", "Error during search"),)

    ambiguous_candidates = []
    for name_field, error_prefix in search_attempts:
        headers = {"Authorization": f"Bearer {blizzard_token or access_token}"}
        params = {**base_params, name_field: stripped_term}
        try:
            results = _search_request(url, params, headers)
            analysis = _analyze_search_results(results, stripped_term)
            if analysis["id"] is not None:
                search_cache[key] = analysis["id"]
                return {**analysis, "error_kind": None}
            if analysis["status"] == "ambiguous" and not ambiguous_candidates:
                ambiguous_candidates = analysis["candidates"]
        except Exception as e:
            print(f"{error_prefix}: {redact_secrets(e)}")
            if get_last_error_kind() in ("auth", "rate_limit"):
                break

    if ambiguous_candidates:
        _record_ambiguous_matches(ambiguous_candidates)
        return {"status": "ambiguous", "id": None, "candidates": ambiguous_candidates, "error_kind": None}
    err_kind = get_last_error_kind()
    if err_kind:
        return {"status": "error", "id": None, "candidates": [], "error_kind": err_kind}
    return {"status": "not_found", "id": None, "candidates": [], "error_kind": None}


def search_blizzard(search_term, entity_type, access_token):
    """Search by name and return the chosen entity ID, or None.

    entity_type is the Blizzard search path piece, such as "item" or "quest".
    Quest, achievement, and encounter name search tries `name.<locale>` first
    and then plain `name`. Other types try `name.<locale>` only.

    Famous items skip the network. Later repeats use search_cache.
    Ambiguous multi-match searches return None and record candidates in the
    request-scoped LookupState so handlers can ask the user to clarify.
    """
    return search_blizzard_detailed(search_term, entity_type, access_token)["id"]


def _get_entity_data(entity_type, entity_id, access_token):
    """Fetch one static entity document and remember it in data_cache.

    Static data (items, mounts, and so on) rarely changes, so a bounded TTL
    in-process cache is enough. Item IDs may arrive as 19019 or "19019";
    both must share one cache key or the same item is downloaded twice.

    On any request or JSON error, print a sanitized line and return None.
    """
    _reset_lookup_state()

    if entity_type == "item":
        cache_id = int(str(entity_id).strip()) if str(entity_id).strip().isdigit() else entity_id
    else:
        cache_id = entity_id
    key = (entity_type, cache_id)
    cached = data_cache.get(key)
    if cached is not None:
        return cached

    url = f"{_api_base_url()}/{entity_type}/{entity_id}"
    params = {"namespace": _static_namespace(), "locale": _blizzard_locale()}
    try:
        response = _authorized_get(url, params, access_token)
        data = response.json()
        if not isinstance(data, dict):
            print(f"Error getting {entity_type.replace('-', ' ')} data: expected a JSON object")
            return None
        data_cache[key] = data
        return data
    except Exception as e:
        print(f"Error getting {entity_type.replace('-', ' ')} data: {redact_secrets(e)}")
        return None


def get_item_data(item_id, access_token):
    """Fetches data for a specific item using the access token."""
    return _get_entity_data("item", item_id, access_token)


def get_creature_data(creature_id, access_token):
    """Fetches data for a specific creature using the access token."""
    return _get_entity_data("creature", creature_id, access_token)


def get_quest_data(quest_id, access_token):
    """Fetches data for a specific quest using the access token."""
    return _get_entity_data("quest", quest_id, access_token)


def get_mount_data(mount_id, access_token):
    """Fetches data for a specific mount using the access token."""
    return _get_entity_data("mount", mount_id, access_token)


def get_achievement_data(achievement_id, access_token):
    """Fetches data for a specific achievement using the access token."""
    return _get_entity_data("achievement", achievement_id, access_token)


def get_spell_data(spell_id, access_token):
    """Fetches data for a specific spell using the access token."""
    return _get_entity_data("spell", spell_id, access_token)


def get_journal_instance_data(instance_id, access_token):
    """Fetches data for a specific journal instance (raid or dungeon) using the access token."""
    return _get_entity_data("journal-instance", instance_id, access_token)


def get_reputation_faction_data(faction_id, access_token):
    """Fetches data for a specific reputation faction using the access token."""
    return _get_entity_data("reputation-faction", faction_id, access_token)


def get_title_data(title_id, access_token):
    """Fetches data for a specific title using the access token."""
    return _get_entity_data("title", title_id, access_token)


def get_toy_data(toy_id, access_token):
    """Fetches data for a specific toy using the access token."""
    return _get_entity_data("toy", toy_id, access_token)


def get_pet_data(pet_id, access_token):
    """Fetches data for a specific battle pet using the access token."""
    return _get_entity_data("pet", pet_id, access_token)


def get_heirloom_data(heirloom_id, access_token):
    """Fetches data for a specific heirloom using the access token."""
    return _get_entity_data("heirloom", heirloom_id, access_token)


def get_wow_token_price(access_token):
    """Fetch the current WoW Token gold price, cached for a short TTL.

    Uses the dynamic namespace because this number changes. A missing,
    zero, or non-numeric price is rejected so the bot never reports 0 gold.
    If the system clock jumps backward, elapsed time is treated as invalid
    and the price is fetched again.
    """
    _reset_lookup_state()

    now = time.time()
    with _wow_token_lock:
        if wow_token_cache["data"] is not None and 0 <= (now - wow_token_cache["timestamp"]) < WOW_TOKEN_CACHE_TTL_SECONDS:
            return wow_token_cache["data"]

    url = f"{_api_base_url()}/token/"
    params = {"namespace": _dynamic_namespace(), "locale": _blizzard_locale()}
    try:
        response = _authorized_get(url, params, access_token)
        data = response.json()
        if not isinstance(data, dict):
            print("Error: Invalid WoW Token response payload")
            return None
        price_in_copper = data.get("price")
        if not isinstance(price_in_copper, (int, float)) or price_in_copper <= 0:
            print("Error: Invalid or missing price in WoW Token response")
            return None
        price_in_gold = int(price_in_copper) // 10000
        result = {"price": price_in_gold, "raw_data": data}
        with _wow_token_lock:
            wow_token_cache["data"] = result
            wow_token_cache["timestamp"] = now
        return result
    except Exception as e:
        print(f"Error getting WoW Token price: {redact_secrets(e)}")
        return None


# How many name matches from a static index may be fetched in one lookup.
# Specializations such as "Frost" exist on more than one class.
MAX_INDEX_MATCHES = 5
# Reputation-tier index entries often have IDs and no names. This is a
# safety cap, not the default fetch count. Common queries stop as soon as
# they have enough official data.
MAX_REPUTATION_TIER_DOCS = 40

_GENERIC_REPUTATION_TERMS = frozenset({
    "",
    "reputation",
    "reputation levels",
    "reputation level",
    "reputation tiers",
    "standings",
    "standing",
    "levels",
    "classic",
    "classic reputation",
    "classic standings",
})


def _get_static_document(path, cache_key, access_token):
    """GET a static Game Data document and remember it in data_cache.

    path is the piece after /data/wow/, such as playable-race/index.
    cache_key is the data_cache tuple. Returns a dict, or None on HTTP,
    JSON, or type errors so handlers can show a not-found or error message.
    """
    _reset_lookup_state()

    cached = data_cache.get(cache_key)
    if cached is not None:
        return cached

    url = f"{_api_base_url()}/{path}"
    params = {"namespace": _static_namespace(), "locale": _blizzard_locale()}
    try:
        response = _authorized_get(url, params, access_token)
        data = response.json()
        if not isinstance(data, dict):
            print(f"Error getting {path.replace('-', ' ')} data: expected a JSON object")
            return None
        data_cache[cache_key] = data
        return data
    except Exception as e:
        print(f"Error getting {path.replace('-', ' ')} data: {redact_secrets(e)}")
        return None


def get_index_data(entity_type, access_token):
    """Fetch /data/wow/{entity_type}/index and cache it as static data."""
    if not entity_type or not isinstance(entity_type, str):
        return None
    return _get_static_document(f"{entity_type}/index", (entity_type, "index"), access_token)


def _entry_name(entry):
    """Return a display name string from an index/detail entry, or None."""
    if not isinstance(entry, dict):
        return None
    name = entry.get("name")
    if isinstance(name, str) and name.strip():
        return name
    if isinstance(name, dict):
        localized = name.get("en_US")
        if isinstance(localized, str) and localized.strip():
            return localized
        for value in name.values():
            if isinstance(value, str) and value.strip():
                return value
    return None


def _iter_named_index_entries(payload):
    """Yield dicts that have both id and name from a Blizzard index document."""
    if isinstance(payload, dict):
        if "id" in payload and _entry_name(payload) is not None:
            yield payload
        for key, value in payload.items():
            if key in ("_links", "key", "href"):
                continue
            yield from _iter_named_index_entries(value)
    elif isinstance(payload, list):
        for item in payload:
            yield from _iter_named_index_entries(item)


def _iter_index_ids(payload):
    """Yield id values from an index document, including nameless entries."""
    if isinstance(payload, dict):
        if "id" in payload:
            yield payload["id"]
        for key, value in payload.items():
            if key in ("_links", "key", "href"):
                continue
            yield from _iter_index_ids(value)
    elif isinstance(payload, list):
        for item in payload:
            yield from _iter_index_ids(item)


def _unique_ids(ids, limit=MAX_INDEX_MATCHES):
    """Preserve first-seen order and cap how many IDs are returned."""
    unique = []
    seen = set()
    for entity_id in ids:
        if entity_id in seen:
            continue
        seen.add(entity_id)
        unique.append(entity_id)
        if len(unique) >= limit:
            break
    return unique


def _singularize_query(query):
    """Return light English plural foldings of a lowercase query.

    Exact official names are tried first by the caller. These alternatives
    only help when the user typed a common plural such as Night Elves or
    Dwarves. Irregular endings are tried before a trailing 's' so
    'night elves' becomes 'night elf', not 'night elve'.
    """
    if not query:
        return []

    candidates = []
    if query.endswith("elves"):
        candidates.append(query[:-5] + "elf")
    if query.endswith("dwarves"):
        candidates.append(query[:-7] + "dwarf")
    if query.endswith("s") and len(query) > 3:
        candidates.append(query[:-1])

    unique = []
    seen = set()
    for candidate in candidates:
        folded = candidate.strip()
        if not folded or folded == query or folded in seen:
            continue
        seen.add(folded)
        unique.append(folded)
    return unique


def _match_index_ids(index_data, search_term, limit=MAX_INDEX_MATCHES):
    """Choose official IDs whose names match a natural-language query.

    Order of preference:
    1. Exact case-insensitive name.
    2. Exact name after a light English plural folding.
    3. An index name contained in the query (so 'Human race' hits Human).
    4. The query contained in an index name.
    """
    if not index_data or not search_term or not isinstance(search_term, str):
        return []

    query = search_term.strip().lower()
    if not query:
        return []

    entries = []
    seen_pairs = set()
    for entry in _iter_named_index_entries(index_data):
        name = _entry_name(entry)
        entity_id = entry.get("id")
        pair = (entity_id, name)
        if name is None or entity_id is None or pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        entries.append((entity_id, name))

    def exact(candidate):
        return [entity_id for entity_id, name in entries if name.lower() == candidate]

    ids = exact(query)
    if not ids:
        for candidate in _singularize_query(query):
            ids = exact(candidate)
            if ids:
                break
    if not ids:
        contained = [
            (entity_id, name)
            for entity_id, name in entries
            if len(name) >= 3 and name.lower() in query
        ]
        contained.sort(key=lambda item: len(item[1]), reverse=True)
        ids = [entity_id for entity_id, _name in contained]
    if not ids:
        ids = [entity_id for entity_id, name in entries if query in name.lower()]
    return _unique_ids(ids, limit=limit)


def lookup_static_ids(search_term, entity_type, access_token):
    """Resolve a display name to official IDs using a cached static index.

    Used when Blizzard does not offer a Search API for that entity family.
    Returns a list of IDs, possibly empty. Does not cache when the index
    document itself failed to load.
    """
    if not search_term or not isinstance(search_term, str) or not entity_type:
        return []

    normalized_term = search_term.strip().lower()
    if not normalized_term:
        return []

    cache_key = ("index-lookup", entity_type, normalized_term)
    cached = search_cache.get(cache_key)
    if cached is not None:
        return list(cached) if isinstance(cached, list) else []

    index_data = get_index_data(entity_type, access_token)
    if not index_data:
        return []
    ids = _match_index_ids(index_data, search_term)
    search_cache[cache_key] = ids
    return ids


def list_index_names(entity_type, access_token):
    """Return official names from a static index, or None if it cannot be loaded."""
    index_data = get_index_data(entity_type, access_token)
    if not index_data:
        return None
    names = []
    seen = set()
    for entry in _iter_named_index_entries(index_data):
        name = _entry_name(entry)
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def lookup_journal_encounter_ids(search_term, access_token):
    """Resolve a boss/encounter name via Search, then the encounter index."""
    outcome = search_blizzard_detailed(search_term, "journal-encounter", access_token)
    if outcome["id"] is not None:
        return [outcome["id"]]
    if outcome["status"] in ("ambiguous", "error"):
        return []
    return lookup_static_ids(search_term, "journal-encounter", blizzard_token or access_token)


def get_journal_encounter_data(encounter_id, access_token):
    """Fetches data for a specific dungeon-journal encounter using the access token."""
    return _get_entity_data("journal-encounter", encounter_id, access_token)


def get_journal_expansion_data(expansion_id, access_token):
    """Fetches data for a specific journal expansion using the access token."""
    return _get_entity_data("journal-expansion", expansion_id, access_token)


def get_playable_race_data(race_id, access_token):
    """Fetches data for a specific playable race using the access token."""
    return _get_entity_data("playable-race", race_id, access_token)


def get_playable_class_data(class_id, access_token):
    """Fetches data for a specific playable class using the access token."""
    return _get_entity_data("playable-class", class_id, access_token)


def get_playable_specialization_data(spec_id, access_token):
    """Fetches data for a specific playable specialization using the access token."""
    return _get_entity_data("playable-specialization", spec_id, access_token)


def get_profession_data(profession_id, access_token):
    """Fetches data for a specific profession using the access token."""
    return _get_entity_data("profession", profession_id, access_token)


def get_profession_skill_tier_data(profession_id, skill_tier_id, access_token):
    """Fetches one profession skill-tier document using the access token."""
    profession_text = str(profession_id).strip()
    tier_text = str(skill_tier_id).strip()
    cache_profession = int(profession_text) if profession_text.isdigit() else profession_id
    cache_tier = int(tier_text) if tier_text.isdigit() else skill_tier_id
    return _get_static_document(
        f"profession/{profession_id}/skill-tier/{skill_tier_id}",
        ("profession-skill-tier", (cache_profession, cache_tier)),
        access_token,
    )


def get_item_set_data(item_set_id, access_token):
    """Fetches data for a specific item set using the access token."""
    return _get_entity_data("item-set", item_set_id, access_token)


def get_quest_area_data(quest_area_id, access_token):
    """Fetches data for a specific quest area using the access token."""
    return _get_entity_data("quest/area", quest_area_id, access_token)


def get_quest_category_data(quest_category_id, access_token):
    """Fetches data for a specific quest category using the access token."""
    return _get_entity_data("quest/category", quest_category_id, access_token)


def get_quest_type_data(quest_type_id, access_token):
    """Fetches data for a specific quest type using the access token."""
    return _get_entity_data("quest/type", quest_type_id, access_token)


def get_creature_family_data(family_id, access_token):
    """Fetches data for a specific creature family using the access token."""
    return _get_entity_data("creature-family", family_id, access_token)


def get_creature_type_data(type_id, access_token):
    """Fetches data for a specific creature type using the access token."""
    return _get_entity_data("creature-type", type_id, access_token)


def get_reputation_tiers_data(tiers_id, access_token):
    """Fetches one reputation-tiers document using the access token."""
    return _get_entity_data("reputation-tiers", tiers_id, access_token)


def get_entity_media(media_type, entity_id, access_token):
    """Fetch official media metadata for an entity. Does not download assets."""
    if not media_type or not isinstance(media_type, str):
        return None
    return _get_entity_data(f"media/{media_type}", entity_id, access_token)


def with_official_media(data, media_type, entity_id, access_token):
    """Copy entity data and attach official_media when Blizzard has assets.

    The cached entity document is left unchanged. Media failures are ignored
    so a missing icon does not hide the structured record.
    """
    if not isinstance(data, dict):
        return data
    media = get_entity_media(media_type, entity_id, access_token)
    if not media:
        return data
    combined = dict(data)
    combined["official_media"] = media
    return combined


def _is_classic_reputation_set(document):
    """True when a tiers document includes the classic Hated and Exalted names."""
    names = set()
    for tier in document.get("tiers") or []:
        if isinstance(tier, dict) and isinstance(tier.get("name"), str):
            names.add(tier["name"].lower())
    return "hated" in names and "exalted" in names


def _reputation_tier_summary(document):
    """Project official standing names from one reputation-tiers document."""
    standings = []
    for tier in document.get("tiers") or []:
        if isinstance(tier, dict) and isinstance(tier.get("name"), str):
            standings.append(tier["name"])
    faction = document.get("faction")
    faction_name = faction.get("name") if isinstance(faction, dict) else None
    return {
        "id": document.get("id"),
        "name": document.get("name"),
        "faction": faction_name,
        "standings": standings,
    }


def _reputation_document_matches(document, query):
    """True when query matches a faction, system, or standing name in the document."""
    names = []
    if isinstance(document.get("name"), str):
        names.append(document["name"])
    faction = document.get("faction")
    if isinstance(faction, dict) and isinstance(faction.get("name"), str):
        names.append(faction["name"])
    for tier in document.get("tiers") or []:
        if isinstance(tier, dict) and isinstance(tier.get("name"), str):
            names.append(tier["name"])
    for name in names:
        lowered = name.lower()
        if query == lowered or (len(name) >= 3 and (query in lowered or lowered in query)):
            return True
    return False


def _reputation_index_ids(access_token):
    """Return official reputation-tier IDs from the cached index, or None."""
    index_data = get_index_data("reputation-tiers", access_token)
    if not index_data:
        return None
    return _unique_ids(_iter_index_ids(index_data), limit=MAX_REPUTATION_TIER_DOCS)


def find_reputation_tiers(search_term, access_token):
    """Return official reputation standing data for a generic or named query.

    Detail documents are fetched one at a time from the official index and
    stop as soon as the query is satisfied. Generic standing questions stop
    at the classic Hated through Exalted set. Named queries stop at the
    first matching document.
    """
    ids = _reputation_index_ids(access_token)
    if not ids:
        return None

    query = search_term.strip().lower() if isinstance(search_term, str) else ""
    if query in _GENERIC_REPUTATION_TERMS:
        fetched = []
        classic = None
        for tiers_id in ids:
            data = get_reputation_tiers_data(tiers_id, access_token)
            if not data:
                continue
            fetched.append(data)
            if _is_classic_reputation_set(data):
                classic = data
                break
        if not fetched:
            return None
        standard = classic or fetched[0]
        others = [
            _reputation_tier_summary(doc)
            for doc in fetched
            if doc is not standard
        ]
        return {
            "standard_standings": standard,
            "other_reputation_systems": others,
        }

    matched = []
    for tiers_id in ids:
        data = get_reputation_tiers_data(tiers_id, access_token)
        if not data:
            continue
        if _reputation_document_matches(data, query):
            matched.append(data)
            break
    return matched or None


def maybe_matching_skill_tier(profession_data, search_term, access_token):
    """Fetch a skill-tier document when the query equals an official tier name.

    Profession detail already lists skill-tier names. A second request is only
    made when the user asked for that tier by name, because recipe lists are large.
    """
    if not isinstance(profession_data, dict) or not isinstance(search_term, str):
        return None
    query = search_term.strip().lower()
    if not query:
        return None
    profession_id = profession_data.get("id")
    for tier in profession_data.get("skill_tiers") or []:
        if not isinstance(tier, dict):
            continue
        name = _entry_name(tier)
        tier_id = tier.get("id")
        if name and tier_id is not None and name.lower() == query:
            return get_profession_skill_tier_data(profession_id, tier_id, access_token)
    return None

