from pathlib import Path
from google import genai
from google.genai import types


def load_personality(personality_file: Path) -> str:
    if not personality_file.exists():
        raise FileNotFoundError(f"Personality file not found: {personality_file}")
    content = personality_file.read_text(encoding="utf-8").strip()
    if not content:
        raise ValueError(f"Personality file is empty: {personality_file}")
    return content


def create_chat_session(
    personality_file: Path,
    model_name: str,
    temperature: float = 0.85,
):
    system_prompt = load_personality(personality_file)
    client = genai.Client()  # Kept alive by caller so HTTP client isn't closed
    chat = client.chats.create(
        model=model_name,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=temperature,
        ),
    )
    return client, chat


def generate_reply(chat, user_text: str) -> str:
    response = chat.send_message(user_text)
    return (response.text or "").strip()