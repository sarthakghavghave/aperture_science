import ctypes
import time

# Windows Virtual-Key Codes for media & volume keys
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002


def _press_key(vk_code: int, times: int = 1, delay: float = 0.03) -> None:
    user32 = ctypes.windll.user32
    count = max(1, int(times))
    for i in range(count):
        user32.keybd_event(vk_code, 0, KEYEVENTF_EXTENDEDKEY, 0)
        user32.keybd_event(vk_code, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)
        if i < count - 1 and delay > 0:
            time.sleep(delay)


class WindowsMediaController:
    def play_pause(self) -> str:
        _press_key(VK_MEDIA_PLAY_PAUSE)
        return "Toggled play/pause via Windows media key."

    def next_track(self) -> str:
        _press_key(VK_MEDIA_NEXT_TRACK)
        return "Skipped to next track via Windows media key."

    def previous_track(self) -> str:
        _press_key(VK_MEDIA_PREV_TRACK)
        return "Went to previous track via Windows media key."

    def volume_up(self, steps: int = 5) -> str:
        # Each Windows volume key press typically changes volume by ~2%
        _press_key(VK_VOLUME_UP, times=steps)
        return f"Increased volume by {max(1, int(steps))} steps."

    def volume_down(self, steps: int = 5) -> str:
        _press_key(VK_VOLUME_DOWN, times=steps)
        return f"Decreased volume by {max(1, int(steps))} steps."

    def mute(self) -> str:
        _press_key(VK_VOLUME_MUTE)
        return "Toggled system mute."


def build_media_tools() -> list:
    ctrl = WindowsMediaController()

    def media_play_pause() -> str:
        """Play or pause currently active media (such as Spotify Web Player in Brave)."""
        return ctrl.play_pause()

    def media_next_track() -> str:
        """Skip to the next media track."""
        return ctrl.next_track()

    def media_previous_track() -> str:
        """Go back to the previous media track."""
        return ctrl.previous_track()

    def media_volume(action: str = "up", steps: int = 5) -> str:
        """Control system media volume. Set action to 'up', 'down', or 'mute',
        with optional `steps` (each step is roughly 2% volume).
        """
        mode = action.strip().lower()
        if mode in ("down", "lower", "decrease"):
            return ctrl.volume_down(steps=steps)
        if mode in ("mute", "unmute", "toggle_mute"):
            return ctrl.mute()
        return ctrl.volume_up(steps=steps)

    return [media_play_pause, media_next_track, media_previous_track, media_volume]