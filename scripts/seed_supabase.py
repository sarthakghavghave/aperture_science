from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from glados.config import get_config
from glados.storage.supabase_store import save_doc

try:
    from supabase import create_client  # noqa: F401
except ImportError:
    print(
        "The official supabase SDK is not installed. "
        "Run `pip install -r requirements.txt` and rerun this script."
    )
    raise SystemExit(2)


def main() -> int:
    cfg = get_config()
    if not cfg.use_remote_db:
        print(
            "Remote seed disabled. Set USE_REMOTE_DB=true in .env "
            "or the environment, then rerun."
        )
        return 2
    if not cfg.supabase_url or not cfg.supabase_key:
        print("SUPABASE_URL and SUPABASE_KEY are required.")
        return 2

    documents = (
        ("memory_permanent", cfg.memory_data_dir / "permanent.json"),
        ("memory_dynamic", cfg.memory_data_dir / "dynamic.json"),
        ("memory_session_state", cfg.memory_data_dir / "session_state.json"),
        ("tools_reminders", cfg.tools_data_dir / "reminders.json"),
        ("tools_news_feeds", cfg.tools_data_dir / "news_feeds.json"),
        ("tools_watchlist", cfg.tools_data_dir / "watchlist.json"),
    )

    failures = 0
    uploaded = 0
    skipped = 0

    for doc_key, local_path in documents:
        if not local_path.exists():
            print(f"SKIP {doc_key}: missing {local_path}")
            skipped += 1
            continue

        try:
            payload = json.loads(local_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"FAIL {doc_key}: invalid local JSON ({exc})")
            failures += 1
            continue

        if save_doc(doc_key, payload, local_path):
            print(f"UPLOADED {doc_key} <- {local_path}")
            uploaded += 1
        else:
            print(f"FAIL {doc_key}: remote upload failed")
            failures += 1

    print(
        f"Seed complete: uploaded={uploaded}, skipped={skipped}, failed={failures}"
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
