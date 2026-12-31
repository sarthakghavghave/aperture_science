from __future__ import annotations

import threading
from typing import Any, Callable


class GlobalPushToTalk:
    """Translate a global keyboard chord or media key into a recording toggle."""

    def __init__(
        self,
        hotkey: str = "<ctrl>+g",
        *,
        media_play_pause: bool = True,
        is_busy: Callable[[], bool] | None = None,
    ) -> None:
        self.hotkey = hotkey
        self.media_play_pause = media_play_pause
        self._is_busy = is_busy or (lambda: False)
        self.event = threading.Event()
        self._recording = threading.Event()
        self._lock = threading.Lock()
        self._reported_keys: set[str] = set()
        self._listener: Any = None
        self._hotkey: Any = None

    def start(self) -> bool:
        try:
            from pynput import keyboard

            self._hotkey = keyboard.HotKey(
                keyboard.HotKey.parse(self.hotkey),
                self._request_toggle,
            )

            def on_press(key: Any) -> None:
                self._diagnose_key(key, keyboard)
                if (
                    self.media_play_pause
                    and key == keyboard.Key.media_play_pause
                ):
                    self._request_toggle()
                if self._hotkey is not None and self._listener is not None:
                    self._hotkey.press(self._listener.canonical(key))

            def on_release(key: Any) -> None:
                if self._hotkey is not None and self._listener is not None:
                    self._hotkey.release(self._listener.canonical(key))

            self._listener = keyboard.Listener(
                on_press=on_press,
                on_release=on_release,
                daemon=True,
            )
            self._listener.start()
        except Exception as exc:
            self._listener = None
            print(f"[PTT] Global hotkey unavailable: {exc}")
            return False

        media_note = " and media play/pause" if self.media_play_pause else ""
        print(f"[PTT] Listening for {self.hotkey}{media_note}.")
        return True

    def stop(self) -> None:
        listener = self._listener
        self._listener = None
        if listener is not None:
            listener.stop()
            listener.join(timeout=2.0)

    def consume_trigger(self) -> bool:
        with self._lock:
            if not self.event.is_set():
                return False
            self.event.clear()
            return True

    def set_recording(self, recording: bool) -> None:
        if recording:
            self._recording.set()
        else:
            self._recording.clear()

    def _diagnose_key(self, key: Any, keyboard: Any) -> None:
        is_media = key == keyboard.Key.media_play_pause
        if not is_media and getattr(key, "char", None) is not None:
            return
        label = repr(key)
        with self._lock:
            if label in self._reported_keys:
                return
            self._reported_keys.add(label)
        # print(f"[PTT] Key event detected: {label}")

    def _request_toggle(self) -> None:
        try:
            if self._is_busy():
                print("[PTT] Trigger ignored while GLaDOS is speaking.")
                return
        except Exception as exc:
            print(f"[PTT] Could not check audio state; trigger ignored: {exc}")
            return
        with self._lock:
            if self.event.is_set():
                return
            self.event.set()
            if self._recording.is_set():
                print("[PTT] Recording stop requested.")
