import json
import os
import re
import shutil
import subprocess
import webbrowser
from pathlib import Path
from typing import Any

DEFAULT_SHORTCUTS: dict[str, Any] = {
    "preferred_browser": "brave",
    "apps": {},
    "urls": {
        "gmail": "https://mail.google.com",
        "spotify": "https://open.spotify.com",
        "youtube": "https://www.youtube.com",
        "github": "https://github.com",
    },
    "allowed_processes": {},
    "kerbal_mode_close": [],
}


class SystemLauncher:
    def __init__(self, shortcuts_path: Path) -> None:
        self.shortcuts_path = shortcuts_path
        self.shortcuts_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.shortcuts_path.exists():
            self.shortcuts_path.write_text(
                json.dumps(DEFAULT_SHORTCUTS, indent=2),
                encoding="utf-8",
            )
        self._installed_cache: dict[str, tuple[str, str]] | None = None

    def _load(self) -> dict[str, Any]:
        return json.loads(self.shortcuts_path.read_text(encoding="utf-8"))

    def _scan_start_menu_shortcuts(self, index: dict[str, tuple[str, str]]) -> None:
        roots = [
            Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs",
            Path(os.environ.get("APPDATA", ""))
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs",
        ]
        for root in roots:
            if not root.exists():
                continue
            for lnk in root.rglob("*.lnk"):
                name = lnk.stem.strip().lower()
                if not name:
                    continue
                if any(skip in name for skip in ("uninstall", "readme", "help", "documentation")):
                    continue
                index.setdefault(name, ("lnk", str(lnk)))

    def _scan_start_apps(self, index: dict[str, tuple[str, str]]) -> None:
        cmd = [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-StartApps | ConvertTo-Json -Compress",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
            if proc.returncode != 0 or not proc.stdout.strip():
                return
            raw = json.loads(proc.stdout)
            entries = raw if isinstance(raw, list) else [raw]
            for entry in entries:
                name = str(entry.get("Name", "")).strip().lower()
                app_id = str(entry.get("AppID", "")).strip()
                if name and app_id:
                    index.setdefault(name, ("uwp", app_id))
        except Exception:
            pass

    def _get_installed_apps(self, force_refresh: bool = False) -> dict[str, tuple[str, str]]:
        if self._installed_cache is not None and not force_refresh:
            return self._installed_cache

        index: dict[str, tuple[str, str]] = {}
        self._scan_start_menu_shortcuts(index)
        self._scan_start_apps(index)
        self._installed_cache = index
        return index

    def _match_installed_app(self, query: str) -> tuple[str, tuple[str, str]] | None:
        q = query.lower().strip()
        installed = self._get_installed_apps()

        if q in installed:
            return q, installed[q]

        matches = [
            (name, target)
            for name, target in installed.items()
            if q in name
        ]

        if not matches:
            return None

        matches.sort(key=lambda item: (len(item[0]), item[0]))

        return matches[0]

    def _launch_target(
        self,
        kind: str,
        value: str,
        *,
        cwd: Path | None = None,
    ) -> None:
        if kind == "uwp":
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{value}"])
        elif cwd is not None:
            subprocess.Popen([value], cwd=cwd)
        else:
            os.startfile(value)

    def _status(self, msg: str, val: str = "", final: bool = False):
        print(f"\r[Launcher] {val} {msg:<40}", end="", flush=True)
        if final:
            print()  

    def open_app(
        self,
        app_name: str,
        *,
        use_target_directory: bool = False,
    ) -> str:
        self._status("Searching...")
        data = self._load()
        manual_apps: dict[str, str] = {
            k.lower().strip(): v for k, v in data.get("apps", {}).items()
        }
        key = app_name.lower().strip()

        if key in manual_apps:
            target = manual_apps[key]
            kind = "uwp" if "\\" in target and not target.endswith(".exe") else "path"
            try:
                target_path = Path(target)
                cwd = (
                    target_path.resolve().parent
                    if use_target_directory and target_path.is_absolute()
                    else None
                )
                self._launch_target(kind, target, cwd=cwd)
                self._status("Launched!", val=key, final=True)
                return f"Launched configured app '{key}'."
            except Exception as exc:
                self._status("Launch failed!", val=key, final=True)
                return f"Failed to launch configured app '{key}': {exc}"

        matched = self._match_installed_app(key)
        if matched:
            matched_name, (kind, value) = matched
            try:
                self._launch_target(kind, value)
                self._status("Launched!", val=key, final=True)
                return f"Launched '{matched_name}'."
            except Exception as exc:
                self._status("Found but failed to launch!", val=matched_name ,final=True)
                print(exc)
                return f"Found '{matched_name}' but failed to launch: {exc}"

        if shutil.which(key):
            try:
                subprocess.Popen([key])
                self._status("Launched!", val=key, final=True)
                return f"Launched '{key}' from PATH."
            except Exception as exc:
                self._status("Found but failed to launch!", val=key, final=True)
                print(exc)
                return f"Failed to launch '{key}' from PATH: {exc}"

        self._status("Not Found!", val=key, final=True)
        return f"Could not find any installed application matching '{app_name}'."

    def _open_url_in_browser(self, url: str, browser_pref: str) -> str:
        pref = browser_pref.lower().strip()
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        program_files = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        program_files_x86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")

        browser_bins = {
            "chrome": [
                shutil.which("chrome"),
                shutil.which("google-chrome"),
                str(Path(program_files) / "Google/Chrome/Application/chrome.exe"),
                str(Path(program_files_x86) / "Google/Chrome/Application/chrome.exe"),
                str(Path(local_app_data) / "Google/Chrome/Application/chrome.exe"),
            ],
            "brave": [
                shutil.which("brave"),
                shutil.which("brave-browser"),
                str(Path(program_files) / "BraveSoftware/Brave-Browser/Application/brave.exe"),
                str(Path(program_files_x86) / "BraveSoftware/Brave-Browser/Application/brave.exe"),
                str(Path(local_app_data) / "BraveSoftware/Brave-Browser/Application/brave.exe"),
            ],
        }

        if pref in browser_bins:
            for candidate in browser_bins[pref]:
                if candidate and Path(candidate).exists():
                    subprocess.Popen([candidate, url], close_fds=True)
                    return f"Opened '{url}' using {pref} ({candidate})."
            raise FileNotFoundError(f"Could not find executable for browser '{pref}'.")

        os.startfile(url)
        return f"Opened '{url}' using default browser."

    def open_url(self, site_or_url: str, browser: str = "") -> str:
        self._status("Opening URL...")
        try:
            data = self._load()
            urls: dict[str, str] = {
                k.lower().strip(): v for k, v in data.get("urls", {}).items()
            }
            browser_pref = browser.strip() or data.get("preferred_browser", "default")
            raw_key = site_or_url.lower().strip()
            normalized_key = re.sub(r"[\s\-]+", "_", raw_key)

            target_url: str | None = None

            if raw_key in urls:
                target_url = urls[raw_key]
            elif normalized_key in urls:
                target_url = urls[normalized_key]
            elif raw_key.startswith(("http://", "https://")):
                target_url = site_or_url.strip()
            else:
                filler = {"open", "the", "a", "an", "on", "in", "browser", "repo", "repository", "page", "site"}
                query_tokens = [
                    t for t in re.split(r"[\s_\-]+", raw_key) if t and t not in filler
            	]
                best_score = 0
                best_url: str | None = None

                for key, url in urls.items():
                    key_tokens = set(re.split(r"[\s_\-]+", key))
                    overlap = sum(1 for tok in query_tokens if tok in key_tokens)
                    if overlap > 0:
                    	# Prefer higher token overlap, then more specific (longer) keys
                        score = overlap * 10 + len(key_tokens)
                        if score > best_score:
                            best_score = score
                            best_url = url
                
                target_url = best_url

            if not target_url:
                available = ", ".join(sorted(urls.keys())) or "none"
                msg = f"Unknown site '{site_or_url}'. Available sites: {available}."
                print(f"\r[Launcher] {msg}", end="", flush=True)
                return msg

            result = self._open_url_in_browser(target_url, browser_pref)
            print(f"\r[Launcher] {result}", flush=True)
            return result
        except Exception as exc:
            err_msg = f"Failed to open URL '{site_or_url}': {exc}"
            print(f"[Launcher ERROR] {exc!r}", flush=True)
            return err_msg


def build_launcher_tools(shortcuts_path: Path) -> list:
    launcher = SystemLauncher(shortcuts_path)
    configured_urls = ", ".join(sorted(launcher._load().get("urls", {}).keys()))

    def launch_application(app_name: str) -> str:
        """Launch any installed Windows application by name (manually configured
        aliases in shortcuts.json are checked first, followed by Start Menu,
        Windows Store apps, and PATH).
        """
        return launcher.open_app(app_name)

    def open_website(site_or_url: str, browser: str = "") -> str:
        """Open a configured website shortcut ({configured_urls}) or a full
        https:// URL in the browser. When the user names a specific project or
        repository (such as 'aperture science github' or 'agentops guardian github'),
        pass that specific shortcut key rather than generic 'github'. Optional
        browser can be 'chrome' or 'brave'.
        """
        return launcher.open_url(site_or_url, browser=browser)

    return [launch_application, open_website]