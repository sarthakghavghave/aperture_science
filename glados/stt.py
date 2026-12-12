from pathlib import Path
import numpy as np
from faster_whisper import WhisperModel


def load_stt_model(model_dir: Path) -> WhisperModel:
    return WhisperModel(
        str(model_dir),
        device="cpu",
        compute_type="int8",
        local_files_only=True,
    )


def transcribe_audio(
    stt_model: WhisperModel,
    audio: np.ndarray,
    sample_rate: int = 16000,
) -> str:
    if audio.size < int(sample_rate * 0.25):
        return ""

    segments, _ = stt_model.transcribe(
        audio,
        language="en",
        beam_size=1,
        vad_filter=True,
    )
    return " ".join(seg.text.strip() for seg in segments).strip()