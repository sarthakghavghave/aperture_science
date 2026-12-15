import re
import threading
import time
from typing import Any, Callable
import numpy as np

def extract_mode_and_action(
    title: str, kind: str = "reminder"
) -> tuple[str, str | None]:
    """Extract `(mode, action)` from a title such as 'Launch Kerbals',
    'Activate Kerbal Mode', or 'Deactivate Kerbal Mode'.
    """
    clean = (title or "").strip()

    action: str | None = None
    action_match = re.search(
        r"\b(launch|activate|deactivate)\b", clean, flags=re.IGNORECASE
    )
    if action_match:
        verb = action_match.group(1).lower()
        action_map = {
            "launch": "Launching",
            "activate": "Activating",
            "deactivate": "Deactivating",
        }
        action = action_map[verb]

    mode_match = re.search(
        r"\b([a-zA-Z0-9_-]+\s+mode)\b", clean, flags=re.IGNORECASE
    )
    if mode_match:
        mode = mode_match.group(1).strip()
    elif action_match:
        # Take the remaining words after the matched action verb as the mode target
        remainder = clean[action_match.end() :].strip(" -:")
        mode = remainder if remainder else (clean if clean else kind)
    else:
        mode = clean if clean else kind

    return mode, action


def extract_task(title: str, kind: str = "reminder") -> str:
    """Extract a task description like 'Activate' or 'Deactivate' from titles such as 'Launch Kerbals' or 'Activate Kerbal Mode', falling back to kind.
    """
    clean = (title or "").strip()
    match = re.search(r"\b([a-zA-Z0-9_-]+\s+mode)\b", clean, flags=re.IGNORECASE)
    if match:
        return match.group(1).strip()+"ing"
    return clean if clean else kind


class LocalCountdownPlayer:
    """Pre-synthesizes and caches short T-minus speech clips so countdowns
    run locally with minimal delay and zero LLM calls.
    """

    def __init__(
        self,
        synthesize_fn: Callable[[Any, str], tuple[np.ndarray, int | None]],
        play_fn: Callable[[np.ndarray, int], None],
    ) -> None:
        self._synthesize = synthesize_fn
        self._play = play_fn
        self._cache: dict[str, tuple[np.ndarray, int]] = {}
        self._lock = threading.Lock()

    def _get_clip(self, voice: Any, phrase: str) -> tuple[np.ndarray, int] | None:
        key = f"{id(voice)}::{phrase}"
        with self._lock:
            cached = self._cache.get(key)
        if cached is not None:
            return cached

        audio_data, sample_rate = self._synthesize(voice, phrase)
        if sample_rate is None or audio_data is None or np.asarray(audio_data).size == 0:
            return None

        arr = np.asarray(audio_data, dtype=np.float32)
        clip = (arr, int(sample_rate))
        with self._lock:
            self._cache[key] = clip
        return clip

    def warm_digits(self, voice: Any, start_from: int = 10) -> None:
        """Optional: call once at startup after load_tts_voice to pre-warm 10..1."""
        for n in range(max(1, start_from), 0, -1):
            self._get_clip(voice, str(n))

    def run_countdown(
        self,
        voice: Any,
        mode: str = "Whatever you said",
        action: str = "Initiating",
        seconds: int = 10,
        *,
        stop_event: threading.Event | None = None,
    ) -> None:
        start = max(1, int(seconds))
        intro_phrase = f"{action} {mode} in T minus"
        intro_clip = self._get_clip(voice, intro_phrase)
        digit_clips: list[tuple[int, tuple[np.ndarray, int] | None]] = [
            (n, self._get_clip(voice, str(n))) for n in range(start, 0, -1)
        ]

        if stop_event is not None and stop_event.is_set():
            return

        print(f"\n[Countdown]: {intro_phrase}...")
        if intro_clip is not None:
            self._play(intro_clip[0], intro_clip[1])

        for n, clip in digit_clips:
            if stop_event is not None and stop_event.is_set():
                return
            t_tick = time.monotonic()
            print(f"T-{n}...")
            if clip is not None:
                self._play(clip[0], clip[1])
            # Pace each second roughly on a 1s beat without over-sleeping
            elapsed = time.monotonic() - t_tick
            if elapsed < 1.0:
                if stop_event is not None:
                    stop_event.wait(timeout=1.0 - elapsed)
                else:
                    time.sleep(1.0 - elapsed)