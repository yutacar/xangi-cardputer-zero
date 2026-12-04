"""320x170 ディスプレイ描画バックエンド（実機 /dev/fb0 および Mac/PC プレビュー）。"""

from __future__ import annotations

import array
import fcntl
import mmap
import os
import queue
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from PIL import Image

try:
    import numpy as np  # type: ignore[import-not-found]
except ImportError:
    np = None


@dataclass(frozen=True)
class KeyEvent:
    """画面操作に使用する統一キーイベント。"""

    kind: str  # "char", "enter", "backspace", "up", "down", "left", "right", "tab", "esc", "ctrl_r", "ctrl_q"
    text: str = ""


def rgb888_to_rgb565_le(rgb_bytes: bytes) -> bytes:
    """RGB888 バイト列を 16bit RGB565 リトルエンディアンへ変換する。"""
    if np is not None:
        arr = np.frombuffer(rgb_bytes, dtype=np.uint8).reshape(-1, 3)
        r = (arr[:, 0].astype(np.uint16) & 0xF8) << 8
        g = (arr[:, 1].astype(np.uint16) & 0xFC) << 3
        b = arr[:, 2].astype(np.uint16) >> 3
        rgb565 = (r | g | b).astype("<u2")
        return rgb565.tobytes()

    # numpy が無い環境向けのフォールバック（320x170 = 54,400px）
    pixel_count = len(rgb_bytes) // 3
    out = array.array("H", [0]) * pixel_count
    mv = memoryview(rgb_bytes)
    for idx in range(pixel_count):
        base = idx * 3
        r = mv[base]
        g = mv[base + 1]
        b = mv[base + 2]
        out[idx] = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
    if array.array("H", [1]).tobytes()[0] != 1:
        out.byteswap()
    return out.tobytes()


class DisplayBackend(Protocol):
    """描画バックエンドの共通インターフェース。"""

    def render(self, image: Image.Image) -> None:
        """320x170 の RGB 画像を表示する。"""

    def close(self) -> None:
        """リソースを解放する。"""


class FramebufferDisplay:
    """CardputerZero 実機の Linux Framebuffer（/dev/fb_lcd / /dev/fb0）へ直接描画するバックエンド。"""

    def __init__(self, device_path: str = "/dev/fb_lcd", width: int = 320, height: int = 170) -> None:
        self.device_path = device_path
        self.width = width
        self.height = height
        self._frame_size = width * height * 2  # 16bpp (RGB565)
        self._fd = os.open(device_path, os.O_RDWR)
        self._mm: mmap.mmap | None = None
        self._last_wake_at: float = 0.0
        self._sleeping: bool = False
        self._saved_brightness: dict[str, int] = {}
        try:
            self._mm = mmap.mmap(
                self._fd,
                self._frame_size,
                mmap.MAP_SHARED,
                mmap.PROT_WRITE | mmap.PROT_READ,
            )
        except OSError:
            # mmap 不可のドライバの場合は pwrite にフォールバックする
            self._mm = None
        self.wake_display(force=True)
        self._set_cursor_blink(False)

    @property
    def is_sleeping(self) -> bool:
        """現在省エネ（画面消灯）中かどうかを返す。"""
        return self._sleeping

    def sleep_display(self, backlight_root: Path | None = None) -> None:
        """バックライト消灯とフレームバッファのブランクを行い省エネ状態へ移行する。"""
        if self._sleeping:
            return
        bl_root = backlight_root or Path("/sys/class/backlight")
        if bl_root.is_dir():
            for bl_dir in bl_root.iterdir():
                brightness = bl_dir / "brightness"
                try:
                    if brightness.is_file():
                        cur = int(brightness.read_text(encoding="utf-8").strip() or "0")
                        if cur > 0:
                            self._saved_brightness[bl_dir.name] = cur
                        brightness.write_text("0", encoding="utf-8")
                except (OSError, ValueError):
                    pass

        # FBIOBLANK (0x4611), FB_BLANK_POWERDOWN (4)
        if self._fd >= 0:
            try:
                fcntl.ioctl(self._fd, 0x4611, 4)
            except OSError:
                pass

        blank_path = Path("/sys/class/graphics/fb0/blank")
        try:
            if blank_path.exists():
                blank_path.write_text("1", encoding="utf-8")
        except OSError:
            pass

        self._sleeping = True

    def wake_display(self, force: bool = False, backlight_root: Path | None = None) -> None:
        """フレームバッファのブランク解除とバックライト点灯を行う。"""
        was_sleeping = self._sleeping
        self._sleeping = False

        # バックライトが消灯 (brightness <= 0) していたら元の輝度（または最大輝度）へ即座に復帰させる
        bl_root = backlight_root or Path("/sys/class/backlight")
        woke_backlight = False
        if bl_root.is_dir():
            for bl_dir in bl_root.iterdir():
                brightness = bl_dir / "brightness"
                max_brightness = bl_dir / "max_brightness"
                try:
                    if brightness.is_file() and max_brightness.is_file():
                        cur = int(brightness.read_text(encoding="utf-8").strip() or "0")
                        if cur <= 0 or was_sleeping:
                            max_val = int(max_brightness.read_text(encoding="utf-8").strip() or "100")
                            restore_val = self._saved_brightness.get(bl_dir.name, max_val)
                            restore_val = max(1, min(restore_val, max(1, max_val)))
                            brightness.write_text(str(restore_val), encoding="utf-8")
                            woke_backlight = True
                except (OSError, ValueError):
                    pass

        now = time.monotonic()
        if not force and not was_sleeping and not woke_backlight and (now - self._last_wake_at) < 10.0:
            return
        self._last_wake_at = now

        # FBIOBLANK (0x4611), FB_BLANK_UNBLANK (0)
        if self._fd >= 0:
            try:
                fcntl.ioctl(self._fd, 0x4611, 0)
            except OSError:
                pass

        blank_path = Path("/sys/class/graphics/fb0/blank")
        try:
            if blank_path.exists():
                blank_path.write_text("0", encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _set_cursor_blink(enabled: bool) -> None:
        """fbcon のカーソル点滅が画面に重ならないよう制御する（権限がある場合のみ）。"""
        blink_path = Path("/sys/class/graphics/fbcon/cursor_blink")
        try:
            if blink_path.exists():
                blink_path.write_text("1" if enabled else "0", encoding="utf-8")
        except OSError:
            pass

    def render(self, image: Image.Image) -> None:
        """画像を RGB565 へ変換しフレームバッファへ書き込む。"""
        rgb_img = image.convert("RGB")
        if rgb_img.size != (self.width, self.height):
            rgb_img = rgb_img.resize((self.width, self.height))
        raw_565 = rgb888_to_rgb565_le(rgb_img.tobytes())
        if self._mm is not None:
            self._mm.seek(0)
            self._mm.write(raw_565)
        else:
            os.pwrite(self._fd, raw_565, 0)

    def close(self) -> None:
        """フレームバッファを閉じ、スリープ中なら復帰させてカーソル点滅設定を戻す。"""
        if self._sleeping:
            self.wake_display(force=True)
        if self._mm is not None:
            self._mm.close()
            self._mm = None
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1
        self._set_cursor_blink(True)


class PreviewDisplay:
    """Mac / PC 上で 320x170 の UI を確認するための Tkinter プレビューウィンドウ。"""

    def __init__(
        self,
        event_queue: "queue.Queue[KeyEvent]",
        width: int = 320,
        height: int = 170,
        scale: int = 2,
    ) -> None:
        import tkinter as tk
        from PIL import Image, ImageTk

        self._tk = tk
        self._image = Image
        self._image_tk = ImageTk
        self.event_queue = event_queue
        self.width = width
        self.height = height
        self.scale = max(1, scale)
        self.closed = False

        self.root = tk.Tk()
        self.root.title("xangi-cardputer-zero (320x170 Preview)")
        self.root.configure(bg="#111318")
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.canvas = tk.Canvas(
            self.root,
            width=self.width * self.scale,
            height=self.height * self.scale,
            bg="#000000",
            highlightthickness=0,
        )
        self.canvas.pack(padx=12, pady=12)
        self._photo = None
        self._image_item = None

        self.root.bind("<KeyPress>", self._on_key_press)

    def _on_close(self) -> None:
        self.closed = True
        self.event_queue.put(KeyEvent("ctrl_q"))

    def _on_key_press(self, event: object) -> None:
        keysym = str(getattr(event, "keysym", ""))
        char = str(getattr(event, "char", ""))
        state = int(getattr(event, "state", 0))
        ctrl_pressed = bool(state & 0x4)

        if ctrl_pressed and keysym.lower() == "q":
            self.event_queue.put(KeyEvent("ctrl_q"))
            return
        if ctrl_pressed and keysym.lower() == "r":
            self.event_queue.put(KeyEvent("ctrl_r"))
            return
        if (ctrl_pressed and keysym.lower() in ("j", "space")) or keysym in ("Alt_L", "Alt_R"):
            self.event_queue.put(KeyEvent("toggle_ime"))
            return
        if (ctrl_pressed and keysym.lower() == "m") or keysym == "F1":
            self.event_queue.put(KeyEvent("toggle_rec"))
            return

        special_map = {
            "Return": "enter",
            "KP_Enter": "enter",
            "BackSpace": "backspace",
            "Up": "up",
            "Down": "down",
            "Left": "left",
            "Right": "right",
            "Tab": "tab",
            "Escape": "esc",
        }
        if keysym in special_map:
            self.event_queue.put(KeyEvent(special_map[keysym]))
            return

        if char and char.isprintable():
            self.event_queue.put(KeyEvent("char", char))

    def pump_events(self) -> None:
        """Tkinter のイベントキューを処理する。"""
        if not self.closed:
            try:
                self.root.update_idletasks()
                self.root.update()
            except Exception:
                self.closed = True

    def render(self, image: Image.Image) -> None:
        """画像を拡大してプレビューウィンドウへ描画する。"""
        if self.closed:
            return
        rgb_img = image.convert("RGB")
        if self.scale > 1:
            rgb_img = rgb_img.resize(
                (self.width * self.scale, self.height * self.scale),
                self._image.Resampling.NEAREST,
            )
        self._photo = self._image_tk.PhotoImage(rgb_img)
        if self._image_item is None:
            self._image_item = self.canvas.create_image(0, 0, anchor="nw", image=self._photo)
        else:
            self.canvas.itemconfig(self._image_item, image=self._photo)
        self.pump_events()

    def close(self) -> None:
        """プレビューウィンドウを閉じる。"""
        if not self.closed:
            self.closed = True
            try:
                self.root.destroy()
            except Exception:
                pass
