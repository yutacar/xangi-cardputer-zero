"""CardputerZero 実機向け Linux evdev キーボード入力モジュール。"""

from __future__ import annotations

import json
import os
import queue
import threading
from pathlib import Path

from .display import KeyEvent

# 通常時のキーコード -> 文字マップ（US 配列ベース）
NORMAL_CHAR_MAP: dict[str, str] = {
    "KEY_1": "1",
    "KEY_2": "2",
    "KEY_3": "3",
    "KEY_4": "4",
    "KEY_5": "5",
    "KEY_6": "6",
    "KEY_7": "7",
    "KEY_8": "8",
    "KEY_9": "9",
    "KEY_0": "0",
    "KEY_MINUS": "-",
    "KEY_EQUAL": "=",
    "KEY_Q": "q",
    "KEY_W": "w",
    "KEY_E": "e",
    "KEY_R": "r",
    "KEY_T": "t",
    "KEY_Y": "y",
    "KEY_U": "u",
    "KEY_I": "i",
    "KEY_O": "o",
    "KEY_P": "p",
    "KEY_LEFTBRACE": "[",
    "KEY_RIGHTBRACE": "]",
    "KEY_A": "a",
    "KEY_S": "s",
    "KEY_D": "d",
    "KEY_F": "f",
    "KEY_G": "g",
    "KEY_H": "h",
    "KEY_J": "j",
    "KEY_K": "k",
    "KEY_L": "l",
    "KEY_SEMICOLON": ";",
    "KEY_APOSTROPHE": "'",
    "KEY_GRAVE": "`",
    "KEY_BACKSLASH": "\\",
    "KEY_Z": "z",
    "KEY_X": "x",
    "KEY_C": "c",
    "KEY_V": "v",
    "KEY_B": "b",
    "KEY_N": "n",
    "KEY_M": "m",
    "KEY_COMMA": ",",
    "KEY_DOT": ".",
    "KEY_SLASH": "/",
    "KEY_SPACE": " ",
    # テンキー / CardputerZero (tca8418c) 固有の記号キーコード
    "KEY_KPDOT": ".",
    "KEY_KPCOMMA": ",",
    "KEY_KPMINUS": "-",
    "KEY_KPPLUS": "+",
    "KEY_KPASTERISK": "*",
    "KEY_KPSLASH": "/",
    "KEY_ZENKAKUHANKAKU": "~",
    "KEY_102ND": "<",
    "KEY_RO": "_",
    "KEY_KATAKANAHIRAGANA": "?",
}

# CardputerZero 青色記号修飾キー (KEY_CD) 押下時のマップ（実機 tca8418c 計測済み）
SYM_CHAR_MAP: dict[str, str] = {
    "KEY_LEFTBRACE": "!",
    "KEY_RIGHTBRACE": "@",
    "KEY_SEMICOLON": "#",
    "KEY_APOSTROPHE": "$",
    "KEY_GRAVE": "%",
    "KEY_BACKSLASH": "^",
    "KEY_COMMA": "&",
    "KEY_DOT": "*",
    "KEY_SLASH": "(",
    "KEY_MUHENKAN": ")",
    "KEY_KP7": "-",
    "KEY_SCROLLLOCK": "_",
    "KEY_KP9": "=",
    "KEY_KP8": "+",
    "KEY_KPMINUS": "[",
    "KEY_KP4": "]",
    "KEY_KP5": "{",
    "KEY_KP6": "}",
    "KEY_102ND": "\\",
    "KEY_RO": "|",
    "KEY_KP1": ";",
    "KEY_KP2": ":",
    "KEY_KP3": "'",
    "KEY_KP0": '"',
    "KEY_KATAKANA": ",",
    "KEY_HIRAGANA": ".",
    "KEY_HENKAN": "/",
    "KEY_KATAKANAHIRAGANA": "?",
    "KEY_KPASTERISK": "~",
    "KEY_NUMLOCK": "`",
}

# Shift 押下時のキーコード -> 文字マップ
SHIFT_CHAR_MAP: dict[str, str] = {
    "KEY_1": "!",
    "KEY_2": "@",
    "KEY_3": "#",
    "KEY_4": "$",
    "KEY_5": "%",
    "KEY_6": "^",
    "KEY_7": "&",
    "KEY_8": "*",
    "KEY_9": "(",
    "KEY_0": ")",
    "KEY_MINUS": "_",
    "KEY_EQUAL": "+",
    "KEY_LEFTBRACE": "{",
    "KEY_RIGHTBRACE": "}",
    "KEY_SEMICOLON": ":",
    "KEY_APOSTROPHE": '"',
    "KEY_GRAVE": "~",
    "KEY_BACKSLASH": "|",
    "KEY_COMMA": "<",
    "KEY_DOT": ">",
    "KEY_SLASH": "?",
    "KEY_SPACE": " ",
}


def load_custom_symbol_map() -> dict[str, str]:
    """calibrate_symbols.py で学習したカスタム記号キーマップを読み込む。"""
    base = os.environ.get("XDG_CONFIG_HOME", "").strip()
    root = Path(base) if base else (Path.home() / ".config")
    path = root / "xangi-cardputer-zero" / "sym_keymap.json"
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()}
    except (OSError, ValueError):
        pass
    return {}


class EvdevKeyboardReader:
    """Linux evdev デバイスを監視し、KeyEvent をキューへ送出するリーダー。"""

    ESC_LONG_PRESS_SEC = 0.7

    def __init__(
        self,
        event_queue: "queue.Queue[KeyEvent]",
        device_path: str = "",
        grab: bool = False,
        debug: bool = False,
    ) -> None:
        self.event_queue = event_queue
        self.device_path = device_path
        self.grab = grab
        self.debug = debug
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._devices: list[object] = []
        self._shift_down = False
        self._ctrl_down = False
        self._sym_down = False
        self._esc_timer: threading.Timer | None = None
        self._esc_long_fired = False
        self._mod_lock = threading.Lock()
        self._custom_symbol_map = load_custom_symbol_map()

    def start(self) -> list[str]:
        """キーボードデバイスを自動検出し、バックグラウンド読み取りを開始する。"""
        import evdev  # type: ignore[import-not-found]
        from evdev import ecodes  # type: ignore[import-not-found]

        paths = [self.device_path] if self.device_path else list(evdev.list_devices())
        opened: list[str] = []

        for path in paths:
            try:
                dev = evdev.InputDevice(path)
                caps = dev.capabilities()
                key_codes = caps.get(ecodes.EV_KEY, [])
                name_lower = (dev.name or "").lower()
                # CardputerZero 内蔵キーボード (tca8418c) または一般的なキーボードを採用する
                is_keyboard = "tca8418" in name_lower or (
                    ecodes.KEY_ENTER in key_codes and ecodes.KEY_A in key_codes
                )
                if is_keyboard:
                    if self.grab:
                        try:
                            dev.grab()
                        except OSError:
                            pass
                    self._devices.append(dev)
                    opened.append(f"{path} ({dev.name})")
                    thread = threading.Thread(
                        target=self._read_loop,
                        args=(dev,),
                        daemon=True,
                    )
                    thread.start()
                    self._threads.append(thread)
                else:
                    dev.close()
            except OSError:
                continue

        return opened

    def _read_loop(self, dev: object) -> None:
        """evdev イベントを継続的に読み取って KeyEvent へ変換する。"""
        from evdev import ecodes  # type: ignore[import-not-found]

        try:
            for event in dev.read_loop():  # type: ignore[attr-defined]
                if self._stop_event.is_set():
                    break
                if event.type != ecodes.EV_KEY:
                    continue

                raw_name = ecodes.KEY.get(event.code, "")
                key_name = raw_name[0] if isinstance(raw_name, list) else str(raw_name)
                if self.debug:
                    import sys

                    print(f"[key] code={event.code} name={key_name} val={event.value}", file=sys.stderr, flush=True)
                # value: 0=解放, 1=押下, 2=リピート
                is_pressed = event.value in (1, 2)

                if key_name in ("KEY_LEFTSHIFT", "KEY_RIGHTSHIFT"):
                    with self._mod_lock:
                        self._shift_down = event.value != 0
                    if event.value == 1:
                        self.event_queue.put(KeyEvent("wake"))
                    continue
                if key_name in ("KEY_LEFTCTRL", "KEY_RIGHTCTRL"):
                    with self._mod_lock:
                        self._ctrl_down = event.value != 0
                    if event.value == 1:
                        self.event_queue.put(KeyEvent("wake"))
                    continue
                # CardputerZero の青い記号修飾キー (KEY_CD)
                if key_name == "KEY_CD":
                    with self._mod_lock:
                        self._sym_down = event.value != 0
                    if event.value == 1:
                        self.event_queue.put(KeyEvent("wake"))
                    continue

                # ESC キーは短押しで "esc"、0.7秒以上の長押しで即座に "quit" を発行する
                if key_name == "KEY_ESC":
                    if event.value == 1:
                        self._start_esc_long_press_timer()
                        self.event_queue.put(KeyEvent("wake"))
                    elif event.value == 0:
                        fired = self._cancel_esc_long_press_timer()
                        if not fired:
                            self.event_queue.put(KeyEvent("esc"))
                    continue

                # F1 キーは押している間だけ録音する Push-to-Talk (val=1 開始 / val=0 停止)
                if key_name == "KEY_F1":
                    if event.value == 1:
                        self.event_queue.put(KeyEvent("rec_start"))
                    elif event.value == 0:
                        self.event_queue.put(KeyEvent("rec_stop"))
                    continue

                if not is_pressed:
                    continue

                with self._mod_lock:
                    shift = self._shift_down
                    ctrl = self._ctrl_down
                    sym = self._sym_down

                if ctrl and key_name == "KEY_Q":
                    self.event_queue.put(KeyEvent("ctrl_q"))
                    continue
                if ctrl and key_name == "KEY_R":
                    self.event_queue.put(KeyEvent("ctrl_r"))
                    continue
                if ctrl and key_name == "KEY_P":
                    if event.value == 1:
                        self.event_queue.put(KeyEvent("take_photo"))
                    continue
                if (ctrl and key_name in ("KEY_J", "KEY_SPACE")) or key_name in (
                    "KEY_LEFTALT",
                    "KEY_RIGHTALT",
                    "KEY_CAPSLOCK",
                ):
                    if event.value == 1:  # リピート時はトグルしない
                        self.event_queue.put(KeyEvent("toggle_ime"))
                    continue
                if (ctrl and key_name == "KEY_M") or key_name in (
                    "KEY_MICMUTE",
                    "KEY_RECORD",
                ):
                    if event.value == 1:
                        self.event_queue.put(KeyEvent("toggle_rec"))
                    continue

                special_map = {
                    "KEY_ENTER": "enter",
                    "KEY_KPENTER": "enter",
                    "KEY_BACKSPACE": "backspace",
                    "KEY_UP": "up",
                    "KEY_DOWN": "down",
                    "KEY_LEFT": "left",
                    "KEY_RIGHT": "right",
                    "KEY_TAB": "tab",
                    "KEY_ESC": "esc",
                }
                if key_name in special_map:
                    self.event_queue.put(KeyEvent(special_map[key_name]))
                    continue

                combo_key = f"{'SYM+' if sym else ''}{'SHIFT+' if shift else ''}{key_name}"
                if combo_key in self._custom_symbol_map:
                    self.event_queue.put(KeyEvent("char", self._custom_symbol_map[combo_key]))
                elif sym and key_name in SYM_CHAR_MAP:
                    self.event_queue.put(KeyEvent("char", SYM_CHAR_MAP[key_name]))
                elif shift:
                    if key_name in SHIFT_CHAR_MAP:
                        self.event_queue.put(KeyEvent("char", SHIFT_CHAR_MAP[key_name]))
                    elif key_name in NORMAL_CHAR_MAP:
                        self.event_queue.put(KeyEvent("char", NORMAL_CHAR_MAP[key_name].upper()))
                elif key_name in NORMAL_CHAR_MAP:
                    self.event_queue.put(KeyEvent("char", NORMAL_CHAR_MAP[key_name]))
                elif event.value == 1:
                    # 未マップの物理キー押下でも省エネ復帰できるよう通知する
                    self.event_queue.put(KeyEvent("wake"))
        except OSError:
            pass
        finally:
            try:
                if self.grab:
                    dev.ungrab()  # type: ignore[attr-defined]
            except OSError:
                pass
            try:
                dev.close()  # type: ignore[attr-defined]
            except OSError:
                pass

    def _start_esc_long_press_timer(self) -> None:
        """ESC 長押し判定タイマーを開始する。"""
        with self._mod_lock:
            if self._esc_timer is not None:
                self._esc_timer.cancel()
            self._esc_long_fired = False
            timer = threading.Timer(self.ESC_LONG_PRESS_SEC, self._on_esc_long_press)
            timer.daemon = True
            self._esc_timer = timer
            timer.start()

    def _on_esc_long_press(self) -> None:
        """ESC が規定時間押し続けられたときに終了イベントを送出する。"""
        with self._mod_lock:
            self._esc_long_fired = True
            self._esc_timer = None
        if not self._stop_event.is_set():
            self.event_queue.put(KeyEvent("quit"))

    def _cancel_esc_long_press_timer(self) -> bool:
        """ESC 解放時にタイマーを止め、すでに長押し発火済みだったかを返す。"""
        with self._mod_lock:
            if self._esc_timer is not None:
                self._esc_timer.cancel()
                self._esc_timer = None
            fired = self._esc_long_fired
            self._esc_long_fired = False
            return fired

    def stop(self) -> None:
        """監視停止フラグを立て、grab 済みデバイスを解放する。"""
        self._stop_event.set()
        self._cancel_esc_long_press_timer()
        for dev in self._devices:
            try:
                if self.grab:
                    dev.ungrab()  # type: ignore[attr-defined]
            except OSError:
                pass
            try:
                dev.close()  # type: ignore[attr-defined]
            except OSError:
                pass
        self._devices.clear()
