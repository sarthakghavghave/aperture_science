import threading
import numpy as np
import sounddevice as sd


def record_push_to_talk(sample_rate: int = 16000) -> np.ndarray | str:
    """Press Enter to start/stop mic recording, or type text / 'exit'."""
    user_cmd = input("\n[Press ENTER to speak, or type text / 'exit']: ").strip()
    if user_cmd:
        return user_cmd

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