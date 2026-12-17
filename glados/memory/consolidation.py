from .store import MemoryStore


def build_handoff_prompt(recent_turns: list[tuple[str, str]]) -> str:
    """Ask the model for a concise plain-text handoff summary before exit."""
    formatted = "\n".join(f"User: {u}\nGLaDOS: {a}" for u, a in recent_turns[-6:])
    return (
        "Write a brief plain-text handoff summary (2 to 3 short sentences max) in first person speech,"
        "capturing the current context, active goals, and where we left off so our next session can "
        "continue seamlessly. No markdown, bullets, emojis, or extra commentary.\n\n"
        f"{formatted}"
    )


def fallback_handoff_summary(recent_turns: list[tuple[str, str]]) -> str:
    if not recent_turns:
        return ""
    tail = recent_turns[-2:]
    return " | ".join(
        f"User said '{u[:60]}' and GLaDOS replied '{a[:80]}'" for u, a in tail
    )


def save_session_handoff(
    store: MemoryStore,
    chat,
    recent_turns: list[tuple[str, str]],
) -> str:
    if not recent_turns:
        return ""

    summary = ""
    try:
        prompt = build_handoff_prompt(recent_turns)
        response = chat.send_message(prompt)
        summary = (response.text or "").strip()
    except Exception:
        summary = ""

    if not summary:
        summary = fallback_handoff_summary(recent_turns)

    store.save_handoff(summary)
    return summary