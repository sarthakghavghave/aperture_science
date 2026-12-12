import time
from .audio_capture import play_audio, record_push_to_talk
from .config import GladosConfig
from .llm import create_chat_session, generate_reply
from .memory.consolidation import save_session_handoff
from .memory.retrieval import build_startup_context
from .memory.store import MemoryStore
from .memory.tools import build_memory_tools
from .stt import load_stt_model, transcribe_audio
from .tts import load_tts_voice, synthesize_speech


def run_assistant(cfg: GladosConfig) -> None:
    memory_store = MemoryStore(cfg.memory_data_dir)
    startup_context = build_startup_context(memory_store)
    memory_tools = build_memory_tools(memory_store)

    print("Loading GLaDOS voice (TTS) and ears (STT)...")
    t_load0 = time.perf_counter()
    voice = load_tts_voice(cfg.voice_model)
    stt_model = load_stt_model(cfg.stt_model_dir)
    print(f"Models loaded in {time.perf_counter() - t_load0:.2f}s.")

    _client, chat = create_chat_session(
        personality_file=cfg.personality_file,
        model_name=cfg.gemini_model,
        temperature=cfg.temperature,
        startup_context=startup_context,
	tools=memory_tools,
    )

    recent_turns: list[tuple[str, str]] = []
    print("GLaDOS Voice Core online.\n")

    try:
        while True:
            captured = record_push_to_talk(sample_rate=cfg.mic_sample_rate)

            if isinstance(captured, str):
                if captured.lower() in {"exit", "quit"}:
                    break
                user_text = captured
            else:
                t_stt0 = time.perf_counter()
                user_text = transcribe_audio(
                    stt_model,
                    captured,
                    sample_rate=cfg.mic_sample_rate,
                )
                t_stt1 = time.perf_counter()
                if not user_text:
                    print("[No speech detected — try speaking a bit louder or longer.]")
                    continue
                print(f"You ({t_stt1 - t_stt0:.2f}s STT): {user_text}")

            try:
                t0 = time.perf_counter()
                reply = generate_reply(chat, user_text)
                t1 = time.perf_counter()

                if not reply:
                    print("[Warning]: Empty response from model.")
                    continue

                recent_turns.append((user_text, reply))
                print(f"GLaDOS ({t1 - t0:.2f}s LLM): {reply}")

                t2 = time.perf_counter()
                audio_data, sample_rate = synthesize_speech(voice, reply)
                if sample_rate is not None:
                    play_audio(audio_data, sample_rate)
                t3 = time.perf_counter()
                print(f"[TTS took {t3 - t2:.2f}s]")
            except Exception as exc:
                print(f"[Error]: {exc}")
    except KeyboardInterrupt:
        print("\n[Interrupted — saving session handoff...]")
    finally:
        saved = save_session_handoff(memory_store, chat, recent_turns)
        if saved:
            print(f"[Saved handoff]: {saved}")