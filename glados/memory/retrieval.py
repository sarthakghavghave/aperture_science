from .store import MemoryStore


def build_startup_context(store: MemoryStore, max_dynamic_items: int = 12) -> str:
    """Compact single-context seed injected once when starting/resuming a session."""
    perm = store.load_permanent()
    dynamic_items = store.load_dynamic()[-max_dynamic_items:]
    handoff = store.get_handoff()

    lines: list[str] = ["[CONTINUITY & MEMORY SNAPSHOT]"]

    user_info = perm.get("user", {})
    rel_info = perm.get("relationship", {})
    caps = perm.get("capabilities", [])

    if user_info:
        name = user_info.get("name", "User")
        nicknames = ", ".join(user_info.get("nick_names", []))
        personality = user_info.get("personality", "")
        loves = ", ".join(user_info.get("loves", []))
        notes = "; ".join(user_info.get("notes", []))

        user_parts = [f"Name: {name}"]
        if nicknames:
            user_parts.append(f"Playful nicknames/roasts: {nicknames}")
        if personality:
            user_parts.append(f"Traits: {personality}")
        if loves:
            user_parts.append(f"Interests: {loves}")
        if notes:
            user_parts.append(f"Notes: {notes}")
        lines.append("Permanent User -> " + " | ".join(user_parts))

    if rel_info:
        lines.append(f"Permanent Bond -> {rel_info.get('dynamic', rel_info)}")

    if caps:
        lines.append("Permanent Capabilities -> " + "; ".join(caps))

    if dynamic_items:
        dyn_str = " | ".join(
            f"{d.get('key')}: {d.get('value')}" for d in dynamic_items
        )
        lines.append(f"Dynamic State -> {dyn_str}")
    else:
        lines.append("Dynamic State -> None yet.")

    if handoff:
        lines.append(f"Where We Left Off -> {handoff}")

    return "\n".join(lines)


def search_memories(store: MemoryStore, query: str) -> list[dict]:
    """On-demand lookup across permanent & dynamic memory when GLaDOS needs specifics."""
    q = query.lower().strip()
    terms = [t for t in q.split() if len(t) > 2] or [q]
    matches: list[dict] = []

    for item in store.load_dynamic():
        haystack = f"{item.get('key', '')} {item.get('value', '')} {item.get('category', '')}".lower()
        if any(t in haystack for t in terms):
            matches.append({"layer": "dynamic", **item})

    perm = store.load_permanent()
    perm_text = str(perm).lower()
    if any(t in perm_text for t in terms):
        matches.append({"layer": "permanent", "data": perm})

    return matches