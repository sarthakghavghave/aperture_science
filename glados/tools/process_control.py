import csv
import ctypes
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Callable
from ctypes import wintypes

# Request window closure only; do not escalate to /F.
ALLOW_FORCE_TERMINATION = True


class ProcessController:
    def __init__(
        self,
        shortcuts_path: Path,
        open_app_callback: Callable[[str], str],
        *,
        kill_tree: bool = True,
        poll_interval: float = 0.2,
        exit_wait_seconds: float = 3.0,
        open_ksp_callback: Callable[[], str] | None = None,
        on_kerbal_mode_change: Callable[[bool], None] | None = None,
    ) -> None:
        self.shortcuts_path = Path(shortcuts_path)
        self._open_app = open_app_callback
        self._open_ksp = open_ksp_callback
        self._on_kerbal_mode_change = on_kerbal_mode_change
        self.kill_tree = kill_tree
        self.poll_interval = poll_interval
        self.exit_wait_seconds = exit_wait_seconds

    def _load_config(self) -> dict[str, Any]:
        if not self.shortcuts_path.exists():
            raise FileNotFoundError(f"Shortcuts config not found: {self.shortcuts_path}")
        raw = json.loads(self.shortcuts_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Shortcuts config root must be a JSON object.")
        return raw

    def _set_kerbal_mode(self, active: bool) -> None:
        if self._on_kerbal_mode_change is None:
            return
        try:
            self._on_kerbal_mode_change(active)
        except Exception as exc:
            print(f"[Kerbal Mode] State transition callback failed: {exc}")

    def _get_allowlist(self, data: dict[str, Any] | None = None) -> dict[str, str]:
        cfg = data if data is not None else self._load_config()
        raw_allow = cfg.get("allowed_processes", {})
        if not isinstance(raw_allow, dict):
            return {}

        cleaned: dict[str, str] = {}
        for alias, exe_name in raw_allow.items():
            a = str(alias).strip().lower()
            e = str(exe_name).strip()
            if a and e:
                cleaned[a] = e
        return cleaned

    def _resolve_allowlisted_exe(
        self, target: str, allowlist: dict[str, str]
    ) -> tuple[str, str] | None:
        q = target.strip().lower()
        if not q:
            return None

        if q in allowlist:
            return q, allowlist[q]

        for alias, exe_name in allowlist.items():
            exe_lower = exe_name.lower()
            if q == exe_lower or q == exe_lower.removesuffix(".exe"):
                return alias, exe_name

        return None

    def is_process_running(self, exe_name: str) -> bool:
        try:
            return self._is_process_running_checked(exe_name)
        except (subprocess.SubprocessError, OSError, RuntimeError):
            return False

    def _is_process_running_checked(self, exe_name: str) -> bool:
        try:
            proc = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (subprocess.SubprocessError, OSError) as exc:
            raise RuntimeError(f"Could not query tasklist: {exc}") from exc

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise RuntimeError(
                detail or f"tasklist exited with code {proc.returncode}"
            )

        out = proc.stdout.strip()
        if not out or out.startswith("INFO:"):
            return False

        target = exe_name.lower()
        for line in out.splitlines():
            # CSV format from tasklist is "image.exe","PID","Session Name",...
            first_col = line.split(",", 1)[0].strip().strip('"').lower()
            if first_col == target:
                return True
        return False

    def _wait_until_stopped(self, exe_name: str, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.is_process_running(exe_name):
                return True
            time.sleep(self.poll_interval)
        return not self.is_process_running(exe_name)

    def _process_ids(self, exe_name: str) -> set[int]:
        proc = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise RuntimeError(detail or f"tasklist exited with code {proc.returncode}")

        process_ids: set[int] = set()
        for row in csv.reader(proc.stdout.splitlines()):
            if len(row) < 2 or row[0].strip().lower() != exe_name.lower():
                continue
            try:
                process_ids.add(int(row[1]))
            except ValueError:
                continue
        return process_ids

    def _window_close_counts(self, exe_name: str, *, send_close: bool) -> tuple[int, int]:
        if os.name != "nt":
            raise OSError("Graceful window close is only supported on Windows.")

        process_ids = self._process_ids(exe_name)
        if not process_ids:
            return 0, 0

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        enum_windows_proc = ctypes.WINFUNCTYPE(
            wintypes.BOOL,
            wintypes.HWND,
            wintypes.LPARAM,
        )
        user32.EnumWindows.argtypes = [enum_windows_proc, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.PostMessageW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.PostMessageW.restype = wintypes.BOOL

        visible_windows = 0
        close_requests = 0

        @enum_windows_proc
        def visit_window(hwnd: int, _lparam: int) -> bool:
            nonlocal visible_windows, close_requests
            del _lparam
            if not user32.IsWindowVisible(hwnd):
                return True

            window_pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
            if window_pid.value not in process_ids:
                return True

            visible_windows += 1
            if send_close and user32.PostMessageW(hwnd, 0x0010, 0, 0):
                close_requests += 1
            return True

        if not user32.EnumWindows(visit_window, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return visible_windows, close_requests

    def _run_taskkill(self, exe_name: str, *, force: bool = False) -> subprocess.CompletedProcess[str]:
        cmd = ["taskkill"]
        if force:
            cmd.append("/F")
        cmd.extend(["/IM", exe_name])
        if self.kill_tree:
            cmd.append("/T")

        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )

    def _close_single_allowlisted(
        self,
        alias: str,
        exe_name: str,
        *,
        force: bool = False,
    ) -> str:
        if not self.is_process_running(exe_name):
            return f"'{alias}' ({exe_name}) is not currently running."

        if force and ALLOW_FORCE_TERMINATION:
            try:
                force_result = self._run_taskkill(exe_name, force=True)
            except (subprocess.SubprocessError, OSError) as exc:
                return f"Error force-closing '{alias}' ({exe_name}): {exc}"

            if self._wait_until_stopped(exe_name, self.exit_wait_seconds):
                print(f"[Process Control] {exe_name} force closed")
                return f"Force-closed '{alias}' ({exe_name})."

            detail = (force_result.stderr or force_result.stdout).strip()
            suffix = f" ({detail})" if detail else ""
            return f"Could not force-close '{alias}' ({exe_name}){suffix}."

        try:
            visible_windows, close_requests = self._window_close_counts(
                exe_name,
                send_close=True,
            )
        except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
            return f"Error attempting to close '{alias}' ({exe_name}): {exc}"

        if self._wait_until_stopped(exe_name, self.exit_wait_seconds):
            print(f"[Process Control] {exe_name} closed")
            return f"Gracefully closed '{alias}' ({exe_name})."

        try:
            remaining_windows, _ = self._window_close_counts(
                exe_name,
                send_close=False,
            )
        except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
            return f"Close request sent to '{alias}' ({exe_name}), but status check failed: {exc}"

        if not ALLOW_FORCE_TERMINATION:
            if visible_windows == 0:
                return (
                    f"'{alias}' ({exe_name}) is running but has no visible window "
                    "to close gracefully."
                )
            if remaining_windows == 0:
                return (
                    f"Gracefully closed '{alias}' ({exe_name}) windows; background "
                    "processes are still running."
                )
            return (
                f"Sent graceful close to {close_requests} window(s) for "
                f"'{alias}' ({exe_name}), but {remaining_windows} window(s) remain open."
            )

        try:
            force_result = self._run_taskkill(exe_name, force=True)
        except (subprocess.SubprocessError, OSError) as exc:
            return f"Error force-closing '{alias}' ({exe_name}): {exc}"

        if self._wait_until_stopped(exe_name, self.exit_wait_seconds):
            print(f"[Process Control] {exe_name} force closed")
            return f"Force-closed '{alias}' ({exe_name})."

        detail = (force_result.stderr or force_result.stdout).strip() or detail
        suffix = f" ({detail})" if detail else ""
        return f"Could not close '{alias}' ({exe_name}){suffix}."

    def check_and_close_app(self, app_or_process: str, *, force: bool = False) -> str:
        try:
            allowlist = self._get_allowlist()
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            return f"Failed to load process allowlist: {exc}"

        resolved = self._resolve_allowlisted_exe(app_or_process, allowlist)
        if not resolved:
            allowed_names = ", ".join(sorted(allowlist.keys())) or "none"
            return (
                f"'{app_or_process}' is not on the allowed processes list. "
                f"Allowed apps: {allowed_names}."
            )

        alias, exe_name = resolved
        return self._close_single_allowlisted(alias, exe_name, force=force)

    def run_kerbal_mode(self) -> str:
        try:
            data = self._load_config()
            allowlist = self._get_allowlist(data)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            return f"Failed to load Kerbal Mode configuration: {exc}"

        raw_close = data.get("kerbal_mode_close", [])
        requested_close = raw_close if isinstance(raw_close, list) else []

        results: list[str] = []
        for item in requested_close:
            item_str = str(item).strip()
            if not item_str:
                continue
            resolved = self._resolve_allowlisted_exe(item_str, allowlist)
            if not resolved:
                results.append(f"Skipped '{item_str}' (not in allowed_processes).")
                continue
            alias, exe_name = resolved
            results.append(self._close_single_allowlisted(alias, exe_name))

        ksp_resolved = self._resolve_allowlisted_exe("ksp", allowlist)
        if not ksp_resolved:
            results.append("'ksp' is not on the allowed processes list; KSP not launched.")
            return " | ".join(results)

        _, ksp_exe = ksp_resolved
        try:
            ksp_running = self._is_process_running_checked(ksp_exe)
        except (subprocess.SubprocessError, OSError, RuntimeError) as exc:
            results.append(f"Could not verify whether KSP is running; KSP not launched: {exc}")
            return " | ".join(results)

        if ksp_running:
            ksp_status = "KSP is already running; Kerbal Mode activated."
            results.append(ksp_status)
            self._set_kerbal_mode(True)
            print("[Process Control] Kerbal Mode Activated")
            return " | ".join(results)

        try:
            ksp_status = (
                self._open_ksp()
                if self._open_ksp is not None
                else self._open_app("ksp")
            )
            print(f"[Process Control] Kerbal Mode Activated")
        except Exception as exc:
            print(f"[Kerbal Mode] Failed to activate")
            ksp_status = f"Failed to launch KSP: {exc}"

        results.append(ksp_status)
        if ksp_status.lower().startswith("launched"):
            self._set_kerbal_mode(True)
        return " | ".join(results)

    def deactivate_kerbal_mode(self, *, force: bool = False) -> str:
        self._set_kerbal_mode(False)
        try:
            allowlist = self._get_allowlist()
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            return f"Failed to load process allowlist: {exc}"

        resolved = self._resolve_allowlisted_exe("ksp", allowlist)
        if not resolved:
            return "'ksp' is not on the allowed processes list."

        alias, exe_name = resolved
        print(f"[Process Control] Kerbal Mode Deactivated")
        return self._close_single_allowlisted(alias, exe_name, force=force)


def build_process_tools(
    shortcuts_path: Path,
    open_app_callback: Callable[[str], str],
    open_ksp_callback: Callable[[], str] | None = None,
    on_kerbal_mode_change: Callable[[bool], None] | None = None,
) -> list:
    controller = ProcessController(
        shortcuts_path,
        open_app_callback,
        open_ksp_callback=open_ksp_callback,
        on_kerbal_mode_change=on_kerbal_mode_change,
    )

    def close_application(app_name: str, force: bool = False) -> str:
        """Check if an allowlisted application is running in the background and
        close it safely. Only works for apps in the user's allowed_processes list.
        Uses graceful shutdown first unless force=True.
        """
        return controller.check_and_close_app(app_name, force=force)

    def activate_kerbal_mode() -> str:
        """Activate Kerbal Mode: close allowlisted non-essential background apps
        (such as WhatsApp or Telegram) and launch Kerbal Space Program.
        """
        return controller.run_kerbal_mode()

    def deactivate_kerbal_mode(force: bool = False) -> str:
        """Deactivate Kerbal Mode: close the running Kerbal Space Program game
        if it is on the allowed processes list. Uses graceful shutdown first
        unless force=True.
        """
        return controller.deactivate_kerbal_mode(force=force)

    return [close_application, activate_kerbal_mode, deactivate_kerbal_mode]