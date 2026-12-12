from pathlib import Path
import numpy as np

try:
    from piper_tts import PiperVoice
except ImportError:
    from piper import PiperVoice


def load_tts_voice(voice_model: Path) -> PiperVoice:
    return PiperVoice.load(str(voice_model))


def synthesize_speech(
    voice: PiperVoice,
    text: str,
) -> tuple[np.ndarray, int | None]:
    chunks: list[np.ndarray] = []
    sample_rate: int | None = None

    for chunk in voice.synthesize(text):
        if sample_rate is None:
            sample_rate = chunk.sample_rate
        arr = np.asarray(chunk.audio_float_array, dtype=np.float32).reshape(-1)
        if arr.size > 0:
            chunks.append(arr)

    if not chunks or sample_rate is None:
        return np.array([], dtype=np.float32), sample_rate

    return np.concatenate(chunks), sample_rate