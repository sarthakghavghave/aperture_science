from ddgs import DDGS


class WebSearcher:
    def search(self, query: str, max_results: int = 5) -> str:
        print(f"[WebSearch] Searching Internet...", flush=True)
        q = query.strip()
        if not q:
            return "Search query cannot be empty."

        limit = max(1, min(int(max_results), 8))
        try:
            with DDGS() as ddgs:
                results = list(ddgs.text(q, max_results=limit))
        except Exception as exc:
            return f"Web search failed: {exc}"

        if not results:
            return f"No web results found for '{q}'."

        lines: list[str] = []
        for idx, item in enumerate(results, start=1):
            title = (item.get("title") or "Untitled").strip()
            snippet = (item.get("body") or "").strip()
            url = (item.get("href") or "").strip()
            lines.append(f"{idx}. {title}\n   Summary: {snippet}\n   Source: {url}")

        return "\n".join(lines)


def build_web_search_tools() -> list:
    searcher = WebSearcher()
    def web_search(query: str, max_results: int = 5) -> str:
        """Search the internet for current facts, research topics, documentation,
        or learning questions. Use this when up-to-date or external information is needed.
        """
        return searcher.search(query=query, max_results=max_results)

    return [web_search]