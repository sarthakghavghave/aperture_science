import ctypes
import time
import uuid

# Windows Virtual-Key Codes for media & volume keys
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

_CLSID_MMDEVICE_ENUMERATOR = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_IID_IMMDEVICE_ENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"
_IID_IAUDIO_ENDPOINT_VOLUME = "5CDF2C82-841E-4546-9722-0CF74078229A"


class _GUID(ctypes.Structure):
    _fields_ = [
        ("data1", ctypes.c_ulong),
        ("data2", ctypes.c_ushort),
        ("data3", ctypes.c_ushort),
        ("data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_string(cls, value: str) -> "_GUID":
        parsed = uuid.UUID(value)
        return cls(
            parsed.time_low,
            parsed.time_mid,
            parsed.time_hi_version,
            (ctypes.c_ubyte * 8).from_buffer_copy(parsed.bytes[8:]),
        )


def _check_hresult(result: int, operation: str) -> None:
    if result < 0:
        raise OSError(
            f"{operation} failed with HRESULT 0x{result & 0xFFFFFFFF:08X}"
        )


def _com_method(interface, index: int, result_type, *argument_types):
    vtable = ctypes.cast(
        interface,
        ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)),
    ).contents
    prototype = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
    method_type = prototype(
        result_type,
        ctypes.c_void_p,
        *argument_types,
    )
    return method_type(vtable[index])


def _with_endpoint_volume(callback):
    if not hasattr(ctypes, "windll"):
        raise RuntimeError("Windows system volume control is only available on Windows.")

    hresult = ctypes.c_long
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    ole32.CoInitializeEx.restype = hresult
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = hresult

    initialized = ole32.CoInitializeEx(None, 0)
    changed_mode = initialized == -2147417850  # RPC_E_CHANGED_MODE
    if initialized < 0 and not changed_mode:
        _check_hresult(initialized, "COM initialization")
    should_uninitialize = initialized >= 0
    enumerator = ctypes.c_void_p()
    device = ctypes.c_void_p()
    endpoint = ctypes.c_void_p()
    try:
        clsid = _GUID.from_string(_CLSID_MMDEVICE_ENUMERATOR)
        enumerator_iid = _GUID.from_string(_IID_IMMDEVICE_ENUMERATOR)
        result = ole32.CoCreateInstance(
            ctypes.byref(clsid),
            None,
            23,
            ctypes.byref(enumerator_iid),
            ctypes.byref(enumerator),
        )
        _check_hresult(result, "Creating the audio device enumerator")

        get_default_endpoint = _com_method(
            enumerator,
            4,
            hresult,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
        )
        result = get_default_endpoint(enumerator, 0, 1, ctypes.byref(device))
        _check_hresult(result, "Getting the default audio endpoint")

        activate = _com_method(
            device,
            3,
            hresult,
            ctypes.POINTER(_GUID),
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        endpoint_iid = _GUID.from_string(_IID_IAUDIO_ENDPOINT_VOLUME)
        result = activate(
            device,
            ctypes.byref(endpoint_iid),
            23,
            None,
            ctypes.byref(endpoint),
        )
        _check_hresult(result, "Activating system volume control")
        return callback(endpoint, hresult)
    finally:
        for interface in (endpoint, device, enumerator):
            if interface:
                release = _com_method(interface, 2, ctypes.c_ulong)
                release(interface)
        if should_uninitialize:
            ole32.CoUninitialize()


def _get_system_volume() -> int:
    def read(endpoint, hresult) -> int:
        volume = ctypes.c_float()
        get_volume = _com_method(
            endpoint,
            9,
            hresult,
            ctypes.POINTER(ctypes.c_float),
        )
        _check_hresult(
            get_volume(endpoint, ctypes.byref(volume)),
            "Reading system volume",
        )
        return round(volume.value * 100)

    return _with_endpoint_volume(read)


def _set_system_volume(level: int) -> int:
    target = max(0, min(100, int(level)))

    def write(endpoint, hresult) -> int:
        set_volume = _com_method(
            endpoint,
            7,
            hresult,
            ctypes.c_float,
            ctypes.c_void_p,
        )
        _check_hresult(
            set_volume(endpoint, target / 100, None),
            "Setting system volume",
        )
        return target

    return _with_endpoint_volume(write)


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

    def set_volume(self, level: int) -> str:
        target = _set_system_volume(level)
        return f"Set Windows system volume to {target}%."

    def volume_up(self, steps: int = 5) -> str:
        change = max(0, int(steps))
        target = _set_system_volume(_get_system_volume() + change)
        return f"Increased Windows system volume to {target}%."

    def volume_down(self, steps: int = 5) -> str:
        change = max(0, int(steps))
        target = _set_system_volume(_get_system_volume() - change)
        return f"Decreased Windows system volume to {target}%."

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

    def media_volume(
        action: str = "up",
        steps: int | None = None,
        level: int | None = None,
    ) -> str:
        """Control Windows system volume by percentage.

        Set `level` (0-100) for an exact volume, or use action 'up'/'down'
        with `steps` as the percentage-point change (5 by default). Use
        action 'mute' to toggle system mute.
        """
        mode = action.strip().lower()
        if level is not None:
            return ctrl.set_volume(level)
        if mode in ("set", "get", "current", "status"):
            if mode == "set" and steps is not None:
                return ctrl.set_volume(steps)
            return f"Current Windows system volume is {_get_system_volume()}%."
        if mode in ("down", "lower", "decrease"):
            return ctrl.volume_down(steps=5 if steps is None else steps)
        if mode in ("mute", "unmute", "toggle_mute"):
            return ctrl.mute()
        return ctrl.volume_up(steps=5 if steps is None else steps)

    return [media_play_pause, media_next_track, media_previous_track, media_volume]