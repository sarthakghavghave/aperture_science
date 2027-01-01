import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GLADOS_DIR = Path(__file__).resolve().parent


def load_env_file(env_path: Path = REPO_ROOT / ".env") -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


@dataclass(frozen=True)
class GladosConfig:
    glados_dir: Path = GLADOS_DIR
    memory_data_dir: Path = GLADOS_DIR / "data" / "memory"
    tools_data_dir: Path = GLADOS_DIR / "data" / "tools"
    voice_model: Path = GLADOS_DIR / "voices" / "glados.onnx"
    stt_model_dir: Path = GLADOS_DIR / "models" / "whisper-base-en"
    personality_file: Path = GLADOS_DIR / "prompts" / "glados_personality.txt"
    gemini_model: str = "gemini-3.5-flash-lite"
    temperature: float = 0.85
    mic_sample_rate: int = 16000
    supabase_url: str = ""
    supabase_key: str = ""
    device_name: str = "laptop"
    use_remote_db: bool = False


def get_config() -> GladosConfig:
    load_env_file()
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    use_remote_db = os.environ.get("USE_REMOTE_DB", "").strip().lower()
    return GladosConfig(
        supabase_url=os.environ.get("SUPABASE_URL", "").strip(),
        supabase_key=os.environ.get("SUPABASE_KEY", "").strip(),
        device_name=os.environ.get("DEVICE_NAME", "laptop").strip() or "laptop",
        use_remote_db=use_remote_db in {"1", "true", "yes", "on"},
    )