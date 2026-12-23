"""Offline synthetic comparison. From root: python -m scripts.measure_context
Requires optional dev-only tiktoken and cached o200k_base vocabulary.
Counts serialized JSON, not provider-specific chat framing or output.
"""
import json
import tiktoken
from src import bot, config
from src.tools.handlers import _cap_tool_result

enc = tiktoken.get_encoding("o200k_base")


def tokens(obj):
    return len(enc.encode_ordinary(json.dumps(obj, separators=(",", ":"))))


user_msg = '{"role":"user","content":"Tell me about Thunderfury"}'
small_tool = "Item data received: " + str({
    "id": 19019,
    "name": "Thunderfury, Blessed Blade of the Windseeker",
    "quality": {"type": "LEGENDARY", "name": "Legendary"},
    "level": 80,
    "required_level": 60,
    "item_class": {"name": "Weapon"},
    "item_subclass": {"name": "Sword"},
    "inventory_type": {"name": "One-Hand"},
    "is_equippable": True,
    "is_stackable": False,
    "purchase_price": 0,
    "sell_price": 173096,
})
medium_tool = "Journal encounter data received: " + str({
    "id": 1103,
    "name": "Professor Putricide",
    "description": "The mastermind behind the Scourge's plague development in Icecrown Citadel, Professor Putricide oversees the Plagueworks wing and unleashes unstable concoctions, oozes, and abominations against intruders.",
    "instance": {"id": 758, "name": "Icecrown Citadel"},
    "creatures": [
        {"id": 36678, "name": "Professor Putricide"},
        {"id": 37697, "name": "Volatile Ooze"},
        {"id": 37562, "name": "Gas Cloud"},
    ],
    "items": [{"id": 50000 + i, "item": {"name": f"Icecrown Plagueworks Relic {i}"}} for i in range(12)],
    "sections": [
        {"id": 1, "title": "Stage One: Festergut and Rotface's Master", "body_text": "Professor Putricide creates Slime Puddles and summons Volatile Oozes and Gas Clouds while experimenting with mutagenic compounds."},
        {"id": 2, "title": "Stage Two: 80% Health", "body_text": "Professor Putricide drinks a concoction, sprouting tentacles and throwing Malleable Goo and Choking Gas Bombs."},
        {"id": 3, "title": "Stage Three: 35% Health", "body_text": "Professor Putricide mutates into an abomination, inflicting Mutated Plague on his current target."},
    ],
})
profession = {
    "id": 164, "name": "Blacksmithing",
    "skill_tiers": [{"id": i, "name": f"Expansion {i} Blacksmithing"} for i in range(10)],
    "description": "Forge weapons and plate armor from ore and bars. " * 20,
    "recipes": [f"Recipe {i}: " + ("X" * 180) for i in range(25)],
}

assistant_tc = json.dumps({
    "role": "assistant", "content": None,
    "tool_calls": [{"id": "call_001", "type": "function", "function": {"name": "search_item_by_name", "arguments": '{"search_term": "Thunderfury"}'}}]
}, separators=(",", ":"))
typical_reply = (
    "Ah, gather close by the fire! According to the official Blizzard records, "
    "Thunderfury, Blessed Blade of the Windseeker (Item ID 19019) is a Legendary "
    "One-Hand Sword with item level 80 and required level 60. The archives don't "
    "list its drop story here, so I won't embellish beyond the record!"
)
assistant_final = json.dumps({"role": "assistant", "content": typical_reply}, separators=(",", ":"))


def lookup(result, count, prefix):
    call = json.loads(assistant_tc)
    base = call["tool_calls"][0]
    call["tool_calls"] = [{**base, "id": f"{prefix}_{i}"} for i in range(count)]
    return [call] + [{"role": "tool", "content": result, "tool_call_id": c["id"]}
                     for c in call["tool_calls"]]


for compact in (False, True):
    tools = bot.COMPACT_TOOL_SCHEMAS if compact else bot.TOOL_SCHEMAS
    prompt = config.COMPACT_SYSTEM_PROMPT if compact else config.SYSTEM_PROMPT
    capped = _cap_tool_result("Profession data received: ", profession, 3500 if compact else 8000)
    print("Compact" if compact else "Standard", "tools", tokens(tools), "prompt", tokens(prompt))
    for label, result, prior, count in [
        ("small", small_tool, 0, 1), ("medium", medium_tool, 0, 1),
        ("profession", capped, 0, 1), ("three prior", medium_tool, 3, 1),
        ("six prior", medium_tool, 6, 1), ("three tools", medium_tool, 0, 3),
        ("five tools", medium_tool, 0, 5),
    ]:
        history = []
        for i in range(prior):
            history.extend([json.loads(user_msg), *lookup(medium_tool, 1, str(i)), json.loads(assistant_final)])
        if compact:
            history = bot._compact_prior(bot.trim_history(history, 4))
        msgs = [{"role": "system", "content": prompt}, *history, json.loads(user_msg)]
        first = tokens(dict(messages=msgs, tools=tools, tool_choice="required"))
        second = tokens(dict(messages=msgs + lookup(result, count, "current")))
        print(label, first, second, first + second)
