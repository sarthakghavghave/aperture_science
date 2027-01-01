from datetime import datetime, timedelta
import json
from pathlib import Path
import queue
import threading
import time
from typing import Any
import uuid

from ..storage.supabase_store import load_doc, save_doc

try:
    import winsound
except ImportError:
    winsound = None  # Non-Windows fallback

COUNTDOWN_LEAD_SECONDS = 12.0

class ReminderScheduler:
    def __init__(self, reminders_path: Path, poll_interval: float = 1.0) -> None:
        self.reminders_path = Path(reminders_path)
        self.reminders_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._poll_interval = poll_interval
        self.alert_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self.alert_event = threading.Event()
        self._stop_event = threading.Event()
        self._remote_sync_interval = 30.0

        load_doc("tools_reminders", [], self.reminders_path)
        self._last_remote_sync = time.monotonic()

        self._worker = threading.Thread(
            target=self._watch_loop,
            name="glados-reminder-watcher",
            daemon=True,
        )
        self._worker.start()

    def _now(self) -> datetime:
        return datetime.now().astimezone()

    def _load_items(self) -> list[dict[str, Any]]:
        try:
            raw = json.loads(self.reminders_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, list) else []
        except Exception:
            return []

    def _save_items(self, items: list[dict[str, Any]]) -> None:
        save_doc("tools_reminders", items, self.reminders_path)

    def _play_alert_tone(self, kind: str) -> None:
        if winsound is None:
            return
        try:
            print(f"[Scheduler] {kind}")
            if kind == "alarm":
                for freq in (880, 1175, 880, 1175):
                    winsound.Beep(freq, 180)
            else:
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except Exception:
            pass

    def _watch_loop(self) -> None:
        while not self._stop_event.wait(self._poll_interval):
            if time.monotonic() - self._last_remote_sync >= self._remote_sync_interval:
                load_doc("tools_reminders", [], self.reminders_path)
                self._last_remote_sync = time.monotonic()
            now = self._now()
            countdown_items: list[dict[str, Any]] = []
            due_items: list[dict[str, Any]] = []

            with self._lock:
                items = self._load_items()
                changed = False

                for item in items:
                    if item.get("fired"):
                        continue
                    try:
                        target = datetime.fromisoformat(item["trigger_at"])
                        if target.tzinfo is None:
                            target = target.replace(tzinfo=now.tzinfo)
                    except Exception:
                        continue

                    remaining = (target - now).total_seconds()
                    kind = str(item.get("kind") or "reminder").strip().lower()

                    if (
                        kind in ("reminder", "alarm")
                        and not item.get("countdown_fired")
                        and 5.0 < remaining <= COUNTDOWN_LEAD_SECONDS
                    ):
                        item["countdown_fired"] = True
                        changed = True
                        pre_due = dict(item)
                        pre_due["phase"] = "countdown"
                        pre_due["countdown_seconds"] = max(1, int(remaining))
                        countdown_items.append(pre_due)

                    if now >= target:
                        due_entry = dict(item)
                        due_entry["phase"] = "due"
                        due_items.append(due_entry)
                        repeat = (item.get("repeat") or "").lower().strip()
                        if repeat == "daily":
                            next_target = target + timedelta(days=1)
                            while next_target <= now:
                                next_target += timedelta(days=1)
                            item["trigger_at"] = next_target.isoformat(timespec="seconds")
                            item["countdown_fired"] = False
                        else:
                            item["fired"] = True
                        changed = True

                if changed:
                    self._save_items(items)

            for pre in countdown_items:
                self.alert_queue.put(pre)
                self.alert_event.set()

            for due in due_items:
                self._play_alert_tone(due.get("kind", "reminder"))
                self.alert_queue.put(due)
                self.alert_event.set()

    def get_current_time_info(self) -> str:
        now = self._now()
        return (
            f"Current local date and time: {now.strftime('%A, %Y-%m-%d %H:%M:%S %Z')} "
            f"(ISO: {now.isoformat(timespec='seconds')})"
        )

    def add_item(
        self,
        title: str,
        trigger_at_iso: str = "",
        in_minutes: float | None = None,
        kind: str = "reminder",
        repeat: str = "",
    ) -> str:
        clean_title = title.strip()
        if not clean_title:
            return "Reminder title cannot be empty."

        clean_kind = kind.strip().lower()
        if clean_kind not in ("reminder", "alarm", "event"):
            clean_kind = "reminder"

        now = self._now()
        if in_minutes is not None:
            target = now + timedelta(minutes=float(in_minutes))
        elif trigger_at_iso.strip():
            try:
                target = datetime.fromisoformat(trigger_at_iso.strip())
                if target.tzinfo is None:
                    target = target.replace(tzinfo=now.tzinfo)
            except ValueError:
                return (
                    f"Invalid ISO datetime '{trigger_at_iso}'. "
                    "Use format YYYY-MM-DDTHH:MM:SS."
                )
        else:
            return "Provide either `trigger_at_iso` or `in_minutes`."

        if target <= now:
            return f"Target time ({target.strftime('%Y-%m-%d %H:%M:%S')}) is already in the past."

        entry = {
            "id": uuid.uuid4().hex[:6],
            "kind": clean_kind,
            "title": clean_title,
            "trigger_at": target.isoformat(timespec="seconds"),
            "repeat": repeat.strip().lower(),
            "countdown_fired": False,
            "fired": False,
        }

        with self._lock:
            items = self._load_items()
            items.append(entry)
            self._save_items(items)

        repeat_note = f" (repeats {entry['repeat']})" if entry["repeat"] else ""
        print(f"[Scheduler] {clean_kind} set")
        return (
            f"Scheduled {clean_kind} [{entry['id']}]: '{clean_title}' "
            f"for {target.strftime('%A, %Y-%m-%d at %H:%M:%S')}{repeat_note}."
        )

    def list_upcoming(self) -> str:
        with self._lock:
            items = [i for i in self._load_items() if not i.get("fired")]

        if not items:
            return "No active reminders, alarms, or event alerts scheduled."

        items.sort(key=lambda x: x.get("trigger_at", ""))
        lines = []
        for item in items:
            try:
                dt = datetime.fromisoformat(item["trigger_at"])
                when = dt.strftime("%a %Y-%m-%d %H:%M:%S")
            except Exception:
                when = item.get("trigger_at", "unknown")
            rep = f" [{item['repeat']}]" if item.get("repeat") else ""
            lines.append(
                f"- [{item.get('id')}] ({item.get('kind', 'reminder')}) "
                f"{item.get('title')} -> {when}{rep}"
            )
        return "Active scheduled items:\n" + "\n".join(lines)

    def cancel_item(self, query: str) -> str:
        q = query.strip().lower()
        if not q:
            return "Specify a reminder ID or title to cancel."

        with self._lock:
            items = self._load_items()
            kept: list[dict[str, Any]] = []
            removed: list[dict[str, Any]] = []

            for item in items:
                if item.get("fired"):
                    kept.append(item)
                    continue
                item_id = str(item.get("id", "")).lower()
                item_title = str(item.get("title", "")).lower()
                if q == item_id or q in item_title:
                    removed.append(item)
                else:
                    kept.append(item)

            if not removed:
                return f"No active reminder or alarm found matching '{query}'."

            self._save_items(kept)

        names = ", ".join(f"'{r.get('title')}' [{r.get('id')}]" for r in removed)
        return f"Cancelled: {names}."


def build_scheduler_tools(reminders_path: Path) -> tuple[list, ReminderScheduler]:
    scheduler = ReminderScheduler(reminders_path)

    def get_current_time() -> str:
        """Get the exact current local date, day of week, and time before
        answering time/date questions or calculating a specific timestamp.
        """
        return scheduler.get_current_time_info()

    def set_reminder_or_alarm(
        title: str,
        trigger_at_iso: str = "",
        in_minutes: float | None = None,
        kind: str = "reminder",
        repeat: str = "",
    ) -> str:
        """Schedule a reminder, alarm, or event alert.
- For relative times (e.g., 'in 15 minutes', 'in 2 hours'), pass `in_minutes`.
- For specific clock times/dates (e.g., 'at 6:30 PM', 'tomorrow at 9 AM'),
          call `get_current_time` first and pass local ISO format `YYYY-MM-DDTHH:MM:SS`
          in `trigger_at_iso`.
- `kind`: 'reminder', 'alarm', or 'event'.
- `repeat`: optional 'daily' for recurring alarms.
        """
        return scheduler.add_item(
            title=title,
            trigger_at_iso=trigger_at_iso,
            in_minutes=in_minutes,
            kind=kind,
            repeat=repeat,
        )

    def list_reminders() -> str:
        """List all upcoming scheduled reminders, alarms, and event alerts."""
        return scheduler.list_upcoming()

    def cancel_reminder(query: str) -> str:
        """Cancel an upcoming reminder, alarm, or event alert by its short ID or title."""
        return scheduler.cancel_item(query)

    tools = [
        get_current_time,
        set_reminder_or_alarm,
        list_reminders,
        cancel_reminder,
    ]
    return tools, scheduler