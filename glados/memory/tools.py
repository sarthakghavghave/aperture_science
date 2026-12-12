from .retrieval import search_memories
from .store import MemoryStore


def build_memory_tools(store: MemoryStore) -> list:
    """Return autonomous tool functions bound to the given MemoryStore."""

    def recall_memory(query: str) -> str:
        """Search persistent permanent and dynamic memory for past missions, goals,
        user preferences, or stored facts whenever the user references something
        not already obvious in the current conversation.
        """
        matches = search_memories(store, query)
        if not matches:
            return f"No stored memory matched '{query}'."
        return str(matches)

    def save_memory(key: str, value: str, category: str = "goal") -> str:
        """Save or update a concise dynamic memory item when the user mentions a new
        mission, project goal, preference, vessel detail, or important fact worth
        remembering across restarts. Keep values short and factual.
        """
        item = store.upsert_dynamic_item(key=key, value=value, category=category)
        return f"Saved dynamic memory '{item['key']}': {item['value']}"

    def forget_memory(key: str) -> str:
        """Delete an outdated, completed, or incorrect dynamic memory item by key
        when the user says a goal is done, changed, or should be forgotten.
        """
        removed = store.forget_dynamic_item(key=key)
        if removed:
            return f"Removed dynamic memory '{key}'."
        return f"No dynamic memory found with key '{key}'."

    return [recall_memory, save_memory, forget_memory]