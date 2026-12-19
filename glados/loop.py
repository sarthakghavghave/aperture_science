from _thread import LockType
import os
from queue import Empty, Full, Queue
import sys
import threading
import time
from typing import Any, Callable
import numpy as np
import sounddevice as sd

from .audio_capture import play_audio, wait_for_prompt_or_alert
from .config import GladosConfig
from .hotkey import GlobalPushToTalk
from .llm import create_chat_session, generate_reply
from .memory.consolidation import save_session_handoff
from .memory.retrieval import build_startup_context
from .memory.store import MemoryStore
from .stt import load_stt_model, transcribe_audio
from .tools.countdown import LocalCountdownPlayer, extract_mode_and_action
from .tools.ksp_krpc import KRPCFlightMonitor
from .tools.registry import build_all_tools
from .tts import load_tts_voice, synthesize_speech

NO_SPEECH_WARNING = "No speech detected — try speaking you dangerous, mute lunatic."
KERBAL_MODE_OVERLAY = (
    "Keep your established GLaDOS personality and relationship with the user. "
    "Focus on Kerbal Space Program rocketry, verified flight telemetry, staging, "
    "orbital mechanics, and anomalies. Be concise and natural for speech. Treat "
    "Python-provided telemetry as the source of truth; do not invent readings. "
    "When current flight telemetry is provided with a user's question, use those "
    "values to ground the answer and explain relevant milestones or anomalies."
)
KERBAL_TOOL_NAMES = {
    "recall_memory",
    "save_memory",
    "forget_memory",
    "get_ksp_flight_status",
    "deactivate_kerbal_mode",
    "get_current_time",
    "set_reminder_or_alarm",
    "list_reminders",
    "cancel_reminder",
}
_SPEECH_LOCK = threading.Lock()


class _CombinedInputEvent:
    def __init__(self, *events: threading.Event | None) -> None:
        self._events = tuple(event for event in events if event is not None)

    def is_set(self) -> bool:
        return any(event.is_set() for event in self._events)


def _speak_text(voice: Any, text: str, *, label: str = "") -> None:
    if not text:
        return
    if label:
        print(f"{label}: {text}")
    _SPEECH_LOCK.acquire()
    try:
        audio_data, sample_rate = synthesize_speech(voice, text)
        if sample_rate is not None:
            play_audio(audio_data, sample_rate)
    except Exception as exc:
        print(f"[Audio Error]: {exc}")
    finally:
        _SPEECH_LOCK.release()


def _ask_and_speak(
    chat: Any,
    voice: Any,
    prompt_text: str,
    recent_turns: list[tuple[str, str]],
    *,
    record_turn: bool = True,
    timing_label: str = "LLM",
    context_prefix: str = "",
) -> bool:
    if not isinstance(prompt_text, str) or not prompt_text.strip():
        return False
    clean_prompt = prompt_text.strip()

    try:
        t0 = time.perf_counter()
        prompt = (
            f"{context_prefix.strip()}\n\n{clean_prompt}"
            if context_prefix.strip()
            else clean_prompt
        )
        reply = generate_reply(chat, prompt)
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


def _kerbal_tools(tools: list) -> list:
    return [
        tool
        for tool in tools
        if getattr(tool, "__name__", "") in KERBAL_TOOL_NAMES
    ]


def _start_telemetry_responder(
    chat: Any,
    event_queue: Queue[str],
    response_queue: Queue[tuple[str, str]],
    stop_event: threading.Event,
    active_event: threading.Event,
    response_ready: threading.Event,
    response_lock: LockType,
    log_warning: Callable[[str], None],
) -> threading.Thread:
    def run() -> None:
        while not stop_event.is_set():
            try:
                event = event_queue.get(timeout=0.5)
            except Empty:
                continue
            if not active_event.is_set():
                continue
            try:
                reply = generate_reply(chat, event)
                if reply and active_event.is_set():
                    with response_lock:
                        response_queue.put((event, reply))
                        response_ready.set()
            except Exception as exc:
                log_warning(f"LLM update failed: {exc}")

    worker = threading.Thread(
        target=run,
        name="glados-ksp-llm-responder",
        daemon=True,
    )
    worker.start()
    return worker


def _drain_telemetry_responses(
    response_queue: Queue[tuple[str, str]],
    voice: Any,
    recent_turns: list[tuple[str, str]],
    response_ready: threading.Event,
    response_lock: LockType,
) -> bool:
    spoke = False
    with response_lock:
        responses: list[tuple[str, str]] = []
        while True:
            try:
                responses.append(response_queue.get_nowait())
            except Empty:
                break
        response_ready.clear()

    for event, reply in responses:
        recent_turns.append((event, reply))
        _speak_text(voice, reply, label="[KSP flight update]")
        spoke = True
    return spoke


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
    alert_event: _CombinedInputEvent | threading.Event | None,
    *,
    ptt: GlobalPushToTalk | None = None,
    interrupt_event: threading.Event | None = None,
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
    interrupted = interrupt_event is not None and interrupt_event.is_set()
    if not got_line and interrupted and ptt is not None:
        ptt.consume_trigger()
    hotkey_triggered = (
        not got_line
        and not interrupted
        and ptt is not None
        and ptt.consume_trigger()
    )
    if not got_line and not hotkey_triggered:
        return ""

    user_cmd = raw_cmd.strip() if got_line else ""
    if user_cmd:
        if user_cmd.lower() in {"exit", "quit"}:
            return None
        return user_cmd

    frames: list[np.ndarray] = []
    stop_event = threading.Event()

    def _callback(
        indata: Any,
        _frame_count: int,
        _time_info: Any,
        _status: Any,
    ) -> None:
        if not stop_event.is_set():
            frames.append(indata.copy().reshape(-1))

    if _SPEECH_LOCK.locked():
        print("[PTT] Recording skipped while GLaDOS is speaking.")
        return ""

    ptt_label = "PTT hotkey" if hotkey_triggered else "ENTER"
    print(
        f"[Recording via {ptt_label}] Speak now; press the hotkey or ENTER to stop."
        if hotkey_triggered
        else "Recording... [Press ENTER or the PTT hotkey to stop]"
    )
    if ptt is not None:
        ptt.set_recording(True)
    try:
        with sd.InputStream(
            samplerate=cfg.mic_sample_rate,
            channels=1,
            dtype="float32",
            callback=_callback,
        ):
            while True:
                if ptt is not None and ptt.consume_trigger():
                    break
                if interrupt_event is not None and interrupt_event.is_set():
                    return ""
                if os.name == "nt" and sys.stdin.isatty():
                    import msvcrt

                    while msvcrt.kbhit():
                        key = msvcrt.getwch()
                        if key in ("\r", "\n"):
                            print()
                            stop_event.set()
                            break
                        if key in ("\x00", "\xe0"):
                            msvcrt.getwch()
                    if stop_event.is_set():
                        break
                time.sleep(0.05)
            stop_event.set()
    finally:
        stop_event.set()
        if ptt is not None:
            ptt.set_recording(False)
            ptt.event.clear()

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
    krpc_events: Queue[str] = Queue(maxsize=3)
    telemetry_responses: Queue[tuple[str, str]] = Queue()
    telemetry_response_lock = threading.Lock()
    telemetry_response_ready = threading.Event()
    kerbal_mode_active = threading.Event()
    kerbal_mode_changed = threading.Event()
    telemetry_stop = threading.Event()
    ksp_monitor: KRPCFlightMonitor

    def queue_krpc_event(summary: str) -> None:
        try:
            krpc_events.put_nowait(summary)
        except Full:
            ksp_monitor.log_warning("Skipping an update; the LLM responder is behind.")

    ksp_monitor = KRPCFlightMonitor(
        queue_krpc_event,
        log_path=cfg.tools_data_dir / "ksp_krpc.log",
    )

    def set_kerbal_mode(active: bool) -> None:
        if active:
            kerbal_mode_active.set()
            ksp_monitor.start()
        else:
            kerbal_mode_active.clear()
            ksp_monitor.stop()
            with telemetry_response_lock:
                while True:
                    try:
                        telemetry_responses.get_nowait()
                    except Empty:
                        break
                telemetry_response_ready.clear()
            while True:
                try:
                    krpc_events.get_nowait()
                except Empty:
                    break
        kerbal_mode_changed.set()

    all_tools, scheduler = build_all_tools(
        cfg,
        memory_store,
        ksp_monitor=ksp_monitor,
        on_kerbal_mode_change=set_kerbal_mode,
    )
    alert_event = getattr(scheduler, "alert_event", None)

    print("Loading GLaDOS voice (TTS) and ears (STT)...")
    t_load0 = time.perf_counter()
    voice = load_tts_voice(cfg.voice_model)
    stt_model = load_stt_model(cfg.stt_model_dir)
    print(f"Models loaded in {time.perf_counter() - t_load0:.2f}s.")

    countdown_player = LocalCountdownPlayer(synthesize_speech, play_audio)
    countdown_player.warm_digits(voice, start_from=10)
    media_hotkey_enabled = os.environ.get(
        "GLADOS_PTT_MEDIA_PLAY_PAUSE",
        "1",
    ).strip().lower() not in {"0", "false", "no", "off"}
    ptt = GlobalPushToTalk(
        os.environ.get("GLADOS_PTT_HOTKEY", "<ctrl>+g"),
        media_play_pause=media_hotkey_enabled,
        is_busy=_SPEECH_LOCK.locked,
    )

    chat_client, chat = create_chat_session(
        personality_file=cfg.personality_file,
        model_name=cfg.gemini_model,
        temperature=cfg.temperature,
        startup_context=startup_context,
        tools=all_tools,
    )
    telemetry_client, telemetry_chat = create_chat_session(
        personality_file=cfg.personality_file,
        model_name=cfg.gemini_model,
        temperature=cfg.temperature,
        system_prompt_overlay=KERBAL_MODE_OVERLAY,
    )
    telemetry_worker = _start_telemetry_responder(
        telemetry_chat,
        krpc_events,
        telemetry_responses,
        telemetry_stop,
        kerbal_mode_active,
        telemetry_response_ready,
        telemetry_response_lock,
        ksp_monitor.log_warning,
    )

    recent_turns: list[tuple[str, str]] = []
    active_prompt_mode = False

    def sync_chat_mode(current_chat: Any) -> tuple[Any, bool]:
        nonlocal active_prompt_mode, chat_client
        if not kerbal_mode_changed.is_set():
            return current_chat, active_prompt_mode
        kerbal_mode_changed.clear()
        requested_mode = kerbal_mode_active.is_set()
        if requested_mode == active_prompt_mode:
            return current_chat, active_prompt_mode

        history = current_chat.get_history()
        updated_client, updated_chat = create_chat_session(
            personality_file=cfg.personality_file,
            model_name=cfg.gemini_model,
            temperature=cfg.temperature,
            tools=_kerbal_tools(all_tools) if requested_mode else all_tools,
            system_prompt_overlay=KERBAL_MODE_OVERLAY if requested_mode else "",
            history=history,
        )
        chat_client = updated_client
        active_prompt_mode = requested_mode
        label = "active" if requested_mode else "inactive"
        print(f"[Kerbal Mode] Flight focus {label}; conversation history preserved.")
        return updated_chat, active_prompt_mode

    need_prompt = True
    print("GLaDOS Voice Core online.\n")

    try:
        ptt.start()
        while True:
            chat, _ = sync_chat_mode(chat)
            if _drain_due_alerts(
                scheduler,
                chat,
                voice,
                recent_turns,
                countdown_player,
            ):
                chat, _ = sync_chat_mode(chat)
                need_prompt = True
                continue

            _drain_telemetry_responses(
                telemetry_responses,
                voice,
                recent_turns,
                telemetry_response_ready,
                telemetry_response_lock,
            )
            user_text = _capture_user_input(
                stt_model,
                cfg,
                voice,
                _CombinedInputEvent(
                    alert_event,
                    telemetry_response_ready,
                    ptt.event,
                ),
                ptt=ptt,
                interrupt_event=alert_event,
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
                chat, _ = sync_chat_mode(chat)
                continue
            chat, _ = sync_chat_mode(chat)
            _drain_telemetry_responses(
                telemetry_responses,
                voice,
                recent_turns,
                telemetry_response_ready,
                telemetry_response_lock,
            )

            if not user_text:
                continue

            context_prefix = (
                "[CURRENT KSP FLIGHT TELEMETRY]\n"
                f"{ksp_monitor.latest_status()}\n"
                "Use these current readings as context for the user's question."
                if active_prompt_mode
                else ""
            )
            _ask_and_speak(
                chat,
                voice,
                user_text,
                recent_turns,
                record_turn=True,
                timing_label="LLM",
                context_prefix=context_prefix,
            )
            chat, _ = sync_chat_mode(chat)
    except KeyboardInterrupt:
        print("\n[Interrupted — saving session handoff...]")
    finally:
        ptt.stop()
        ksp_monitor.stop()
        telemetry_stop.set()
        telemetry_worker.join(timeout=5.0)
        saved = save_session_handoff(memory_store, chat, recent_turns.copy())
        if saved:
            _speak_text(voice, saved, label="[Saved handoff]")
        ksp_monitor.close()
        del chat_client, telemetry_client