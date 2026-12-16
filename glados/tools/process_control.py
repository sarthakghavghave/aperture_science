import json
import subprocess
import time
from pathlib import Path
from typing import Any, Callable


class ProcessController:
    def __init__(
        self,
        shortcuts_path: Path,
        open_app_callback: Callable[[str], str],
        *,
        kill_tree: bool = True,
        poll_interval: float = 0.2,
        exit_wait_seconds: float = 2.0,
        open_ksp_callback: Callable[[], str] | None = None,
    ) -> None:
        self.shortcuts_path = Path(shortcuts_path)
        self._open_app = open_app_callback
        self._open_ksp = open_ksp_callback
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
            proc = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (subprocess.SubprocessError, OSError):
            return False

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

    def _close_single_allowlisted(self, alias: str, exe_name: str) -> str:
        if not self.is_process_running(exe_name):
            return f"'{alias}' ({exe_name}) is not currently running."

        try:
            self._run_taskkill(exe_name, force=False)
        except (subprocess.SubprocessError, OSError) as exc:
            return f"Error attempting to close '{alias}' ({exe_name}): {exc}"

        if self._wait_until_stopped(exe_name, self.exit_wait_seconds):
            print(f"[Process Control] {exe_name} closed")
            return f"Closed '{alias}' ({exe_name})."

        try:
            force = self._run_taskkill(exe_name, force=True)
            print(f"[Process Control] {exe_name} force closed")
        except (subprocess.SubprocessError, OSError) as exc:
            return f"Error force-closing '{alias}' ({exe_name}): {exc}"

        if self._wait_until_stopped(exe_name, self.exit_wait_seconds):
            return f"Force-closed '{alias}' ({exe_name})."

        detail = (force.stderr or force.stdout).strip()
        suffix = f" ({detail})" if detail else ""
        return f"Could not close '{alias}' ({exe_name}){suffix}."

    def check_and_close_app(self, app_or_process: str) -> str:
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
        return self._close_single_allowlisted(alias, exe_name)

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
        return " | ".join(results)

    def deactivate_kerbal_mode(self) -> str:
        try:
            allowlist = self._get_allowlist()
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            return f"Failed to load process allowlist: {exc}"

        resolved = self._resolve_allowlisted_exe("ksp", allowlist)
        if not resolved:
            return "'ksp' is not on the allowed processes list."

        alias, exe_name = resolved
        print(f"[Process Control] Kerbal Mode Deactivated")
        return self._close_single_allowlisted(alias, exe_name)


def build_process_tools(
    shortcuts_path: Path,
    open_app_callback: Callable[[str], str],
    open_ksp_callback: Callable[[], str] | None = None,
) -> list:
    controller = ProcessController(
        shortcuts_path,
        open_app_callback,
        open_ksp_callback=open_ksp_callback,
    )

    def close_application(app_name: str) -> str:
        """Check if an allowlisted application is running in the background and
        close it safely. Only works for apps in the user's allowed_processes list.
        """
        return controller.check_and_close_app(app_name)

    def activate_kerbal_mode() -> str:
        """Activate Kerbal Mode: close allowlisted non-essential background apps
        (such as WhatsApp or Telegram) and launch Kerbal Space Program.
        """
        return controller.run_kerbal_mode()

    def deactivate_kerbal_mode() -> str:
        """Deactivate Kerbal Mode: close the running Kerbal Space Program game
        if it is on the allowed processes list.
        """
        return controller.deactivate_kerbal_mode()

    return [close_application, activate_kerbal_mode, deactivate_kerbal_mode]