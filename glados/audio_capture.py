import msvcrt
import sys
import threading
import time
import numpy as np
import sounddevice as sd


def wait_for_prompt_or_alert(
    prompt: str,
    alert_event: threading.Event | None = None,
    poll_interval: float = 0.15,
    show_prompt: bool = True,
) -> tuple[bool, str]:
    """Wait for Enter or a typed line in PowerShell.
    Returns `(False, "")` immediately if `alert_event` is set while waiting.
    """
    if show_prompt:
        print(prompt, end="", flush=True)

    if not sys.stdin.isatty() or not hasattr(msvcrt, "kbhit") or alert_event is None:
        return True, input()

    buf: list[str] = []
    while True:
        if alert_event is not None and alert_event.is_set():
            return False, ""

        while msvcrt.kbhit():
            ch = msvcrt.getwch()
            if ch in ("\r", "\n"):
                print()
                return True, "".join(buf)
            if ch == "\b":
                if buf:
                    buf.pop()
                    print("\b \b", end="", flush=True)
            elif ch == "\x03":
                print()
                raise KeyboardInterrupt
            elif ch in ("\x00", "\xe0"):
                # Consume and discard the second character of special keys (arrows, F-keys, Home/End)
                msvcrt.getwch()
            else:
                buf.append(ch)
                print(ch, end="", flush=True)

        time.sleep(poll_interval)


def record_push_to_talk(sample_rate: int = 16000) -> np.ndarray | str:
    """Press Enter to start/stop mic recording, or type text / 'exit'."""
    typed = input("\n[Press ENTER to speak, or type text / 'exit']: ").strip()
    if typed:
        return typed

    frames: list[np.ndarray] = []
    stop_event = threading.Event()

    def callback(indata: np.ndarray, frame_count: int, time_info, status) -> None:
        if not stop_event.is_set():
            frames.append(indata.copy().reshape(-1))

    with sd.InputStream(
        samplerate=sample_rate,
        channels=1,
        dtype="float32",
        callback=callback,
    ):
        input("Recording... [Press ENTER to stop]")
        stop_event.set()

    if not frames:
        return np.array([], dtype=np.float32)

    return np.concatenate(frames)


def play_audio(audio_data: np.ndarray, sample_rate: int) -> None:
    if audio_data.size == 0:
        return
    sd.play(audio_data, sample_rate)
    sd.wait()