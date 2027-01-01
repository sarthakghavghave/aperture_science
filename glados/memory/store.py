import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..storage.supabase_store import load_doc, save_doc


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MemoryStore:
    def __init__(self, memory_dir: Path) -> None:
        self.memory_dir = memory_dir
        self.memory_dir.mkdir(parents=True, exist_ok=True)

        self.permanent_path = self.memory_dir / "permanent.json"
        self.dynamic_path = self.memory_dir / "dynamic.json"
        self.state_path = self.memory_dir / "session_state.json"

        self._ensure_defaults()

    def _ensure_defaults(self) -> None:
        permanent_default = {
            "user": {
                "name": "Sarthak",
                "nick_names": ["weirdo", "stupid", "unlikable loner", "lunatic", "crazy"],
                "personality": "Introverted nerd, Socially awkward and unlikable, Silly, No best friend, loner, reserved",
                "loves": ["science", "thought experiments", "space", "astronomy", "physics", "chemistry", "biology"],
                "notes": [],
            },
            "relationship": {
                "dynamic": "Science exploration, teammate and assistant, mission collaboration between user and GLaDOS. Secretly helpful to user"
            },
            "capabilities": [
                "Voice interaction via local STT and GLaDOS Piper TTS",
                "Physics, Chemistry, Biology, Maths, Astronomy, Space Science, Quantum Physics",
                "Opening installed applications and websites on browsers",
                "Science exploration, thought experimentation and abstract ideas",
                "Rocketry, orbital mechanics, delta-v, TWR, and KSP assistance",
            ],
        }
        load_doc("memory_permanent", permanent_default, self.permanent_path)
        load_doc("memory_dynamic", {"items": []}, self.dynamic_path)
        load_doc(
            "memory_session_state",
            {"last_handoff": "", "updated_at": None},
            self.state_path,
        )

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        return json.loads(path.read_text(encoding="utf-8"))

    def load_permanent(self) -> dict[str, Any]:
        load_doc("memory_permanent", {}, self.permanent_path)
        return self._read_json(self.permanent_path)

    def load_dynamic(self) -> list[dict[str, Any]]:
        load_doc("memory_dynamic", {"items": []}, self.dynamic_path)
        return self._read_json(self.dynamic_path).get("items", [])

    def upsert_dynamic_item(
        self,
        key: str,
        value: str,
        category: str = "goal",
    ) -> dict[str, Any]:
        load_doc("memory_dynamic", {"items": []}, self.dynamic_path)
        data = self._read_json(self.dynamic_path)
        items: list[dict[str, Any]] = data.get("items", [])

        for item in items:
            if item.get("key", "").lower() == key.lower():
                item["value"] = value
                item["category"] = category
                item["updated_at"] = _now_iso()
                save_doc("memory_dynamic", {"items": items}, self.dynamic_path)
                return item

        new_item = {
            "key": key,
            "value": value,
            "category": category,
            "updated_at": _now_iso(),
        }
        items.append(new_item)
        save_doc("memory_dynamic", {"items": items}, self.dynamic_path)
        return new_item

    def forget_dynamic_item(self, key: str) -> bool:
        load_doc("memory_dynamic", {"items": []}, self.dynamic_path)
        data = self._read_json(self.dynamic_path)
        items: list[dict[str, Any]] = data.get("items", [])
        filtered = [i for i in items if i.get("key", "").lower() != key.lower()]
        if len(filtered) == len(items):
            return False
        save_doc("memory_dynamic", {"items": filtered}, self.dynamic_path)
        return True

    def get_handoff(self) -> str:
        load_doc(
            "memory_session_state",
            {"last_handoff": "", "updated_at": None},
            self.state_path,
        )
        return self._read_json(self.state_path).get("last_handoff", "")

    def save_handoff(self, summary: str) -> None:
        save_doc(
            "memory_session_state",
            {"last_handoff": summary.strip(), "updated_at": _now_iso()},
            self.state_path,
        )