from queue import Empty
import threading
import time
from typing import Any
import numpy as np
import sounddevice as sd

from .audio_capture import play_audio, record_push_to_talk, wait_for_prompt_or_alert
from .config import GladosConfig
from .llm import create_chat_session, generate_reply
from .memory.consolidation import save_session_handoff
from .memory.retrieval import build_startup_context
from .memory.store import MemoryStore
from .stt import load_stt_model, transcribe_audio
from .tools.countdown import LocalCountdownPlayer, extract_mode_and_action
from .tools.registry import build_all_tools
from .tts import load_tts_voice, synthesize_speech

NO_SPEECH_WARNING = "No speech detected — try speaking you dangerous, mute lunatic."


def _speak_text(voice: Any, text: str, *, label: str = "") -> None:
    if not text:
        return
    if label:
        print(f"{label}: {text}")
    try:
        audio_data, sample_rate = synthesize_speech(voice, text)
        if sample_rate is not None:
            play_audio(audio_data, sample_rate)
    except Exception as exc:
        print(f"[Audio Error]: {exc}")


def _ask_and_speak(
    chat: Any,
    voice: Any,
    prompt_text: str,
    recent_turns: list[tuple[str, str]],
    *,
    record_turn: bool = True,
    timing_label: str = "LLM",
) -> bool:
    if not isinstance(prompt_text, str) or not prompt_text.strip():
        return False
    clean_prompt = prompt_text.strip()

    try:
        t0 = time.perf_counter()
        reply = generate_reply(chat, clean_prompt)
        t1 = time.perf_counter()

        if not reply:
            print("[Warning]: Empty response from model.")
            return False

        if record_turn:
            recent_turns.append((clean_prompt, reply))

        _speak_text(voice, reply, label=f"GLaDOS ({t1 - t0:.2f}s {timing_label})")
        return True
    except Exception as exc:
        print(f"[Error]: {exc}")
        return False


def _drain_due_alerts(
    scheduler: Any,
    chat: Any,
    voice: Any,
    recent_turns: list[tuple[str, str]],
    countdown_player: LocalCountdownPlayer,
) -> bool:
    fired_any = False
    while True:
        try:
            due = scheduler.alert_queue.get_nowait()
        except Empty:
            break

        fired_any = True
        phase = str(due.get("phase") or "due")
        kind = str(due.get("kind") or "reminder")
        title = str(due.get("title") or "Scheduled item")

        if phase == "countdown":
            mode, action = extract_mode_and_action(title, kind=kind)
            secs = int(due.get("countdown_seconds") or 10)
            countdown_player.run_countdown(
                voice,
                mode=mode,
                action=action,
                seconds=secs,
            )
            continue

        alert_prompt = (
            f"[SCHEDULED {kind.upper()} DUE NOW] Task/Message: '{title}'. "
            "Announce this in character, and if this describes an actionable task "
            "(such as closing or opening an allowed app), call the appropriate tool now."
        )
        _ask_and_speak(
            chat,
            voice,
            alert_prompt,
            recent_turns,
            record_turn=False,
            timing_label=f"Alert/{kind}",
        )

    alert_event = getattr(scheduler, "alert_event", None)
    if alert_event is not None and scheduler.alert_queue.empty():
        alert_event.clear()

    return fired_any


def _capture_user_input(
    stt_model: Any,
    cfg: GladosConfig,
    voice: Any,
    alert_event: threading.Event | None,
    *,
    show_prompt: bool = True,
) -> str | None:
    """Returns:
    - None: user requested exit ('exit'/'quit')
    - "": interrupted by alert or no speech detected
    - non-empty str: typed or transcribed input
    """
    got_line, raw_cmd = wait_for_prompt_or_alert(
        "\n[Press ENTER to speak, or type text / 'exit']: ",
        alert_event=alert_event,
        show_prompt=show_prompt,
    )
    if not got_line:
        return ""

    user_cmd = raw_cmd.strip()
    if user_cmd:
        if user_cmd.lower() in {"exit", "quit"}:
            return None
        return user_cmd

    # User pressed ENTER on an empty line -> record mic speech until next ENTER
    frames: list[np.ndarray] = []
    stop_event = threading.Event()

    def _callback(indata: Any, frame_count: int, time_info: Any, status: Any) -> None:
        if not stop_event.is_set():
            frames.append(indata.copy().reshape(-1))

    with sd.InputStream(
        samplerate=cfg.mic_sample_rate,
        channels=1,
        dtype="float32",
        callback=_callback,
    ):
        input("Recording... [Press ENTER to stop]")
        stop_event.set()

    audio_arr = np.concatenate(frames) if frames else np.array([], dtype=np.float32)

    t_stt0 = time.perf_counter()
    user_text = transcribe_audio(
        stt_model,
        audio_arr,
        sample_rate=cfg.mic_sample_rate,
    )
    t_stt1 = time.perf_counter()

    if not user_text or not str(user_text).strip():
        _speak_text(voice, NO_SPEECH_WARNING, label="[Warning]")
        return ""

    cleaned = str(user_text).strip()
    print(f"You ({t_stt1 - t_stt0:.2f}s STT): {cleaned}")
    return cleaned


def run_assistant(cfg: GladosConfig) -> None:
    memory_store = MemoryStore(cfg.memory_data_dir)
    startup_context = build_startup_context(memory_store)
    all_tools, scheduler = build_all_tools(cfg, memory_store)
    alert_event = getattr(scheduler, "alert_event", None)

    print("Loading GLaDOS voice (TTS) and ears (STT)...")
    t_load0 = time.perf_counter()
    voice = load_tts_voice(cfg.voice_model)
    stt_model = load_stt_model(cfg.stt_model_dir)
    print(f"Models loaded in {time.perf_counter() - t_load0:.2f}s.")

    countdown_player = LocalCountdownPlayer(synthesize_speech, play_audio)
    countdown_player.warm_digits(voice, start_from=10)

    _client, chat = create_chat_session(
        personality_file=cfg.personality_file,
        model_name=cfg.gemini_model,
        temperature=cfg.temperature,
        startup_context=startup_context,
        tools=all_tools,
    )

    recent_turns: list[tuple[str, str]] = []
    need_prompt = True
    print("GLaDOS Voice Core online.\n")

    try:
        while True:
            if _drain_due_alerts(
                scheduler,
                chat,
                voice,
                recent_turns,
                countdown_player,
            ):
                need_prompt = True
                continue

            user_text = _capture_user_input(
                stt_model,
                cfg,
                voice,
                alert_event,
                show_prompt=need_prompt,
            )
            need_prompt = True

            if user_text is None:
                break

            if _drain_due_alerts(
                scheduler,
                chat,
                voice,
                recent_turns,
                countdown_player,
            ):
                continue

            if not user_text:
                continue

            _ask_and_speak(
                chat,
                voice,
                user_text,
                recent_turns,
                record_turn=True,
                timing_label="LLM",
            )
    except KeyboardInterrupt:
        print("\n[Interrupted — saving session handoff...]")
    finally:
        saved = save_session_handoff(memory_store, chat, recent_turns)
        if saved:
            _speak_text(voice, saved, label="[Saved handoff]")