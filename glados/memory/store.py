import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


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
        if not self.permanent_path.exists():
            self._write_json(
                self.permanent_path,
                {
                    "user": {"name": "Sarthak", "nick_names":["weirdo","stupid","unlikable loner","lunatic","crazy"], "personality":"Introverted nerd, Socially awkward and unlikable, Silly, No best friend, loner, reserved", "loves":["science", "thought experiments", "space", "astronomy", "physics", "chemistry", "biology"], "notes": []},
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
                },
            )
        if not self.dynamic_path.exists():
            self._write_json(self.dynamic_path, {"items": []})
        if not self.state_path.exists():
            self._write_json(
                self.state_path,
                {"last_handoff": "", "updated_at": None},
            )

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def _write_json(path: Path, data: dict[str, Any]) -> None:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def load_permanent(self) -> dict[str, Any]:
        return self._read_json(self.permanent_path)

    def load_dynamic(self) -> list[dict[str, Any]]:
        return self._read_json(self.dynamic_path).get("items", [])

    def upsert_dynamic_item(
        self,
        key: str,
        value: str,
        category: str = "goal",
    ) -> dict[str, Any]:
        data = self._read_json(self.dynamic_path)
        items: list[dict[str, Any]] = data.get("items", [])

        for item in items:
            if item.get("key", "").lower() == key.lower():
                item["value"] = value
                item["category"] = category
                item["updated_at"] = _now_iso()
                self._write_json(self.dynamic_path, {"items": items})
                return item

        new_item = {
            "key": key,
            "value": value,
            "category": category,
            "updated_at": _now_iso(),
        }
        items.append(new_item)
        self._write_json(self.dynamic_path, {"items": items})
        return new_item

    def forget_dynamic_item(self, key: str) -> bool:
        data = self._read_json(self.dynamic_path)
        items: list[dict[str, Any]] = data.get("items", [])
        filtered = [i for i in items if i.get("key", "").lower() != key.lower()]
        if len(filtered) == len(items):
            return False
        self._write_json(self.dynamic_path, {"items": filtered})
        return True

    def get_handoff(self) -> str:
        return self._read_json(self.state_path).get("last_handoff", "")

    def save_handoff(self, summary: str) -> None:
        self._write_json(
            self.state_path,
            {"last_handoff": summary.strip(), "updated_at": _now_iso()},
        )