from __future__ import annotations

import json
import queue
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..config import get_config, load_env_file

try:
    from supabase import create_client
except ImportError:
    create_client = None

_TABLE = "glados_docs"
_REMOTE_TIMEOUT_SECONDS = 3.0
_client: Any = None
_client_settings: tuple[str, str] | None = None
_warned_remote: set[str] = set()


def _warn_once(kind: str, message: str) -> None:
    if kind in _warned_remote:
        return
    _warned_remote.add(kind)
    print(f"[Supabase] {message}", flush=True)


def _remote_call(call: Callable[[], Any]) -> tuple[bool, Any]:
    result_queue: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)

    def run() -> None:
        try:
            result_queue.put((True, call()))
        except Exception as exc:
            result_queue.put((False, exc))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(_REMOTE_TIMEOUT_SECONDS)
    if thread.is_alive():
        return False, TimeoutError("Supabase request timed out")
    success, value = result_queue.get_nowait()
    return success, value


def _get_client() -> Any | None:
    global _client, _client_settings

    load_env_file()
    cfg = get_config()
    if not cfg.use_remote_db:
        return None
    url = cfg.supabase_url.strip()
    key = cfg.supabase_key.strip()
    if not url or not key or create_client is None:
        return None
    settings = (url, key)
    if _client is None or _client_settings != settings:
        try:
            _client = create_client(url, key)
            _client_settings = settings
        except Exception as exc:
            _warn_once("client", f"Could not initialize Supabase client ({exc}).")
            return None
    return _client


def _write_local(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _read_local(path: Path) -> Any | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError) as exc:
        _warn_once(
            f"local:{path}",
            f"Could not read local cache {path}; using default ({exc}).",
        )
        return None


def load_doc(doc_key: str, default: Any, local_path: Path) -> Any:
    path = Path(local_path)
    client = _get_client()
    if client is not None:
        def fetch() -> Any:
            response = (
                client.table(_TABLE)
                .select("payload")
                .eq("doc_key", doc_key)
                .limit(1)
                .execute()
            )
            rows = response.data if hasattr(response, "data") else []
            if rows:
                return rows[0].get("payload")
            return None

        success, value = _remote_call(fetch)
        if success and value is not None:
            _write_local(path, value)
            return value
        if not success:
            _warn_once(
                "remote-load",
                f"Remote load failed for {doc_key}; using local cache ({value}).",
            )

    local = _read_local(path)
    if local is not None:
        return local
    _write_local(path, default)
    return default


def save_doc(doc_key: str, payload: Any, local_path: Path) -> bool:
    path = Path(local_path)
    _write_local(path, payload)
    client = _get_client()
    if client is None:
        return False

    row = {
        "doc_key": doc_key,
        "payload": payload,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "updated_by_device": get_config().device_name,
    }

    def upsert() -> Any:
        return client.table(_TABLE).upsert(row).execute()

    success, value = _remote_call(upsert)
    if success:
        return True
    _warn_once(
        "remote-save",
        f"Remote save failed for {doc_key}; local cache is current ({value}).",
    )
    return False
