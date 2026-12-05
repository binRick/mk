"""Minimal libretro frontend over ctypes: one core, one game, stepped one frame at a time.

A libretro core keeps global state, so only one Core may exist per process.
"""
import ctypes as C
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from referee.rom import RomImage

# Environment commands we answer; everything else gets False.
ENV_GET_CAN_DUPE = 3
ENV_GET_SYSTEM_DIRECTORY = 9
ENV_SET_PIXEL_FORMAT = 10
ENV_GET_SAVE_DIRECTORY = 31

PIXEL_FORMATS = {0: "0RGB1555", 1: "XRGB8888", 2: "RGB565"}
DEVICE_JOYPAD = 1
MEMORY_SYSTEM_RAM = 2


class LibretroError(Exception):
    pass


_libc = C.CDLL(None)


@contextmanager
def _quiet_stdout():
    """Send the core's printf chatter (e.g. "Map_HiROMMap" on load) to /dev/null."""
    _libc.fflush(None)
    saved = os.dup(1)
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, 1)
        yield
    finally:
        _libc.fflush(None)
        os.dup2(saved, 1)
        os.close(saved)
        os.close(devnull)


@dataclass(frozen=True)
class RawFrame:
    width: int
    height: int
    pitch: int
    pixel_format: str
    data: bytes


@dataclass(frozen=True)
class AVInfo:
    fps: float
    sample_rate: float
    base_width: int
    base_height: int


class _Geometry(C.Structure):
    _fields_ = [("base_width", C.c_uint), ("base_height", C.c_uint), ("max_width", C.c_uint),
                ("max_height", C.c_uint), ("aspect_ratio", C.c_float)]


class _Timing(C.Structure):
    _fields_ = [("fps", C.c_double), ("sample_rate", C.c_double)]


class _AVInfo(C.Structure):
    _fields_ = [("geometry", _Geometry), ("timing", _Timing)]


class _GameInfo(C.Structure):
    _fields_ = [("path", C.c_char_p), ("data", C.c_void_p), ("size", C.c_size_t), ("meta", C.c_char_p)]


_environment_t = C.CFUNCTYPE(C.c_bool, C.c_uint, C.c_void_p)
_video_refresh_t = C.CFUNCTYPE(None, C.c_void_p, C.c_uint, C.c_uint, C.c_size_t)
_audio_sample_t = C.CFUNCTYPE(None, C.c_int16, C.c_int16)
_audio_sample_batch_t = C.CFUNCTYPE(C.c_size_t, C.POINTER(C.c_int16), C.c_size_t)
_input_poll_t = C.CFUNCTYPE(None)
_input_state_t = C.CFUNCTYPE(C.c_int16, C.c_uint, C.c_uint, C.c_uint, C.c_uint)


class Core:
    def __init__(self, dylib: Path, system_dir: Path):
        self._lib = lib = C.CDLL(str(dylib))
        lib.retro_api_version.restype = C.c_uint
        lib.retro_load_game.argtypes = [C.POINTER(_GameInfo)]
        lib.retro_load_game.restype = C.c_bool
        lib.retro_get_system_av_info.argtypes = [C.POINTER(_AVInfo)]
        lib.retro_get_memory_data.argtypes = [C.c_uint]
        lib.retro_get_memory_data.restype = C.c_void_p
        lib.retro_get_memory_size.argtypes = [C.c_uint]
        lib.retro_get_memory_size.restype = C.c_size_t
        lib.retro_serialize_size.restype = C.c_size_t
        lib.retro_serialize.argtypes = [C.c_void_p, C.c_size_t]
        lib.retro_serialize.restype = C.c_bool
        lib.retro_unserialize.argtypes = [C.c_void_p, C.c_size_t]
        lib.retro_unserialize.restype = C.c_bool
        lib.retro_set_controller_port_device.argtypes = [C.c_uint, C.c_uint]
        if lib.retro_api_version() != 1:
            raise LibretroError("core is not libretro API version 1")

        try:  # the core only reads it (it has never written a file there); a read-only core folder is fine
            system_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self._system_dir = C.c_char_p(str(system_dir).encode())  # kept alive: the core holds the pointer
        self._pixel_format = "0RGB1555"
        self._frame: RawFrame | None = None
        self._audio = bytearray()
        self._masks = [0, 0]
        self._game: _GameInfo | None = None
        self._rom_buf = None
        self._loaded = False

        # Every callback object stays referenced on the instance, or ctypes frees it under the core.
        self._cb_environment = _environment_t(self._environment)
        self._cb_video = _video_refresh_t(self._video_refresh)
        self._cb_audio = _audio_sample_t(self._audio_sample)
        self._cb_audio_batch = _audio_sample_batch_t(self._audio_sample_batch)
        self._cb_poll = _input_poll_t(lambda: None)
        self._cb_input = _input_state_t(self._input_state)

        lib.retro_set_environment(self._cb_environment)
        lib.retro_init()
        lib.retro_set_video_refresh(self._cb_video)
        lib.retro_set_audio_sample(self._cb_audio)
        lib.retro_set_audio_sample_batch(self._cb_audio_batch)
        lib.retro_set_input_poll(self._cb_poll)
        lib.retro_set_input_state(self._cb_input)

    # --- callbacks -------------------------------------------------------
    def _environment(self, cmd: int, data: int) -> bool:
        if cmd == ENV_SET_PIXEL_FORMAT:
            fmt = C.cast(data, C.POINTER(C.c_int)).contents.value
            if fmt not in (1, 2):
                return False
            self._pixel_format = PIXEL_FORMATS[fmt]
            return True
        if cmd in (ENV_GET_SYSTEM_DIRECTORY, ENV_GET_SAVE_DIRECTORY):
            C.cast(data, C.POINTER(C.c_char_p))[0] = self._system_dir
            return True
        if cmd == ENV_GET_CAN_DUPE:
            C.cast(data, C.POINTER(C.c_bool))[0] = False
            return True
        return False

    def _video_refresh(self, data: int, width: int, height: int, pitch: int) -> None:
        if data:
            self._frame = RawFrame(width, height, pitch, self._pixel_format, C.string_at(data, pitch * height))

    def _audio_sample(self, left: int, right: int) -> None:
        self._audio += (C.c_int16 * 2)(left, right)

    def _audio_sample_batch(self, data, frames: int) -> int:
        self._audio += C.string_at(data, frames * 4)
        return frames

    def _input_state(self, port: int, device: int, index: int, id: int) -> int:
        if device != DEVICE_JOYPAD or index != 0 or port > 1:
            return 0
        return (self._masks[port] >> id) & 1

    # --- public API ------------------------------------------------------
    def load_game(self, rom: RomImage) -> None:
        self._rom_buf = C.create_string_buffer(rom.data, len(rom.data))  # kept alive while the game runs
        self._game = _GameInfo(rom.name.encode(), C.cast(self._rom_buf, C.c_void_p), len(rom.data), None)
        with _quiet_stdout():
            ok = self._lib.retro_load_game(C.byref(self._game))
        if not ok:
            raise LibretroError(f"core refused to load {rom.name}")
        self._loaded = True
        for port in (0, 1):
            self._lib.retro_set_controller_port_device(port, DEVICE_JOYPAD)

    def run(self) -> None:
        self._lib.retro_run()

    def set_input(self, port: int, mask: int) -> None:
        self._masks[port] = mask

    @property
    def last_frame(self) -> RawFrame | None:
        return self._frame

    def take_audio(self) -> bytes:
        out = bytes(self._audio)
        self._audio.clear()
        return out

    def ram(self) -> bytes:
        ptr = self._lib.retro_get_memory_data(MEMORY_SYSTEM_RAM)
        size = self._lib.retro_get_memory_size(MEMORY_SYSTEM_RAM)
        if not ptr or not size:
            raise LibretroError("core exposes no system RAM")
        return C.string_at(ptr, size)

    def serialize(self) -> bytes:
        size = self._lib.retro_serialize_size()
        buf = C.create_string_buffer(size)
        if not self._lib.retro_serialize(buf, size):
            raise LibretroError("retro_serialize failed")
        return buf.raw

    def unserialize(self, data: bytes) -> None:
        if not self._lib.retro_unserialize(data, len(data)):
            raise LibretroError("retro_unserialize failed")

    @property
    def av_info(self) -> AVInfo:
        info = _AVInfo()
        self._lib.retro_get_system_av_info(C.byref(info))
        g, t = info.geometry, info.timing
        return AVInfo(t.fps, t.sample_rate, g.base_width, g.base_height)

    def close(self) -> None:
        if self._loaded:
            self._lib.retro_unload_game()
            self._loaded = False
            self._lib.retro_deinit()
