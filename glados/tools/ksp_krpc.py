from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass(frozen=True)
class FlightTelemetry:
    scene: str
    vessel: str
    situation: str
    speed: float
    altitude: float
    pitch: float
    roll: float
    heading: float
    mass: float
    weight: float
    stage: int
    part_count: int
    apoapsis: float
    periapsis: float
    gee_force: float
    orbit_achieved: bool

    def summary(self) -> str:
        return (
            f"{self.scene} / {self.vessel}: {self.situation}; "
            f"speed {self.speed:.1f} m/s; "
            f"altitude {self.altitude:.0f} m; pitch {self.pitch:.1f} deg, "
            f"roll {self.roll:.1f} deg, heading {self.heading:.1f} deg; "
            f"mass {self.mass:.1f} t, weight {self.weight / 1000:.1f} kN; "
            f"stage {self.stage}, parts {self.part_count}; "
            f"apoapsis {self.apoapsis:.0f} m, periapsis {self.periapsis:.0f} m; "
            f"{self.gee_force:.1f} g; "
            f"orbit {'achieved' if self.orbit_achieved else 'not achieved'}"
        )


class KRPCFlightMonitor:
    """Poll flight telemetry off-thread and emit cooldown-limited event summaries."""

    def __init__(
        self,
        on_event: Callable[[str], None],
        *,
        poll_interval: float = 1.0,
        cooldown_seconds: float = 30.0,
        connection_factory: Callable[[], Any] | None = None,
        log_path: Path | None = None,
    ) -> None:
        self._on_event = on_event
        self.poll_interval = poll_interval
        self.cooldown_seconds = cooldown_seconds
        self._connection_factory = connection_factory
        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._latest: str | None = None
        self._console: subprocess.Popen | None = None
        self._logger = logging.getLogger(f"glados.krpc.{id(self)}")
        self._logger.setLevel(logging.INFO)
        self._logger.propagate = False
        self._log_handler: logging.Handler
        if log_path is None:
            self.log_path = None
            self._log_handler = logging.NullHandler()
        else:
            self.log_path = Path(log_path).resolve()
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_handler = logging.FileHandler(
                self.log_path,
                encoding="utf-8",
            )
            self._log_handler.setFormatter(
                logging.Formatter("%(asctime)s %(levelname)s %(message)s")
            )
        self._logger.addHandler(self._log_handler)

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        with self._lifecycle_lock:
            if self.is_running and not self._stop_event.is_set():
                return
            if self.is_running:
                self._thread.join(6.0)
                if self.is_running:
                    self.log_warning("Previous connection is still stopping.")
                    return
            self._stop_event.clear()
            self._open_log_console()
            self._logger.info("kRPC flight monitor started.")
            self._thread = threading.Thread(
                target=self._monitor_loop,
                name="glados-ksp-krpc",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout: float = 6.0) -> None:
        with self._lifecycle_lock:
            self._stop_event.set()
            thread = self._thread
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout)
            if thread is not None and not thread.is_alive():
                self._thread = None
            elif thread is not None:
                self.log_warning("Monitor connection is still stopping.")
        self._close_log_console()
        with self._lock:
            self._latest = None

    def close(self) -> None:
        self.stop()
        self._logger.info("kRPC flight monitor stopped.")
        self._logger.removeHandler(self._log_handler)
        self._log_handler.close()

    def log_warning(self, message: str) -> None:
        self._logger.warning(message)

    def _open_log_console(self) -> None:
        if self.log_path is None or os.name != "nt":
            return
        if self._console is not None and self._console.poll() is None:
            return
        quoted_path = str(self.log_path).replace("'", "''")
        command = (
            "$host.UI.RawUI.WindowTitle = 'GLaDOS KSP kRPC'; "
            f"Get-Content -LiteralPath '{quoted_path}' -Tail 30 -Wait"
        )
        try:
            self._console = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NoExit",
                    "-Command",
                    command,
                ],
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            self._logger.warning("Could not open the separate log console: %s", exc)

    def _close_log_console(self) -> None:
        console = self._console
        self._console = None
        if console is None or console.poll() is not None:
            return
        try:
            console.terminate()
            console.wait(timeout=2.0)
        except (OSError, subprocess.SubprocessError) as exc:
            self._logger.warning("Could not close the log console: %s", exc)

    def latest_status(self) -> str:
        with self._lock:
            return self._latest or "No KSP flight telemetry is available."

    def _connect(self) -> Any:
        if self._connection_factory is not None:
            return self._connection_factory()
        import krpc

        return krpc.connect(
            name="GLaDOS flight monitor",
            address="127.0.0.1",
            port=50000,
            timeout=3.0,
            stall_timeout=3.0,
        )

    def _read_flight(self, space_center: Any, scene: str) -> FlightTelemetry:
        vessel = space_center.active_vessel
        flight = vessel.flight()
        altitude = float(flight.mean_altitude)
        mass = float(vessel.mass)
        body = vessel.orbit.body
        radius = float(body.equatorial_radius) + altitude
        gravity = float(body.gravitational_parameter) / (radius * radius)
        situation = str(vessel.situation).split(".")[-1].lower()
        atmosphere_depth = float(getattr(body, "atmosphere_depth", 0.0))
        periapsis = float(vessel.orbit.periapsis)
        return FlightTelemetry(
            scene=scene,
            vessel=str(vessel.name),
            situation=situation,
            speed=float(flight.speed),
            altitude=altitude,
            pitch=float(flight.pitch),
            roll=float(flight.roll),
            heading=float(flight.heading),
            mass=mass,
            weight=mass * 1000 * gravity,
            stage=int(vessel.control.current_stage),
            part_count=len(vessel.parts.all),
            apoapsis=float(vessel.orbit.apoapsis),
            periapsis=periapsis,
            gee_force=float(flight.g_force),
            orbit_achieved=(
                situation == "orbiting"
                and periapsis > atmosphere_depth
            ),
        )

    def _detect_events(
        self,
        previous: FlightTelemetry | None,
        current: FlightTelemetry,
        seen_speed: set[int],
        seen_altitude: set[int],
    ) -> list[str]:
        events: list[str] = []
        if previous is not None:
            if current.situation != previous.situation:
                events.append(
                    f"Flight status changed from {previous.situation} to {current.situation}."
                )
            if current.stage != previous.stage:
                events.append(f"Stage changed from {previous.stage} to {current.stage}.")
            if current.part_count < previous.part_count:
                lost = previous.part_count - current.part_count
                label = "Possible structural failure or part loss"
                if current.stage != previous.stage:
                    label = "Parts detached during staging"
                events.append(
                    f"{label}: part count fell by {lost} "
                    f"({previous.part_count} to {current.part_count})."
                )
                if current.gee_force >= 10:
                    events.append(
                        f"Possible burst or explosion: {current.gee_force:.1f} g "
                        "with a sudden part-count drop."
                    )
            elif current.part_count > previous.part_count:
                events.append(
                    f"Part count increased from {previous.part_count} "
                    f"to {current.part_count}."
                )
            if previous.gee_force < 10 <= current.gee_force:
                events.append(f"High acceleration event: {current.gee_force:.1f} g.")
            if not previous.orbit_achieved and current.orbit_achieved:
                events.append("Stable orbit achieved above the atmosphere.")

        if current.orbit_achieved and previous is None:
            events.append("Telemetry connected with the vessel already in orbit.")

        for threshold in (100, 300, 600, 1000):
            if current.speed >= threshold and threshold not in seen_speed:
                seen_speed.add(threshold)
                events.append(f"Velocity milestone: {threshold} m/s.")

        for threshold in (1_000, 10_000, 50_000, 70_000, 100_000):
            if current.altitude >= threshold and threshold not in seen_altitude:
                seen_altitude.add(threshold)
                if threshold == 70_000:
                    events.append("Karman line crossed at 70,000 m.")
                else:
                    events.append(f"Altitude milestone: {threshold:,} m.")

        return events

    def _emit_if_ready(
        self,
        pending: list[str],
        last_emitted: float,
        telemetry: FlightTelemetry,
    ) -> float:
        now = time.monotonic()
        if not pending or now - last_emitted < self.cooldown_seconds:
            return last_emitted

        summary = (
            "[KSP FLIGHT EVENT] "
            + " ".join(pending)
            + " Current telemetry: "
            + telemetry.summary()
            + " Respond briefly in character; do not invent facts."
        )
        try:
            self._logger.info(
                "Detected flight event: %s | %s",
                " ".join(pending),
                telemetry.summary(),
            )
            self._on_event(summary)
        except Exception as exc:
            self._logger.exception("Event delivery failed: %s", exc)
        pending.clear()
        return now

    def _monitor_loop(self) -> None:
        last_error_log = 0.0
        pending: list[str] = []
        last_emitted = float("-inf")
        seen_speed: set[int] = set()
        seen_altitude: set[int] = set()
        last_status_log = 0.0
        last_scene: str | None = None
        previous: FlightTelemetry | None = None
        last_telemetry: FlightTelemetry | None = None
        telemetry_loss_reported = False
        editor_scenes = {"editor_vab", "editor_sph", "mission_builder"}
        while not self._stop_event.is_set():
            connection = None
            try:
                connection = self._connect()
                space_center = connection.space_center
                with self._lock:
                    self._latest = "Connected to KSP; waiting for a flight scene."
                self._logger.info("Connected to the KSP kRPC server.")
                while not self._stop_event.is_set():
                    scene = str(connection.krpc.game_scene).split(".")[-1].lower()
                    if scene != last_scene:
                        self._logger.info("KSP scene changed to %s.", scene)
                        last_scene = scene
                    if "flight" not in scene.lower():
                        if previous is not None and scene not in editor_scenes:
                            pending.append(
                                "The game left the flight scene. The vessel may have landed, "
                                "returned to a tracking scene, or been destroyed."
                            )
                        if previous is not None:
                            seen_speed.clear()
                            seen_altitude.clear()
                            if scene in editor_scenes:
                                pending.clear()
                                last_telemetry = None
                        previous = None
                        telemetry_loss_reported = False
                        with self._lock:
                            self._latest = f"KSP scene is {scene}; flight telemetry paused."
                        if pending and last_telemetry is not None:
                            last_emitted = self._emit_if_ready(
                                pending,
                                last_emitted,
                                last_telemetry,
                            )
                        self._stop_event.wait(self.poll_interval)
                        continue

                    try:
                        telemetry = self._read_flight(space_center, scene)
                    except Exception:
                        if previous is not None and not telemetry_loss_reported:
                            pending.append(
                                "Telemetry was lost during active flight; possible vessel "
                                "destruction or a temporary kRPC interruption."
                            )
                            telemetry_loss_reported = True
                        with self._lock:
                            if last_telemetry is not None:
                                self._latest = (
                                    "Telemetry temporarily unavailable; last flight sample: "
                                    + last_telemetry.summary()
                                )
                        if pending and last_telemetry is not None:
                            last_emitted = self._emit_if_ready(
                                pending,
                                last_emitted,
                                last_telemetry,
                            )
                        raise
                    telemetry_loss_reported = False
                    last_telemetry = telemetry
                    with self._lock:
                        self._latest = telemetry.summary()
                    now = time.monotonic()
                    if now - last_status_log >= 5.0:
                        self._logger.info("Flight telemetry: %s", telemetry.summary())
                        last_status_log = now
                    pending.extend(
                        self._detect_events(
                            previous,
                            telemetry,
                            seen_speed,
                            seen_altitude,
                        )
                    )
                    previous = telemetry
                    last_emitted = self._emit_if_ready(
                        pending,
                        last_emitted,
                        telemetry,
                    )
                    self._stop_event.wait(self.poll_interval)
            except ImportError as exc:
                with self._lock:
                    self._latest = "kRPC is unavailable; install the krpc package."
                self._logger.error("Optional krpc package is unavailable: %s", exc)
                return
            except Exception as exc:
                if not self._stop_event.is_set():
                    with self._lock:
                        if last_telemetry is not None:
                            self._latest = (
                                "KSP connection unavailable; last flight sample: "
                                + last_telemetry.summary()
                            )
                        else:
                            self._latest = "KSP telemetry unavailable; reconnecting."
                    if previous is not None and not telemetry_loss_reported:
                        pending.append(
                            "The kRPC connection was lost during active flight; possible "
                            "vessel destruction or a temporary connection interruption."
                        )
                        telemetry_loss_reported = True
                    if pending and last_telemetry is not None:
                        last_emitted = self._emit_if_ready(
                            pending,
                            last_emitted,
                            last_telemetry,
                        )
                    now = time.monotonic()
                    if now - last_error_log >= 15:
                        self._logger.warning(
                            "Connection or telemetry error; retrying: %s",
                            exc,
                        )
                        last_error_log = now
                    self._stop_event.wait(3.0)
            finally:
                if connection is not None:
                    try:
                        connection.close()
                    except Exception as exc:
                        if not self._stop_event.is_set():
                            self._logger.warning("Disconnect error: %s", exc)


def build_ksp_tools(monitor: KRPCFlightMonitor) -> list:
    def get_ksp_flight_status() -> str:
        """Report the latest cached KSP flight telemetry when Kerbal Mode is active."""
        return monitor.latest_status()

    return [get_ksp_flight_status]
