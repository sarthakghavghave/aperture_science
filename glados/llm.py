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
    startup_context: str = "",
    tools: list | None = None,
    system_prompt_overlay: str = "",
    history: list[types.Content] | None = None,
):
    system_prompt = load_personality(personality_file)
    if system_prompt_overlay.strip():
        system_prompt = (
            f"{system_prompt}\n\n"
            "Current operating focus (this supplements, and does not replace, "
            "the personality and continuity above):\n"
            f"{system_prompt_overlay.strip()}"
        )
    client = genai.Client()
    chat = client.chats.create(
        model=model_name,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=temperature,
            tools=tools or [],
        ),
        history=history,
    )

    if startup_context.strip():
        seed_message = (
            f"{startup_context.strip()}\n\n"
            "Acknowledge readiness briefly in character without repeating this block."
        )
        chat.send_message(seed_message)

    return client, chat


def generate_reply(chat, user_text: str) -> str:
    response = chat.send_message(user_text)
    return (response.text or "").strip()