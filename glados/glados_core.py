import os
import threading
import time
from pathlib import Path
import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel
from google import genai
from google.genai import types

try:
    from piper_tts import PiperVoice
except ImportError:
    from piper import PiperVoice

# --- CONFIGURATION ---
BASE_DIR = Path(__file__).resolve().parent
os.environ.setdefault("HF_HOME", str(BASE_DIR / ".hf_cache"))

VOICE_MODEL = BASE_DIR / "voices" / "glados.onnx"
PERSONALITY_FILE = BASE_DIR / "prompts" / "glados_personality.txt"
GEMINI_MODEL = "gemini-3.5-flash-lite"
STT_MODEL_SIZE = "base.en"
MIC_SAMPLE_RATE = 16000   # Whisper expects 16 kHz mono audio


def load_personality(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(f"Personality file not found: {path}")
    content = path.read_text(encoding="utf-8").strip()
    if not content:
        raise ValueError(f"Personality file is empty: {path}")
    return content


def record_push_to_talk(sample_rate: int = MIC_SAMPLE_RATE) -> np.ndarray:
    """Press Enter to start recording, press Enter again to stop."""
    user_cmd = input("\n[Press ENTER to speak, or type text / 'exit']: ").strip()
    if user_cmd:
        # Allows typing 'exit' or a text fallback directly
        return user_cmd  # type: ignore[return-value]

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


def transcribe_audio(stt_model: WhisperModel, audio: np.ndarray) -> str:
    if audio.size < int(MIC_SAMPLE_RATE * 0.25):  # Ignore accidental <0.25s taps
        return ""

    segments, _ = stt_model.transcribe(
        audio,
        language="en",
        beam_size=1,
        vad_filter=True,  # Skips leading/trailing silence for faster inference
    )
    return " ".join(seg.text.strip() for seg in segments).strip()


def speak_with_piper(voice: PiperVoice, text: str) -> None:
    chunks: list[np.ndarray] = []
    sample_rate: int | None = None

    for chunk in voice.synthesize(text):
        if sample_rate is None:
            sample_rate = chunk.sample_rate
        arr = np.asarray(chunk.audio_float_array, dtype=np.float32).reshape(-1)
        if arr.size > 0:
            chunks.append(arr)

    if not chunks or sample_rate is None:
        return

    audio_data = np.concatenate(chunks)
    sd.play(audio_data, sample_rate)
    sd.wait()


def main() -> None:
    system_prompt = load_personality(PERSONALITY_FILE)
    client = genai.Client()
    chat = client.chats.create(
        model=GEMINI_MODEL,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0.85,
        ),
    )

    print("Loading GLaDOS voice (TTS) and ears (STT)...")
    t_load0 = time.perf_counter()
    voice = PiperVoice.load(str(VOICE_MODEL))
    stt_model = WhisperModel(
        str(BASE_DIR / "models" / "whisper-base-en"),
        device="cpu",
        compute_type="int8",
        local_files_only=True,
    )
    print(f"Models loaded in {time.perf_counter() - t_load0:.2f}s.")
    print("GLaDOS Voice Core online.\n")

    while True:
        captured = record_push_to_talk()

        if isinstance(captured, str):
            if captured.lower() in {"exit", "quit"}:
                break
            user_text = captured
        else:
            t_stt0 = time.perf_counter()
            user_text = transcribe_audio(stt_model, captured)
            t_stt1 = time.perf_counter()
            if not user_text:
                print("[No speech detected — try speaking a bit louder or longer.]")
                continue
            print(f"You ({t_stt1 - t_stt0:.2f}s STT): {user_text}")

        try:
            t0 = time.perf_counter()
            response = chat.send_message(user_text)
            t1 = time.perf_counter()

            reply = (response.text or "").strip()
            if not reply:
                print("[Warning]: Empty response from model.")
                continue

            print(f"GLaDOS ({t1 - t0:.2f}s LLM): {reply}")

            t2 = time.perf_counter()
            speak_with_piper(voice, reply)
            t3 = time.perf_counter()
            print(f"[TTS took {t3 - t2:.2f}s]")
        except Exception as exc:
            print(f"[Error]: {exc}")


if __name__ == "__main__":
    main()