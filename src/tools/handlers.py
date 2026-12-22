"""Turn a model's tool request into a text result.

A handler is a Python function the chat loop runs when the model names a
tool. Handlers never print the Loremaster's spoken reply. They return a
string. That string is stored as a tool message, then the model writes the
user-facing answer from it.

TOOL_HANDLERS is the dispatcher: tool name → function. The chat loop looks
up the name and calls the function with (arguments_dict, access_token).
"""
import src.api.blizzard as blizzard_api
from src.api.blizzard import (
    find_reputation_tiers,
    get_achievement_data,
    get_creature_data,
    get_creature_family_data,
    get_creature_type_data,
    get_heirloom_data,
    get_item_data,
    get_item_set_data,
    get_journal_encounter_data,
    get_journal_expansion_data,
    get_journal_instance_data,
    get_mount_data,
    get_pet_data,
    get_playable_class_data,
    get_playable_race_data,
    get_playable_specialization_data,
    get_profession_data,
    get_quest_area_data,
    get_quest_category_data,
    get_quest_data,
    get_quest_type_data,
    get_reputation_faction_data,
    get_spell_data,
    get_title_data,
    get_toy_data,
    get_wow_token_price,
    list_index_names,
    lookup_journal_encounter_ids,
    lookup_static_ids,
    maybe_matching_skill_tier,
    search_blizzard,
    with_official_media,
)


# Maximum length of a serialized tool result sent back to the model.
MAX_TOOL_RESULT_CHARS = 8000

_PRIORITY_DOCUMENT_KEYS = (
    "id",
    "name",
    "description",
    "faction",
    "playable_class",
    "instance",
    "type",
    "family",
    "quality",
    "level",
    "required_level",
    "item_class",
    "item_subclass",
    "skill_tiers",
    "tiers",
    "standings",
    "standard_standings",
    "other_reputation_systems",
    "official_media",
    "official_group_kind",
    "official_skill_tier",
)


def _summarize_large_payload(value, depth=0):
    """Compact an oversized Blizzard document while keeping id, name, and key fields."""
    if depth > 3:
        text = str(value)
        return text[:120] + "..." if len(text) > 120 else value
    if isinstance(value, str):
        return value[:200] + "..." if len(value) > 200 else value
    if isinstance(value, list):
        items = [_summarize_large_payload(item, depth + 1) for item in value[:10]]
        if len(value) > 10:
            items.append(f"... ({len(value) - 10} more entries omitted)")
        return items
    if isinstance(value, dict):
        summary = {}
        for key in _PRIORITY_DOCUMENT_KEYS:
            if key in value:
                summary[key] = _summarize_large_payload(value[key], depth + 1)
        extra_count = 0
        for key, item_val in value.items():
            if key in summary or key in ("_links", "key", "href"):
                continue
            if extra_count >= 6:
                break
            summary[key] = _summarize_large_payload(item_val, depth + 1)
            extra_count += 1
        return summary
    return value


def _cap_tool_result(prefix, payload, max_chars=MAX_TOOL_RESULT_CHARS):
    """Format prefix + payload and cap the result at max_chars when oversized."""
    full_text = f"{prefix}{payload}"
    if len(full_text) <= max_chars:
        return full_text
    compacted = _summarize_large_payload(payload)
    summary_text = f"{prefix}{compacted}"
    if len(summary_text) <= max_chars:
        return summary_text
    suffix = "... [truncated]"
    return summary_text[: max_chars - len(suffix)] + suffix


# Shared ending of the not-found message. The wording is strict on purpose:
# a small local model will invent lore unless the tool result forbids it.
_NOT_FOUND_SUFFIX = (
    "in the Blizzard API. You MUST tell the user that this exact entity could not be found "
    "in official records. You MUST NOT invent, fabricate, guess, or add any lore, stats, or "
    "story details from your own knowledge. Just admit we don't have the data and offer to "
    "talk about something else in Azeroth."
)


def _not_found(term, *, as_item_id=False):
    """Build the official not-found tool result for a name or numeric item ID."""
    label = f"item ID '{term}'" if as_item_id else f"'{term}'"
    return f"TOOL RESULT: NO OFFICIAL DATA FOUND for {label} {_NOT_FOUND_SUFFIX}"


def _unavailable(noun):
    """Tell the model the Blizzard login or network is down."""
    return f"The Blizzard API is currently unavailable, so I cannot look up {noun} information."


def _auth_failed(noun):
    """Tell the model Blizzard returned HTTP 401 rather than claiming the entity does not exist."""
    return (
        f"Blizzard API authentication failed (HTTP 401 Unauthorized), so I cannot look up "
        f"{noun} information right now. The Blizzard API is currently unavailable."
    )


def _rate_limited(noun):
    """Tell the model Blizzard rate-limited requests rather than claiming not found."""
    return (
        f"TOOL RESULT: BLIZZARD API RATE LIMITED (HTTP 429). I cannot look up {noun} "
        "information right now because Blizzard is temporarily throttling requests. "
        "Tell the user to wait a moment and try again. Do NOT invent lore or claim the record does not exist."
    )


def _temporary_failure(noun):
    """Tell the model Blizzard had a temporary timeout/5xx/network failure."""
    return (
        f"TOOL RESULT: BLIZZARD API TEMPORARILY UNAVAILABLE. A temporary network or server error "
        f"prevented looking up {noun} information right now. Tell the user Blizzard's API is "
        "temporarily unavailable and ask them to try again shortly. Do NOT invent lore or claim the record does not exist."
    )


def _ambiguous_matches(term, noun, candidates):
    """Build a strict clarification tool result listing official matching candidates."""
    formatted = []
    for entry in candidates[:5]:
        name = entry.get("name") or "Unknown"
        entity_id = entry.get("id")
        details = entry.get("details")
        if details:
            formatted.append(f"{name} (ID: {entity_id}, {details})")
        else:
            formatted.append(f"{name} (ID: {entity_id})")
    joined = "; ".join(formatted)
    return (
        f"TOOL RESULT: AMBIGUOUS MATCHES for '{term}'. Multiple official {noun} records matched in the "
        f"Blizzard API: {joined}. You MUST NOT guess which one the user meant or invent extra details. "
        "Politely list these exact official matches and ask the user which one they want to explore."
    )


def _not_found_or_auth_failed(term, noun, *, as_item_id=False, error_kind=None, ambiguous=None):
    """Return ambiguity, auth, rate-limit, temporary-error, or not-found text from request-scoped state."""
    candidates = ambiguous if ambiguous is not None else blizzard_api.get_last_ambiguous_matches()
    if candidates:
        return _ambiguous_matches(term, noun, candidates)
    kind = error_kind if error_kind is not None else blizzard_api.get_last_error_kind()
    if kind == "auth":
        return _auth_failed(noun)
    if kind == "rate_limit":
        return _rate_limited(noun)
    if kind == "temporary":
        return _temporary_failure(noun)
    return _not_found(term, as_item_id=as_item_id)


def _search_and_fetch(function_args, access_token, entity_type, fetch_fn, result_label, noun):
    """Shared path for name search → ID fetch → success, clarification, or error text.

    Most name-search tools do the same four steps. lookup_item and
    get_wow_token_price stay separate because they do not follow this
    search-by-name pattern. Index-backed tools use _index_search_and_fetch.
    """
    if not access_token:
        return _unavailable(noun)
    with blizzard_api.lookup_scope():
        search_term = function_args.get("search_term") if isinstance(function_args, dict) else None
        if (
            entity_type != "item"
            and isinstance(search_term, str)
            and search_term.strip().isdigit()
        ):
            direct_data = fetch_fn(int(search_term.strip()), blizzard_api.blizzard_token or access_token)
            if direct_data:
                return _cap_tool_result(f"{result_label} data received: ", direct_data)
            if blizzard_api.get_last_error_kind() is not None:
                return _not_found_or_auth_failed(search_term, noun)
        entity_id = search_blizzard(search_term, entity_type, access_token)
        if not entity_id:
            return _not_found_or_auth_failed(search_term, noun)
        data = fetch_fn(entity_id, blizzard_api.blizzard_token or access_token)
        if not data:
            return _not_found_or_auth_failed(search_term, noun)
        return _cap_tool_result(f"{result_label} data received: ", data)


def handle_search_creature(function_args, access_token):
    return _search_and_fetch(function_args, access_token, "creature", get_creature_data, "Creature", "creature")


def handle_lookup_item(function_args, access_token):
    """Look up one item by numeric ID only.

    Separate from search_item_by_name so a name like Thunderfury is never
    sent to the item-by-ID URL. Non-numeric values must not call the API.
    """
    if not access_token:
        return _unavailable("item")
    with blizzard_api.lookup_scope():
        if not isinstance(function_args, dict):
            return _not_found("None", as_item_id=True)
        item_id = function_args.get("item_id")
        if item_id is None or not str(item_id).strip() or not str(item_id).strip().isdigit():
            return _not_found(item_id, as_item_id=True)
        item_data = get_item_data(item_id, access_token)
        if not item_data:
            return _not_found_or_auth_failed(item_id, "item", as_item_id=True)
        return _cap_tool_result("Item data received: ", item_data)


def handle_search_item_by_name(function_args, access_token):
    """Look up an item by display name, never by numeric ID."""
    if not access_token:
        return _unavailable("item")
    if not isinstance(function_args, dict):
        return _not_found("None")
    search_term = function_args.get("search_term")
    if not search_term or not isinstance(search_term, str) or not search_term.strip():
        return _not_found(search_term)
    return _search_and_fetch(function_args, access_token, "item", get_item_data, "Item", "item")


def handle_search_quest_by_name(function_args, access_token):
    return _search_and_fetch(function_args, access_token, "quest", get_quest_data, "Quest", "quest")


def handle_search_mount_by_name(function_args, access_token):
    return _search_and_fetch(function_args, access_token, "mount", get_mount_data, "Mount", "mount")


def handle_search_achievement_by_name(function_args, access_token):
    return _search_and_fetch(function_args, access_token, "achievement", get_achievement_data, "Achievement", "achievement")


def handle_search_spell_by_name(function_args, access_token):
    return _search_and_fetch(function_args, access_token, "spell", get_spell_data, "Spell", "spell")


def handle_search_journal_instance_by_name(function_args, access_token):
    return _search_and_fetch(function_args, access_token, "journal-instance", get_journal_instance_data, "Journal instance", "journal instance")


def handle_search_faction_by_name(function_args, access_token):
    return _search_and_fetch(function_args, access_token, "reputation-faction", get_reputation_faction_data, "Faction", "faction")


def handle_search_title_by_name(function_args, access_token):
    return _search_and_fetch(function_args, access_token, "title", get_title_data, "Title", "title")


def handle_search_toy_by_name(function_args, access_token):
    return _search_and_fetch(function_args, access_token, "toy", get_toy_data, "Toy", "toy")


def handle_search_pet_by_name(function_args, access_token):
    return _search_and_fetch(function_args, access_token, "pet", get_pet_data, "Pet", "pet")


def handle_search_heirloom_by_name(function_args, access_token):
    return _search_and_fetch(function_args, access_token, "heirloom", get_heirloom_data, "Heirloom", "heirloom")


def _empty_search_term(function_args):
    """Return the raw search_term, or None when it is missing/blank."""
    if not isinstance(function_args, dict):
        return None
    search_term = function_args.get("search_term")
    if not search_term or not isinstance(search_term, str) or not search_term.strip():
        return None
    return search_term


def _format_payloads(result_label, payloads):
    """Turn one or more official documents into a single capped tool-result string."""
    if len(payloads) == 1:
        return _cap_tool_result(f"{result_label} data received: ", payloads[0])
    return _cap_tool_result(f"{result_label} data received ({len(payloads)} matches): ", payloads)


def _index_search_and_fetch(
    function_args,
    access_token,
    entity_type,
    fetch_fn,
    result_label,
    noun,
    *,
    media_type=None,
    resolve_ids=None,
    overview_terms=None,
):
    """Shared path for static-index name lookup → detail fetch.

    Some Blizzard families have no Search API. Those tools load the official
    index, match a name, then fetch the detail document. overview_terms lists
    generic phrases that should return the index name list instead of one entity.
    """
    if not access_token:
        return _unavailable(noun)
    with blizzard_api.lookup_scope():
        if not isinstance(function_args, dict):
            return _not_found("None")
        search_term = _empty_search_term(function_args)
        if search_term is None:
            return _not_found(function_args.get("search_term") if isinstance(function_args, dict) else None)

        if overview_terms and search_term.strip().lower() in overview_terms:
            names = list_index_names(entity_type, access_token)
            if not names:
                return _not_found_or_auth_failed(search_term, noun)
            return _cap_tool_result(f"{result_label} index received: ", names)

        resolver = resolve_ids or lookup_static_ids
        if resolver is lookup_static_ids:
            entity_ids = lookup_static_ids(search_term, entity_type, access_token)
        else:
            entity_ids = resolver(search_term, access_token)
        if not entity_ids:
            return _not_found_or_auth_failed(search_term, noun)

        payloads = []
        for entity_id in entity_ids:
            data = fetch_fn(entity_id, blizzard_api.blizzard_token or access_token)
            if not data:
                continue
            if media_type:
                data = with_official_media(data, media_type, entity_id, blizzard_api.blizzard_token or access_token)
            payloads.append(data)
        if not payloads:
            return _not_found_or_auth_failed(search_term, noun)
        return _format_payloads(result_label, payloads)


def handle_search_journal_encounter(function_args, access_token):
    return _index_search_and_fetch(
        function_args,
        access_token,
        "journal-encounter",
        get_journal_encounter_data,
        "Journal encounter",
        "journal encounter",
        resolve_ids=lookup_journal_encounter_ids,
    )


def handle_search_journal_expansion(function_args, access_token):
    return _index_search_and_fetch(
        function_args,
        access_token,
        "journal-expansion",
        get_journal_expansion_data,
        "Journal expansion",
        "journal expansion",
        overview_terms={"expansion", "expansions", "journal expansions"},
    )


def handle_search_playable_race(function_args, access_token):
    return _index_search_and_fetch(
        function_args,
        access_token,
        "playable-race",
        get_playable_race_data,
        "Playable race",
        "playable race",
        overview_terms={"race", "races", "playable race", "playable races"},
    )


def handle_search_playable_class(function_args, access_token):
    return _index_search_and_fetch(
        function_args,
        access_token,
        "playable-class",
        get_playable_class_data,
        "Playable class",
        "playable class",
        media_type="playable-class",
        overview_terms={"class", "classes", "playable class", "playable classes"},
    )


def handle_search_specialization(function_args, access_token):
    return _index_search_and_fetch(
        function_args,
        access_token,
        "playable-specialization",
        get_playable_specialization_data,
        "Specialization",
        "specialization",
        media_type="playable-specialization",
        overview_terms={"specialization", "specializations", "spec", "specs"},
    )


def handle_search_profession(function_args, access_token):
    """Look up a profession and attach media plus a matching skill-tier if named."""
    if not access_token:
        return _unavailable("profession")
    with blizzard_api.lookup_scope():
        if not isinstance(function_args, dict):
            return _not_found("None")
        search_term = _empty_search_term(function_args)
        if search_term is None:
            return _not_found(function_args.get("search_term"))
        if search_term.strip().lower() in {"profession", "professions"}:
            names = list_index_names("profession", access_token)
            if not names:
                return _not_found_or_auth_failed(search_term, "profession")
            return _cap_tool_result("Profession index received: ", names)

        profession_ids = lookup_static_ids(search_term, "profession", access_token)
        if not profession_ids:
            return _not_found_or_auth_failed(search_term, "profession")

        payloads = []
        for profession_id in profession_ids:
            current_token = blizzard_api.blizzard_token or access_token
            data = get_profession_data(profession_id, current_token)
            if not data:
                continue
            data = with_official_media(data, "profession", profession_id, blizzard_api.blizzard_token or current_token)
            skill_tier = maybe_matching_skill_tier(data, search_term, blizzard_api.blizzard_token or current_token)
            if skill_tier:
                data = dict(data)
                data["official_skill_tier"] = skill_tier
            payloads.append(data)
        if not payloads:
            return _not_found_or_auth_failed(search_term, "profession")
        return _format_payloads("Profession", payloads)


def handle_search_item_set(function_args, access_token):
    return _index_search_and_fetch(
        function_args,
        access_token,
        "item-set",
        get_item_set_data,
        "Item set",
        "item set",
    )


def handle_search_reputation_tiers(function_args, access_token):
    if not access_token:
        return _unavailable("reputation tiers")
    with blizzard_api.lookup_scope():
        if not isinstance(function_args, dict):
            return _not_found("None")
        search_term = _empty_search_term(function_args)
        if search_term is None:
            return _not_found(function_args.get("search_term"))
        data = find_reputation_tiers(search_term, access_token)
        if not data:
            return _not_found_or_auth_failed(search_term, "reputation tiers")
        return _cap_tool_result("Reputation tiers data received: ", data)


def handle_search_creature_family(function_args, access_token):
    """Resolve a creature family or creature type from the official indexes."""
    if not access_token:
        return _unavailable("creature family")
    with blizzard_api.lookup_scope():
        if not isinstance(function_args, dict):
            return _not_found("None")
        search_term = _empty_search_term(function_args)
        if search_term is None:
            return _not_found(function_args.get("search_term"))

        query = search_term.strip().lower()
        family_overview = {"creature family", "creature families", "pet family", "pet families", "families"}
        type_overview = {"creature type", "creature types", "types"}
        if query in family_overview:
            names = list_index_names("creature-family", access_token)
            return (
                _cap_tool_result("Creature family index received: ", names)
                if names
                else _not_found_or_auth_failed(search_term, "creature family")
            )
        if query in type_overview:
            names = list_index_names("creature-type", access_token)
            return (
                _cap_tool_result("Creature type index received: ", names)
                if names
                else _not_found_or_auth_failed(search_term, "creature type")
            )

        payloads = []
        first_error = None
        family_ids = lookup_static_ids(search_term, "creature-family", access_token)
        first_error = first_error or blizzard_api.get_last_error_kind()
        for family_id in family_ids:
            current_token = blizzard_api.blizzard_token or access_token
            data = get_creature_family_data(family_id, current_token)
            if data:
                payloads.append(with_official_media(data, "creature-family", family_id, blizzard_api.blizzard_token or current_token))
            else:
                first_error = first_error or blizzard_api.get_last_error_kind()
        type_ids = lookup_static_ids(search_term, "creature-type", blizzard_api.blizzard_token or access_token)
        first_error = first_error or blizzard_api.get_last_error_kind()
        for type_id in type_ids:
            data = get_creature_type_data(type_id, blizzard_api.blizzard_token or access_token)
            if data:
                payloads.append(data)
            else:
                first_error = first_error or blizzard_api.get_last_error_kind()
        if not payloads:
            return _not_found_or_auth_failed(search_term, "creature family", error_kind=first_error)
        return _format_payloads("Creature family or type", payloads)


def handle_search_quest_group(function_args, access_token):
    """Resolve a quest area, category, or type from the official indexes."""
    if not access_token:
        return _unavailable("quest group")
    with blizzard_api.lookup_scope():
        if not isinstance(function_args, dict):
            return _not_found("None")
        search_term = _empty_search_term(function_args)
        if search_term is None:
            return _not_found(function_args.get("search_term"))

        query = search_term.strip().lower()
        overview_map = {
            "quest area": ("quest/area", "Quest area"),
            "quest areas": ("quest/area", "Quest area"),
            "quest category": ("quest/category", "Quest category"),
            "quest categories": ("quest/category", "Quest category"),
            "quest type": ("quest/type", "Quest type"),
            "quest types": ("quest/type", "Quest type"),
        }
        if query in overview_map:
            entity_type, label = overview_map[query]
            names = list_index_names(entity_type, access_token)
            return (
                _cap_tool_result(f"{label} index received: ", names)
                if names
                else _not_found_or_auth_failed(search_term, "quest group")
            )

        lookups = (
            ("quest/area", get_quest_area_data, "Quest area"),
            ("quest/category", get_quest_category_data, "Quest category"),
            ("quest/type", get_quest_type_data, "Quest type"),
        )
        payloads = []
        labels = []
        first_error = None
        for entity_type, fetch_fn, label in lookups:
            ids = lookup_static_ids(search_term, entity_type, blizzard_api.blizzard_token or access_token)
            first_error = first_error or blizzard_api.get_last_error_kind()
            for entity_id in ids:
                data = fetch_fn(entity_id, blizzard_api.blizzard_token or access_token)
                if data:
                    payloads.append(data)
                    labels.append(label)
                else:
                    first_error = first_error or blizzard_api.get_last_error_kind()
        if not payloads:
            return _not_found_or_auth_failed(search_term, "quest group", error_kind=first_error)
        if len(payloads) == 1:
            return _cap_tool_result(f"{labels[0]} data received: ", payloads[0])
        labeled = [
            {**payload, "official_group_kind": label} if isinstance(payload, dict) else payload
            for payload, label in zip(payloads, labels)
        ]
        return _cap_tool_result(f"Quest group data received ({len(payloads)} matches): ", labeled)


# New families only. The current tools keep their own handlers.
# One later family = one row here + one schema row + one TOOL_HANDLERS entry.
# mode is "search" or "index". entity_type is the path piece after /data/wow/.
# detail_fetch is the shared document getter; the dispatcher passes entity_type.
_ENTITY_RESOLVER = {
    "decor": {
        "mode": "search",
        "entity_type": "decor",
        "detail_fetch": blizzard_api._get_entity_data,
        "result_label": "Decor",
        "noun": "decor",
    },
    "room": {
        "mode": "search",
        "entity_type": "room",
        "detail_fetch": blizzard_api._get_entity_data,
        "result_label": "Room",
        "noun": "room",
    },
    "achievement-category": {
        "mode": "index",
        "entity_type": "achievement-category",
        "detail_fetch": blizzard_api._get_entity_data,
        "result_label": "Achievement category",
        "noun": "achievement category",
    },
    "item-class": {
        "mode": "index",
        "entity_type": "item-class",
        "detail_fetch": blizzard_api._get_entity_data,
        "result_label": "Item class",
        "noun": "item class",
    },
    "item-appearance-set": {
        "mode": "index",
        "entity_type": "item-appearance/set",
        "detail_fetch": blizzard_api._get_entity_data,
        "result_label": "Item appearance set",
        "noun": "item appearance set",
    },
}


def _resolve_entity(entity_key, function_args, access_token):
    """Run one resolver row through the existing search or index handler."""
    spec = _ENTITY_RESOLVER[entity_key]
    entity_type = spec["entity_type"]
    detail_fetch = spec["detail_fetch"]

    def fetch_fn(entity_id, token):
        return detail_fetch(entity_type, entity_id, token)

    mode = spec["mode"]
    if mode == "search":
        return _search_and_fetch(
            function_args,
            access_token,
            entity_type,
            fetch_fn,
            spec["result_label"],
            spec["noun"],
        )
    if mode == "index":
        return _index_search_and_fetch(
            function_args,
            access_token,
            entity_type,
            fetch_fn,
            spec["result_label"],
            spec["noun"],
        )
    raise ValueError(f"Unknown resolver mode: {mode}")


def handle_search_decor(function_args, access_token):
    """Look up housing decor by name through the entity resolver."""
    return _resolve_entity("decor", function_args, access_token)


def handle_search_room(function_args, access_token):
    """Look up a player-housing room by name through the entity resolver."""
    return _resolve_entity("room", function_args, access_token)


def handle_search_achievement_category(function_args, access_token):
    """Look up an achievement category by name through the entity resolver."""
    return _resolve_entity("achievement-category", function_args, access_token)


def handle_search_item_class(function_args, access_token):
    """Look up an item class by name through the entity resolver."""
    return _resolve_entity("item-class", function_args, access_token)


def handle_search_item_appearance_set(function_args, access_token):
    """Look up an item appearance set by name through the entity resolver."""
    return _resolve_entity("item-appearance-set", function_args, access_token)


def handle_get_wow_token_price(function_args, access_token):
    """Return the current token price in gold, or a clear failure string."""
    if not access_token:
        return "The Blizzard API is currently unavailable, so I cannot look up the WoW Token price."
    with blizzard_api.lookup_scope():
        token_data = get_wow_token_price(access_token)
        if token_data and "price" in token_data:
            return f"WoW Token price received: Current price is {token_data['price']:,} gold."
        error_kind = blizzard_api.get_last_error_kind()
        if error_kind == "auth":
            return _auth_failed("WoW Token price")
        if error_kind == "rate_limit":
            return _rate_limited("WoW Token price")
        if error_kind == "temporary":
            return _temporary_failure("WoW Token price")
        return "Could not retrieve current WoW Token price."


# TOOL_HANDLERS dictionary: maps tool names to handler functions
TOOL_HANDLERS = {
    "search_creature": handle_search_creature,
    "lookup_item": handle_lookup_item,
    "search_item_by_name": handle_search_item_by_name,
    "search_quest_by_name": handle_search_quest_by_name,
    "search_mount_by_name": handle_search_mount_by_name,
    "search_achievement_by_name": handle_search_achievement_by_name,
    "search_spell_by_name": handle_search_spell_by_name,
    "search_journal_instance_by_name": handle_search_journal_instance_by_name,
    "search_faction_by_name": handle_search_faction_by_name,
    "search_title_by_name": handle_search_title_by_name,
    "search_toy_by_name": handle_search_toy_by_name,
    "search_pet_by_name": handle_search_pet_by_name,
    "search_heirloom_by_name": handle_search_heirloom_by_name,
    "search_journal_encounter": handle_search_journal_encounter,
    "search_journal_expansion": handle_search_journal_expansion,
    "search_playable_race": handle_search_playable_race,
    "search_playable_class": handle_search_playable_class,
    "search_specialization": handle_search_specialization,
    "search_profession": handle_search_profession,
    "search_item_set": handle_search_item_set,
    "search_reputation_tiers": handle_search_reputation_tiers,
    "search_creature_family": handle_search_creature_family,
    "search_quest_group": handle_search_quest_group,
    "get_wow_token_price": handle_get_wow_token_price,
    "search_decor": handle_search_decor,
    "search_room": handle_search_room,
    "search_achievement_category": handle_search_achievement_category,
    "search_item_class": handle_search_item_class,
    "search_item_appearance_set": handle_search_item_appearance_set,
}
