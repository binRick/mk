"""The referee's view of the game: verified ROM and core, game buttons, frame hashes, states."""
import hashlib
import io
import struct
from collections.abc import Iterable

import numpy as np
from PIL import Image

from referee.config import Config
from referee.libretro import Core, RawFrame
from referee.rom import RomError, load_rom

# libretro joypad ids. SNES mapping: Y = HP, B = LP, X = HK, A = LK, L = BL.
JOYPAD_B, JOYPAD_Y, JOYPAD_SELECT, JOYPAD_START = 0, 1, 2, 3
JOYPAD_UP, JOYPAD_DOWN, JOYPAD_LEFT, JOYPAD_RIGHT = 4, 5, 6, 7
JOYPAD_A, JOYPAD_X, JOYPAD_L, JOYPAD_R = 8, 9, 10, 11

BUTTON_BITS = {
    "up": 1 << JOYPAD_UP, "down": 1 << JOYPAD_DOWN, "left": 1 << JOYPAD_LEFT, "right": 1 << JOYPAD_RIGHT,
    "HP": 1 << JOYPAD_Y, "LP": 1 << JOYPAD_B, "HK": 1 << JOYPAD_X, "LK": 1 << JOYPAD_A, "BL": 1 << JOYPAD_L,
}


class EmulatorError(Exception):
    pass


# Emulator state blob: header, the rgb24 frame on screen, then the core's own serialized state.
STATE_MAGIC = b"MKS1"
_STATE_HEADER = struct.Struct("<4sQII")  # magic, frame_count, width, height


def buttons_mask(buttons: Iterable[str]) -> int:
    mask = 0
    for b in buttons:
        if b not in BUTTON_BITS:
            raise ValueError(f"unknown button {b!r}")
        mask |= BUTTON_BITS[b]
    return mask


def frame_to_rgb(frame: RawFrame) -> np.ndarray:
    """A (height, width, 3) uint8 array from the core's frame, whatever its pixel format."""
    h, w = frame.height, frame.width
    if frame.pixel_format == "XRGB8888":
        px = np.frombuffer(frame.data, dtype="<u4").reshape(h, frame.pitch // 4)[:, :w]
        r, g, b = (px >> 16) & 0xFF, (px >> 8) & 0xFF, px & 0xFF
    elif frame.pixel_format == "RGB565":
        px = np.frombuffer(frame.data, dtype="<u2").reshape(h, frame.pitch // 2)[:, :w].astype(np.uint32)
        r, g, b = (px >> 11) & 0x1F, (px >> 5) & 0x3F, px & 0x1F
        r, g, b = (r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)
    else:  # 0RGB1555, the libretro default
        px = np.frombuffer(frame.data, dtype="<u2").reshape(h, frame.pitch // 2)[:, :w].astype(np.uint32)
        r, g, b = (px >> 10) & 0x1F, (px >> 5) & 0x1F, px & 0x1F
        r, g, b = (r << 3) | (r >> 2), (g << 3) | (g >> 2), (b << 3) | (b >> 2)
    return np.stack([r, g, b], axis=-1).astype(np.uint8)


class Emulator:
    def __init__(self, cfg: Config):
        if not cfg.core_path.exists():
            raise EmulatorError(f"core missing: {cfg.core_path}")
        got = hashlib.sha1(cfg.core_path.read_bytes()).hexdigest()
        if got != cfg.core_sha1.lower():
            raise EmulatorError(f"core SHA-1 mismatch: expected {cfg.core_sha1 or '(unset)'}, got {got}")
        try:
            rom = load_rom(cfg.rom_path, cfg.rom_sha1)
        except (RomError, OSError) as e:
            raise EmulatorError(f"rom: {e}") from e
        self._core = Core(cfg.core_path, cfg.core_path.parent / "system")
        self._core.load_game(rom)
        av = self._core.av_info
        self.fps = av.fps
        self.sample_rate = av.sample_rate
        self._base_size = (av.base_width, av.base_height)
        self.frame_count = 0
        # After load_state: the saved frame (width, height, rgb24), shown until the next step.
        self._restored: tuple[int, int, bytes] | None = None

    @property
    def width(self) -> int:
        if self._restored:
            return self._restored[0]
        f = self._core.last_frame
        return f.width if f else self._base_size[0]

    @property
    def height(self) -> int:
        if self._restored:
            return self._restored[1]
        f = self._core.last_frame
        return f.height if f else self._base_size[1]

    def step(self, p1: Iterable[str], p2: Iterable[str]) -> str:
        """Run one frame with these game buttons held; returns the frame hash."""
        return self.step_raw(buttons_mask(p1), buttons_mask(p2))

    def step_raw(self, mask_p1: int, mask_p2: int) -> str:
        """Run one frame with raw libretro joypad masks (for menus: START, SELECT)."""
        self._core.set_input(0, mask_p1)
        self._core.set_input(1, mask_p2)
        self._core.run()
        self._restored = None
        self.frame_count += 1
        return hashlib.sha1(self.frame_rgb()).hexdigest()[:16]

    def frame_rgb(self) -> bytes:
        if self._restored:
            return self._restored[2]
        f = self._core.last_frame
        if f is None:
            return bytes(self.width * self.height * 3)
        return frame_to_rgb(f).tobytes()

    def frame_png(self) -> bytes:
        img = Image.frombytes("RGB", (self.width, self.height), self.frame_rgb())
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()

    def ram(self) -> bytes:
        return self._core.ram()

    def save_state(self) -> bytes:
        """A self-contained blob: frame count, the frame on screen and the core state."""
        header = _STATE_HEADER.pack(STATE_MAGIC, self.frame_count, self.width, self.height)
        return header + self.frame_rgb() + self._core.serialize()

    def load_state(self, b: bytes) -> None:
        """Restore a save_state blob: core state, frame on screen, frame_count; buffered audio is dropped."""
        if len(b) < _STATE_HEADER.size or b[:4] != STATE_MAGIC:
            raise EmulatorError(f"not an emulator state: bad magic {b[:4]!r}, expected {STATE_MAGIC!r}")
        _, frame_count, width, height = _STATE_HEADER.unpack_from(b)
        rgb_end = _STATE_HEADER.size + width * height * 3
        if len(b) <= rgb_end:
            raise EmulatorError("emulator state truncated")
        self._core.unserialize(b[rgb_end:])
        self._core.take_audio()
        self._restored = (width, height, bytes(b[_STATE_HEADER.size:rgb_end]))
        self.frame_count = frame_count

    def take_audio(self) -> bytes:
        return self._core.take_audio()

    def close(self) -> None:
        self._core.close()
