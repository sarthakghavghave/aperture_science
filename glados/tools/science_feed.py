import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any
from pathlib import Path
from html import unescape
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from ..storage.supabase_store import load_doc

DEFAULT_FEEDS_CONFIG: dict[str, Any] = {
    "default_source": "all",
    "feeds": {
        "space": {
            "name": "Space.com",
            "url": "https://www.space.com/feeds/all",
            "category": "space",
        }
    },
}


def _strip_html(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()

def _parse_pub_date(date_str: str) -> datetime | None:
    if not date_str:
        return None

    try:
        dt = parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone()
    except (ValueError, TypeError, OverflowError):
        pass

    try:
        dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone()
    except (ValueError, TypeError, OverflowError):
        return None

def _extract_entries_from_xml(xml_bytes: bytes, source_label: str) -> list[dict[str, str]]:
    root = ET.fromstring(xml_bytes)
    entries: list[dict[str, str]] = []

    # RSS 2.0 (<item>)
    for item in root.findall(".//item"):
        title = _strip_html(item.findtext("title") or "")
        desc = _strip_html(
            item.findtext("description")
            or item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
            or ""
        )
        pub_date = _strip_html(item.findtext("pubDate") or "")
        if title or desc:
            entries.append(
                {
                    "source": source_label,
                    "title": title or "Untitled",
                    "summary": desc,
                    "date": pub_date,
                }
            )

    if entries:
        return entries

    # Atom (<entry>) fallback for broader science feeds
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall(".//atom:entry", ns):
        title = _strip_html(entry.findtext("atom:title", namespaces=ns) or "")
        desc = _strip_html(
            entry.findtext("atom:summary", namespaces=ns)
            or entry.findtext("atom:content", namespaces=ns)
            or ""
        )
        pub_date = _strip_html(
            entry.findtext("atom:updated", namespaces=ns)
            or entry.findtext("atom:published", namespaces=ns)
            or ""
        )
        if title or desc:
            entries.append(
                {
                    "source": source_label,
                    "title": title or "Untitled",
                    "summary": desc,
                    "date": pub_date,
                }
            )

    return entries


class ScienceNewsFeed:
    def __init__(self, feeds_path: Path) -> None:
        self.feeds_path = Path(feeds_path)
        self.feeds_path.parent.mkdir(parents=True, exist_ok=True)
        load_doc("tools_news_feeds", DEFAULT_FEEDS_CONFIG, self.feeds_path)

    def _load_config(self) -> dict[str, Any]:
        load_doc("tools_news_feeds", DEFAULT_FEEDS_CONFIG, self.feeds_path)
        raw = json.loads(self.feeds_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return dict(DEFAULT_FEEDS_CONFIG)
        return raw

    def _resolve_feeds(
        self,
        source: str,
        cfg: dict[str, Any],
        topic: str = "",
    ) -> list[tuple[str, str, str]]:

        feeds_map = cfg.get("feeds", {})
        if not isinstance(feeds_map, dict) or not feeds_map:
            return []

        requested = (source or "").strip().lower()
        topic_normalized = (topic or "").strip().lower()

        # Explicit request for all feeds.
        if requested in ("all", "*"):
            selected = feeds_map.items()

        else:
            # Match source, topic, category, name and aliases.
            search_terms = {requested, topic_normalized} - {""}

            aliases = {
                "biology": ["biology", "life science", "biological"],
                "space": ["space", "astronomy", "astrophysics"],
                "astronomy": ["astronomy", "space"],
                "physics": ["physics", "quantum"],
                "science": ["science", "scientific"],
            }

            expanded_terms = set(search_terms)

            for term in search_terms:
                expanded_terms.update(aliases.get(term, []))

            selected = []

        for key, val in feeds_map.items():
            if not isinstance(val, dict):
                continue

            key_name = str(key).lower()
            name = str(val.get("name", "")).lower()
            category = str(val.get("category", "")).lower()

            searchable = {key_name, name, category}

            if expanded_terms.intersection(searchable):
                selected.append((key, val))

        results = []

        for key, val in selected:
            if isinstance(val, str):
                url = val.strip()
                label = str(key)
            elif isinstance(val, dict):
                url = str(val.get("url", "")).strip()
                label = str(val.get("name") or key)
            else:
                continue

            if url:
                results.append((str(key), label, url))

        return results

    def _fetch_single_feed(self, label: str, url: str) -> list[dict[str, str]]:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (GladosAssistant/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            xml_bytes = resp.read()
        return _extract_entries_from_xml(xml_bytes, label)

    def fetch_highlights(
        self,
        topic: str = "",
        source: str = "",
        limit: int = 6,
    ) -> str:
        try:
            cfg = self._load_config()
        except Exception as exc:
            return f"Failed to load news feeds config: {exc}"

        targets = self._resolve_feeds(source, cfg, topic)
        if not targets:
            available = ", ".join(sorted((cfg.get("feeds") or {}).keys())) or "none"
            return f"Unknown feed source '{source}'. Available sources: all, {available}."

        all_items: list[dict[str, str]] = []
        errors: list[str] = []

        for _key, label, url in targets:
            try:
                print(f"[RSS] Topic: {topic} | Fetching: {label} | {url}", flush=True)
                all_items.extend(self._fetch_single_feed(label, url))
            except Exception as exc:
                errors.append(f"{label}: {exc}")

        if not all_items and errors:
            return "Failed to fetch science feeds (" + "; ".join(errors) + ")."

        topic_filter = topic.strip().lower()
        count = max(1, min(int(limit), 12))

        now = datetime.now().astimezone()
        today = now.date()
        cutoff = now - timedelta(days=7)

        # First filter by topic and parse publication dates.
        candidates = []

        for item in all_items:
            haystack = (
                f"{item['title']} {item['summary']} {item['source']}"
            ).lower()

            if topic_filter and topic_filter not in haystack:
                continue

            pub_dt = _parse_pub_date(item["date"])

            # Ignore articles with missing or invalid dates.
            if pub_dt is None:
                continue

            candidates.append((pub_dt, item))

        # Sort newest first.
        candidates.sort(key=lambda x: x[0], reverse=True)

        # Prioritize today's news.
        todays_news = [
            item for pub_dt, item in candidates
            if pub_dt.date() == today
        ]

        if todays_news:
            selected = todays_news[:count]
            header = f"Today's science news highlights"
        else:
            # Fallback: use the latest 7 days.
            recent_news = [
                item for pub_dt, item in candidates
                if cutoff <= pub_dt <= now
            ]

            selected = recent_news[:count]
            header = "Latest science news (last 7 days)"

        if topic_filter:
            header += f" (topic: '{topic}')"

        if not selected:
            return (
                f"No recent news found matching '{topic}'."
                if topic_filter
                else "No recent science news available."
            )

        formatted = []

        for item in selected:
            title = item["title"]
            summary = item["summary"]
            src_label = item["source"]
            pub_date = item["date"]

            short_summary = summary[:220] + (
                "..." if len(summary) > 220 else ""
            )

            meta = f"[{src_label}, {pub_date}]"
            line = f"- {meta} {title}"

            if short_summary:
                line += f": {short_summary}"

            formatted.append(line)

        if errors:
            header += f" [Partial errors: {'; '.join(errors)}]"

        return header + ":\n" + "\n".join(formatted)


def build_science_feed_tools(feeds_path: Path) -> list:
    feed = ScienceNewsFeed(feeds_path)
    available_keys = ", ".join(
        sorted((feed._load_config().get("feeds") or {}).keys())
    )

    def science_news_digest(
        topic: str = "",
        source: str = "",
        limit: int = 6,
    ) -> str:
        """Fetch the latest science and technology news.

        Instructions:
        - Prioritize news published today.
        - Prefer the latest 24 hours.
        - Return up to 6 relevant articles.
        - Use the requested topic to filter articles.
        - Select only the relevant RSS source.
        - Never fetch all sources unless explicitly requested.
        - Use recent 7-day articles only when today's news
          is unavailable.
        """
        return feed.fetch_highlights(topic=topic, source=source, limit=limit)

    return [science_news_digest]