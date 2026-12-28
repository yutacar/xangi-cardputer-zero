#!/usr/bin/env python3
"""cardputer.cc ストア提出用の 320x170 公式スクリーンショット（chat.png / settings.png）を生成する。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.ui import CardputerUiRenderer, UiState
from src.xangi_client import ChatMessage


def main() -> int:
    out_dir = ROOT / "store" / "screenshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    renderer = CardputerUiRenderer(width=320, height=170, font_size=12)

    # 1. チャット画面スクリーンショット（320x170）
    chat_state = UiState(
        view_mode="chat",
        connection_status="online",
        current_session_id="demo",
        current_session_title="CardputerZero",
        current_platform="web",
        ui_language="en",
        ime_mode="en",
        camera_available=True,
        messages=[
            ChatMessage("1", "user", "What is the room temperature and humidity?"),
            ChatMessage(
                "2",
                "assistant",
                "Unit ENV reading: 24.8 C, 46.2% RH, 1014.2 hPa. Comfortable indoor conditions.",
            ),
            ChatMessage("3", "user", "[Photo] What module is this?"),
            ChatMessage(
                "4",
                "assistant",
                "That is an M5Stack Chain Mono (8x8 monochrome LED matrix, UART).",
            ),
        ],
    )
    chat_img = renderer.render(chat_state)
    chat_img.save(out_dir / "chat.png", format="PNG")

    # 2. 設定画面スクリーンショット（320x170）
    settings_state = UiState(
        view_mode="settings",
        connection_status="online",
        ui_language="en",
        settings_items=[
            ("Language", "en", False),
            ("xangi URL", "http://xangi-host:8795", False),
            ("Bearer Token", "********", True),
            ("STT Provider", "auto", False),
            ("Voice AutoSend", "on", False),
            ("Gemini API Key", "********", True),
        ],
        selected_setting_index=0,
    )
    settings_img = renderer.render(settings_state)
    settings_img.save(out_dir / "settings.png", format="PNG")

    print(f"Generated 320x170 screenshots in {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
