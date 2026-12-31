from __future__ import annotations

from datetime import datetime, timezone
from http.client import HTTPException
import json
import os
from pathlib import Path
import threading
from typing import Any
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from .web_search import WebSearcher

_VALID_MEDIA_TYPES = {"movie", "series"}
_VALID_STATUSES = {"to_watch", "watching", "watched", "dropped"}


class WatchlistStore:
    """Persist a manually editable movie and series watchlist as JSON."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        if not self.path.exists():
            self._save_items([])

    def _load_items(self) -> tuple[list[dict[str, Any]] | None, str | None]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return None, f"Could not read watchlist JSON; fix {self.path.name} and retry ({exc})."
        if not isinstance(data, list):
            return None, f"Watchlist JSON must contain a list: {self.path.name}."
        if any(
            not isinstance(item, dict)
            or not isinstance(item.get("title"), str)
            or not item["title"].strip()
            for item in data
        ):
            return None, f"Watchlist contains an invalid entry; fix {self.path.name} and retry."
        return data, None

    def _save_items(self, items: list[dict[str, Any]]) -> None:
        temporary_path = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary_path.write_text(
            json.dumps(items, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(self.path)

    def list_items(
        self,
        status: str = "to_watch",
        media_type: str = "all",
    ) -> str:
        status_filter = status.strip().lower()
        type_filter = media_type.strip().lower()
        if status_filter not in {"all", *_VALID_STATUSES}:
            return "Status must be to_watch, watching, watched, dropped, or all."
        if type_filter not in {"all", *_VALID_MEDIA_TYPES}:
            return "Media type must be movie, series, or all."

        with self._lock:
            items, error = self._load_items()
        if error:
            return error

        matches = [
            item
            for item in items or []
            if (status_filter == "all" or item.get("status", "to_watch") == status_filter)
            and (type_filter == "all" or item.get("media_type", "movie") == type_filter)
        ]
        if not matches:
            return "Your watchlist has no matching titles."

        lines = []
        for item in matches[:30]:
            title = item["title"].strip()
            year = str(item.get("year") or "").strip()
            rating = str(item.get("imdb_rating") or "").strip()
            details = [str(item.get("status", "to_watch")).replace("_", " ")]
            if year:
                details.append(year)
            if rating:
                details.append(f"IMDb {rating}")
            lines.append(f"{title} ({', '.join(details)})")
        suffix = f" Showing 30 of {len(matches)}." if len(matches) > 30 else ""
        return "Watchlist: " + "; ".join(lines) + "." + suffix

    def add_item(
        self,
        title: str,
        media_type: str = "movie",
        mood_tags: str = "",
        notes: str = "",
    ) -> str:
        clean_title = title.strip()
        kind = media_type.strip().lower()
        if not clean_title:
            return "Please provide a title to add."
        if kind not in _VALID_MEDIA_TYPES:
            return "Media type must be movie or series."

        with self._lock:
            items, error = self._load_items()
            if error:
                return error
            assert items is not None
            if any(
                item["title"].casefold() == clean_title.casefold()
                and item.get("media_type", "movie") == kind
                for item in items
            ):
                return f"{clean_title} is already on your {kind} watchlist."

        metadata, metadata_message = _omdb_lookup(clean_title, kind)
        with self._lock:
            items, error = self._load_items()
            if error:
                return error
            assert items is not None
            if any(
                item["title"].casefold() == clean_title.casefold()
                and item.get("media_type", "movie") == kind
                for item in items
            ):
                return f"{clean_title} is already on your {kind} watchlist."

            item: dict[str, Any] = {
                "title": clean_title,
                "media_type": kind,
                "status": "to_watch",
                "mood_tags": mood_tags.strip(),
                "notes": notes.strip(),
                "added_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            if metadata:
                item.update(metadata)
            items.append(item)
            try:
                self._save_items(items)
            except OSError as exc:
                return f"Could not save your watchlist: {exc}"

        result = f"Added {clean_title} to your {kind} watchlist."
        if metadata:
            result += " " + _format_metadata(metadata)
        if metadata_message:
            result += f" {metadata_message}"
        return result

    def update_item(
        self,
        title: str,
        status: str = "",
        notes: str = "",
        remove: bool = False,
    ) -> str:
        clean_title = title.strip()
        if not clean_title:
            return "Please provide the title to update."
        new_status = status.strip().lower()
        if new_status and new_status not in _VALID_STATUSES:
            return "Status must be to_watch, watching, watched, or dropped."

        with self._lock:
            items, error = self._load_items()
            if error:
                return error
            assert items is not None
            index = next(
                (
                    i
                    for i, item in enumerate(items)
                    if item["title"].casefold() == clean_title.casefold()
                ),
                None,
            )
            if index is None:
                return f"{clean_title} was not found on your watchlist."
            if remove:
                items.pop(index)
                response = f"Removed {clean_title} from your watchlist."
            else:
                item = items[index]
                if new_status:
                    item["status"] = new_status
                if notes.strip():
                    item["notes"] = notes.strip()
                changed = []
                if new_status:
                    changed.append(f"status to {new_status.replace('_', ' ')}")
                if notes.strip():
                    changed.append("notes")
                if not changed:
                    return "Provide a new status, notes, or set remove to true."
                response = f"Updated {clean_title}: " + " and ".join(changed) + "."

            try:
                self._save_items(items)
            except OSError as exc:
                return f"Could not save your watchlist: {exc}"
        return response

    def recommend(self, mood_description: str, media_type: str = "all") -> str:
        mood = mood_description.strip().lower()
        type_filter = media_type.strip().lower()
        if not mood:
            return "Describe the kind of mood or viewing experience you want."
        if type_filter not in {"all", *_VALID_MEDIA_TYPES}:
            return "Media type must be movie, series, or all."

        with self._lock:
            items, error = self._load_items()
        if error:
            return error

        candidates = [
            item
            for item in items or []
            if item.get("status", "to_watch") == "to_watch"
            and (
                type_filter == "all"
                or item.get("media_type", "movie") == type_filter
            )
        ]
        if not candidates:
            return "There are no matching titles marked to watch yet."

        terms = {
            word.strip(".,!?;:'\"()[]{}")
            for word in mood.split()
            if len(word.strip(".,!?;:'\"()[]{}")) > 2
        }

        def score(item: dict[str, Any]) -> int:
            searchable = " ".join(
                str(item.get(field) or "")
                for field in ("title", "genres", "plot", "mood_tags", "notes")
            ).lower()
            return sum(term in searchable for term in terms)

        ranked = sorted(candidates, key=score, reverse=True)
        selected = ranked[:3]
        lines = []
        for item in selected:
            suffix = f" — {item['mood_tags']}" if item.get("mood_tags") else ""
            lines.append(f"{item['title']}{suffix}")
        return "Try " + "; ".join(lines) + "."


def _omdb_lookup(
    title: str,
    media_type: str | None,
) -> tuple[dict[str, Any] | None, str | None]:
    api_key = os.environ.get("OMDB_API_KEY", "").strip()
    if not api_key:
        return None, "OMDb metadata unavailable: OMDB_API_KEY is not configured."

    params = {"apikey": api_key, "t": title}
    if media_type:
        params["type"] = media_type
    query = urlencode(params)
    try:
        with urlopen(f"https://www.omdbapi.com/?{query}", timeout=8) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (
        OSError,
        URLError,
        TimeoutError,
        HTTPException,
        UnicodeError,
        json.JSONDecodeError,
    ) as exc:
        return None, f"OMDb lookup failed; added locally without metadata ({exc})."

    if not isinstance(data, dict) or data.get("Response") == "False":
        message = data.get("Error", "no matching title") if isinstance(data, dict) else "invalid response"
        return None, f"OMDb found no metadata ({message}); added locally."

    ratings = data.get("Ratings", [])
    rotten_tomatoes = next(
        (
            entry.get("Value")
            for entry in ratings
            if isinstance(entry, dict)
            and entry.get("Source") == "Rotten Tomatoes"
        ),
        "",
    ) if isinstance(ratings, list) else ""
    metadata = {
        "imdb_id": data.get("imdbID", ""),
        "imdb_rating": data.get("imdbRating", ""),
        "plot": data.get("Plot", ""),
        "year": data.get("Year", ""),
        "genres": data.get("Genre", ""),
        "rotten_tomatoes": rotten_tomatoes,
    }
    return metadata, None


def _format_metadata(metadata: dict[str, Any]) -> str:
    parts = []
    if metadata.get("year"):
        parts.append(str(metadata["year"]))
    if metadata.get("genres"):
        parts.append(str(metadata["genres"]))
    if metadata.get("imdb_rating"):
        parts.append(f"IMDb {metadata['imdb_rating']}")
    if metadata.get("rotten_tomatoes"):
        parts.append(f"Rotten Tomatoes {metadata['rotten_tomatoes']}")
    if metadata.get("plot"):
        parts.append(str(metadata["plot"]))
    return " ".join(parts)


def build_watchlist_tools(tools_data_dir: Path) -> list:
    store = WatchlistStore(Path(tools_data_dir) / "watchlist.json")
    web_search = WebSearcher()

    def add_to_watchlist(
        title: str,
        media_type: str = "movie",
        mood_tags: str = "",
        notes: str = "",
    ) -> str:
        """Add a movie or series to the local watchlist with optional mood tags or notes."""
        return store.add_item(title, media_type, mood_tags, notes)

    def get_watchlist(status: str = "to_watch", media_type: str = "all") -> str:
        """List watchlist entries by status and media type. Status may be to_watch, watching, watched, dropped, or all."""
        return store.list_items(status, media_type)

    def update_watchlist_item(
        title: str,
        status: str = "",
        notes: str = "",
        remove: bool = False,
    ) -> str:
        """Update a title's status or notes, or remove it from the watchlist."""
        return store.update_item(title, status, notes, remove)

    def recommend_from_watchlist(
        mood_description: str,
        media_type: str = "all",
    ) -> str:
        """Recommend up to three to-watch titles matching a requested mood or viewing experience."""
        return store.recommend(mood_description, media_type)

    def get_movie_details_and_reviews(title: str) -> str:
        """Get OMDb details and brief critic review snippets from web search for a movie or series."""
        clean_title = title.strip()
        if not clean_title:
            return "Please provide a movie or series title."
        metadata, message = _omdb_lookup(clean_title, None)
        details = (
            _format_metadata(metadata)
            if metadata
            else (message or "OMDb metadata is unavailable.")
        )
        review_results = web_search.search(
            f"{clean_title} movie or series critic review",
            max_results=3,
        )
        if review_results.startswith(("Web search failed:", "No web results found")):
            reviews = review_results
        else:
            reviews = "\n".join(review_results.splitlines()[:9])
        return (
            f"Details for {clean_title}: {details}\n"
            f"Critic review search snippets:\n{reviews}\n"
            "Summarize these sources briefly; distinguish review excerpts from verified metadata."
        )

    return [
        add_to_watchlist,
        get_watchlist,
        update_watchlist_item,
        recommend_from_watchlist,
        get_movie_details_and_reviews,
    ]
