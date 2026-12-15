import os
from typing import Any

import spotipy
from spotipy.oauth2 import SpotifyOAuth

SPOTIFY_SCOPES = (
    "user-read-playback-state "
    "user-modify-playback-state "
    "playlist-read-private"
)


class SpotifyController:
    def __init__(self, cache_path: str = ".spotify_cache") -> None:
        client_id = os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
        client_secret = os.environ.get("SPOTIFY_CLIENT_SECRET", "").strip()
        redirect_uri = os.environ.get(
            "SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8888/callback"
        ).strip()

        if not client_id or not client_secret:
            raise ValueError(
                "Missing SPOTIFY_CLIENT_ID or SPOTIFY_CLIENT_SECRET environment variables."
            )

        auth_manager = SpotifyOAuth(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            scope=SPOTIFY_SCOPES,
            cache_path=cache_path,
            open_browser=True,
        )
        self.sp = spotipy.Spotify(auth_manager=auth_manager)

    def _get_active_device_id(self) -> str | None:
        playback = self.sp.current_playback()
        if playback and playback.get("device"):
            return playback["device"].get("id")

        devices_resp = self.sp.devices()
        devices: list[dict[str, Any]] = devices_resp.get("devices", []) if devices_resp else []
        if not devices:
            return None

        # Prefer a browser/web player or first available device
        for dev in devices:
            if dev.get("is_active"):
                return dev.get("id")
        return devices[0].get("id")

    def toggle_or_set_playback(self, action: str = "toggle") -> str:
        mode = action.strip().lower()
        device_id = self._get_active_device_id()
        playback = self.sp.current_playback()
        is_playing = bool(playback and playback.get("is_playing"))

        if mode in ("play", "resume"):
            self.sp.start_playback(device_id=device_id)
            return "Resumed Spotify playback."
        if mode in ("pause", "stop"):
            self.sp.pause_playback(device_id=device_id)
            return "Paused Spotify playback."

        # Toggle
        if is_playing:
            self.sp.pause_playback(device_id=device_id)
            return "Paused Spotify playback."
        self.sp.start_playback(device_id=device_id)
        return "Resumed Spotify playback."

    def change_track(self, direction: str = "next") -> str:
        step = direction.strip().lower()
        device_id = self._get_active_device_id()

        if step in ("prev", "previous", "back"):
            self.sp.previous_track(device_id=device_id)
            return "Skipped to the previous track on Spotify."

        self.sp.next_track(device_id=device_id)
        return "Skipped to the next track on Spotify."

    def set_volume(self, level: int | None = None, delta: int | None = None) -> str:
        device_id = self._get_active_device_id()
        playback = self.sp.current_playback()
        current_vol = 50
        if playback and playback.get("device") and playback["device"].get("volume_percent") is not None:
            current_vol = int(playback["device"]["volume_percent"])

        if level is not None:
            target = max(0, min(100, int(level)))
        elif delta is not None:
            target = max(0, min(100, current_vol + int(delta)))
        else:
            return f"Current Spotify volume is {current_vol}%."

        self.sp.volume(target, device_id=device_id)
        return f"Set Spotify volume to {target}%."

    def _find_playlist_by_name(self, playlist_name: str) -> dict[str, Any] | None:
        q = playlist_name.strip().lower()
        offset = 0
        while True:
            page = self.sp.current_user_playlists(limit=50, offset=offset)
            items = page.get("items", []) if page else []
            if not items:
                break
            for pl in items:
                name = (pl.get("name") or "").strip().lower()
                if name == q:
                    return pl
            for pl in items:
                name = (pl.get("name") or "").strip().lower()
                if q in name:
                    return pl
            if not page.get("next"):
                break
            offset += len(items)
        return None

    def play_track(self, query: str, playlist_name: str = "") -> str:
        q = query.strip()
        if not q:
            return "Please specify a track to search for."

        device_id = self._get_active_device_id()

        # 1. Search inside a specific user playlist if requested
        if playlist_name.strip():
            pl = self._find_playlist_by_name(playlist_name)
            if not pl:
                return f"Could not find a Spotify playlist matching '{playlist_name}'."

            pl_id = pl["id"]
            pl_uri = pl["uri"]
            pl_title = pl.get("name", playlist_name)
            q_lower = q.lower()

            offset = 0
            while True:
                items_page = self.sp.playlist_items(
                    pl_id,
                    fields="items(track(uri,name,artists(name))),next",
                    limit=100,
                    offset=offset,
                )
                entries = items_page.get("items", []) if items_page else []
                if not entries:
                    break

                for entry in entries:
                    track = (entry or {}).get("track") or {}
                    t_name = track.get("name") or ""
                    t_uri = track.get("uri") or ""
                    artists = ", ".join(a.get("name", "") for a in track.get("artists", []))
                    if t_uri and q_lower in t_name.lower():
                        self.sp.start_playback(
                            device_id=device_id,
                            context_uri=pl_uri,
                            offset={"uri": t_uri},
                        )
                        return f"Playing '{t_name}' by {artists} from playlist '{pl_title}'."

                if not items_page.get("next"):
                    break
                offset += len(entries)

            return f"Could not find '{q}' inside playlist '{pl_title}'."

        # 2. Otherwise search across Spotify's catalog
        results = self.sp.search(q=q, type="track", limit=1)
        tracks = ((results or {}).get("tracks") or {}).get("items") or []
        if not tracks:
            return f"No Spotify track found matching '{q}'."

        top = tracks[0]
        track_uri = top["uri"]
        track_name = top.get("name") or q
        artists = ", ".join(a.get("name", "") for a in top.get("artists", []))

        self.sp.start_playback(device_id=device_id, uris=[track_uri])
        return f"Playing '{track_name}' by {artists} on Spotify."


def build_spotify_tools() -> list:
    controller: SpotifyController | None = None

    def _get_ctrl() -> SpotifyController:
        nonlocal controller
        if controller is None:
            controller = SpotifyController()
        return controller

    def spotify_playback(action: str = "toggle") -> str:
        """Play, pause, or toggle Spotify playback. Pass action='play', 'pause', or 'toggle'."""
        try:
            return _get_ctrl().toggle_or_set_playback(action=action)
        except Exception as exc:
            return f"Spotify playback error: {exc}"

    def spotify_skip_track(direction: str = "next") -> str:
        """Skip to the 'next' or 'previous' track on Spotify."""
        try:
            return _get_ctrl().change_track(direction=direction)
        except Exception as exc:
            return f"Spotify track change error: {exc}"

    def spotify_volume(level: int | None = None, delta: int | None = None) -> str:
        """Set Spotify volume to an exact percentage (0-100 via `level`) or adjust
        it relatively (via `delta`, e.g., +15 or -15).
        """
        try:
            return _get_ctrl().set_volume(level=level, delta=delta)
        except Exception as exc:
            return f"Spotify volume error: {exc}"

    def spotify_play_track(query: str, playlist_name: str = "") -> str:
        """Search for a song/track on Spotify and play it, optionally filtering
        within a specific user playlist (`playlist_name`).
        """
        try:
            return _get_ctrl().play_track(query=query, playlist_name=playlist_name)
        except Exception as exc:
            return f"Spotify search/play error: {exc}"

    return [spotify_playback, spotify_skip_track, spotify_volume, spotify_play_track]