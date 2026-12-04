"""CardputerZero の記号キーを実機で押して正確に学習・保存するキャリブレーションツール。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

SYMBOLS_TO_CALIBRATE: list[str] = [
    "!", "@", "#", "$", "%", "^", "&", "*", "(", ")",
    "-", "_", "=", "+", "[", "]", "{", "}", "\\", "|",
    ";", ":", "'", '"', ",", ".", "/", "?", "~", "`",
]


def keymap_file_path() -> Path:
    """学習済み記号キーマップの保存先パスを返す。"""
    base = os.environ.get("XDG_CONFIG_HOME", "").strip()
    root = Path(base) if base else (Path.home() / ".config")
    return root / "xangi-cardputer-zero" / "sym_keymap.json"


def find_keyboard_device() -> object:
    """CardputerZero 内蔵キーボード (tca8418c) を開く。"""
    import evdev  # type: ignore[import-not-found]
    from evdev import ecodes  # type: ignore[import-not-found]

    for path in evdev.list_devices():
        try:
            dev = evdev.InputDevice(path)
            if "tca8418" in (dev.name or "").lower():
                return dev
            caps = dev.capabilities()
            key_codes = caps.get(ecodes.EV_KEY, [])
            if ecodes.KEY_ENTER in key_codes and ecodes.KEY_A in key_codes:
                return dev
            dev.close()
        except OSError:
            continue
    raise RuntimeError("キーボードデバイスが見つかりません")


def main() -> int:
    """対話形式で各記号の evdev キーコードを学習して JSON 保存する。"""
    from evdev import ecodes  # type: ignore[import-not-found]

    dev = find_keyboard_device()
    out_path = keymap_file_path()
    mapping: dict[str, str] = {}
    if out_path.is_file():
        try:
            loaded = json.loads(out_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                mapping = {str(k): str(v) for k, v in loaded.items()}
        except (OSError, ValueError):
            pass

    print(f"検出キーボード: {dev.path} ({dev.name})")  # type: ignore[attr-defined]
    print("画面に表示された記号を CardputerZero で押してください。")
    print("スキップは Enter、途中終了（そこまでの内容を保存）は Esc または Ctrl+C です。\n")

    sym_down = False
    shift_down = False

    def save_now() -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(mapping, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    try:
        for idx, symbol in enumerate(SYMBOLS_TO_CALIBRATE, start=1):
            print(f"[{idx:02d}/{len(SYMBOLS_TO_CALIBRATE)}] 「 {symbol} 」を押してください (Enterでスキップ): ", end="", flush=True)
            for event in dev.read_loop():  # type: ignore[attr-defined]
                if event.type != ecodes.EV_KEY:
                    continue
                raw_name = ecodes.KEY.get(event.code, "")
                key_name = raw_name[0] if isinstance(raw_name, list) else str(raw_name)

                if key_name == "KEY_CD":
                    sym_down = event.value != 0
                    continue
                if key_name in ("KEY_LEFTSHIFT", "KEY_RIGHTSHIFT"):
                    shift_down = event.value != 0
                    continue
                if key_name in ("KEY_LEFTCTRL", "KEY_RIGHTCTRL", "KEY_LEFTALT", "KEY_RIGHTALT", "KEY_DVD"):
                    continue

                if event.value != 1:
                    continue

                if key_name in ("KEY_ENTER", "KEY_KPENTER"):
                    print("スキップ")
                    break
                if key_name == "KEY_ESC":
                    print("終了")
                    save_now()
                    print(f"\n保存しました ({len(mapping)}件): {out_path}")
                    return 0

                combo_key = f"{'SYM+' if sym_down else ''}{'SHIFT+' if shift_down else ''}{key_name}"
                mapping[combo_key] = symbol
                print(f"登録: {combo_key} -> {symbol}")
                break
    except KeyboardInterrupt:
        print("\n中断しました。")
    finally:
        save_now()
        try:
            dev.close()  # type: ignore[attr-defined]
        except OSError:
            pass

    print(f"\nキャリブレーション完了！保存先 ({len(mapping)}件): {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
