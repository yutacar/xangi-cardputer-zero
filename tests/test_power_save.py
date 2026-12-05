"""省エネモード（無操作タイムアウト・画面消灯・キー復帰）の単体テスト。"""

from __future__ import annotations

import queue
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.config import AppConfig
from src.display import FramebufferDisplay, KeyEvent


def _import_app_class():
    """Pillow が無い環境でも CardputerXangiApp をインポートしてロジック検証できるようにする。"""
    try:
        from src.main import CardputerXangiApp

        return CardputerXangiApp
    except ModuleNotFoundError:
        pil_mod = types.ModuleType("PIL")
        pil_mod.Image = MagicMock()  # type: ignore[attr-defined]
        pil_mod.ImageDraw = MagicMock()  # type: ignore[attr-defined]
        pil_mod.ImageFont = MagicMock()  # type: ignore[attr-defined]
        with patch.dict(sys.modules, {"PIL": pil_mod}):
            from src.main import CardputerXangiApp

            return CardputerXangiApp


class DummyDisplay:
    """テスト用のダミーディスプレイ。"""

    def __init__(self) -> None:
        self.sleep_calls = 0
        self.wake_calls = 0
        self.rendered = 0

    def sleep_display(self) -> None:
        self.sleep_calls += 1

    def wake_display(self, force: bool = False) -> None:
        self.wake_calls += 1

    def render(self, image) -> None:
        self.rendered += 1

    def close(self) -> None:
        pass


class DummyClient:
    """テスト用のダミー xangi クライアント。"""


def _make_config(timeout_sec: float = 60.0) -> AppConfig:
    return AppConfig(
        env_path=Path("/tmp/.env.test"),
        xangi_base_url="http://127.0.0.1:18888",
        xangi_token="",
        xangi_inbox_path="/api/cardputer/inbox",
        ui_language="ja",
        stt_url="",
        stt_provider="auto",
        stt_language="ja",
        stt_timeout_sec=10.0,
        stt_auto_send=True,
        groq_api_key="",
        groq_model="whisper-large-v3-turbo",
        gemini_api_key="",
        gemini_model="gemini-2.5-flash",
        openai_api_key="",
        openai_model="gpt-4o-mini-transcribe",
        audio_device="default",
        audio_rate=16000,
        fb_device="/dev/fb0",
        input_device="",
        font_path="",
        font_size=12,
        screen_width=320,
        screen_height=170,
        poll_interval_sec=3.0,
        source_name="cardputer-zero",
        default_session_title="CardputerZero",
        power_save_timeout_sec=timeout_sec,
    )


class TestPowerSaveMode(unittest.TestCase):
    """省エネ移行・処理中ガード・復帰時の誤入力防止・輝度復元を検証する。"""

    def test_enters_power_save_after_timeout_and_wakes_on_first_key(self) -> None:
        app_cls = _import_app_class()
        disp = DummyDisplay()
        app = app_cls(
            config=_make_config(timeout_sec=30.0),
            client=DummyClient(),  # type: ignore[arg-type]
            display=disp,  # type: ignore[arg-type]
            event_queue=queue.Queue(),
        )
        base = app._last_activity_at
        self.assertFalse(app._can_enter_power_save(now=base + 29.0))
        self.assertTrue(app._can_enter_power_save(now=base + 30.1))

        app._enter_power_save()
        self.assertTrue(app._is_power_saving)
        self.assertEqual(disp.sleep_calls, 1)

        # 省エネ中の最初のキー入力は復帰のみに消費され、入力欄へ文字が入らないこと
        app._handle_key_event(KeyEvent(kind="char", text="a"))
        self.assertFalse(app._is_power_saving)
        self.assertEqual(disp.wake_calls, 1)
        self.assertEqual(app.state.input_text, "")

        # 復帰後の次のキー入力は通常通り入力されること
        app._handle_key_event(KeyEvent(kind="char", text="b"))
        self.assertEqual(app.state.input_text, "b")

    def test_does_not_sleep_while_busy_or_disabled(self) -> None:
        app_cls = _import_app_class()
        disp = DummyDisplay()
        app = app_cls(
            config=_make_config(timeout_sec=10.0),
            client=DummyClient(),  # type: ignore[arg-type]
            display=disp,  # type: ignore[arg-type]
            event_queue=queue.Queue(),
        )
        future = app._last_activity_at + 100.0
        app._sending = True
        self.assertFalse(app._can_enter_power_save(now=future))
        app._sending = False
        app._streaming_sse = True
        self.assertFalse(app._can_enter_power_save(now=future))
        app._streaming_sse = False
        self.assertTrue(app._can_enter_power_save(now=future))

        # タイムアウト 0 以下は無効化
        app_disabled = app_cls(
            config=_make_config(timeout_sec=0.0),
            client=DummyClient(),  # type: ignore[arg-type]
            display=disp,  # type: ignore[arg-type]
            event_queue=queue.Queue(),
        )
        self.assertFalse(app_disabled._can_enter_power_save(now=future))

    def test_framebuffer_backlight_save_and_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bl_dir = Path(tmp) / "backlight"
            bl_dir.mkdir()
            (bl_dir / "max_brightness").write_text("100", encoding="utf-8")
            (bl_dir / "brightness").write_text("65", encoding="utf-8")

            fb = object.__new__(FramebufferDisplay)
            fb._fd = -1
            fb._mm = None
            fb._last_wake_at = 0.0
            fb._sleeping = False
            fb._saved_brightness = {}

            fb.sleep_display(backlight_root=Path(tmp))
            self.assertTrue(fb.is_sleeping)
            self.assertEqual((bl_dir / "brightness").read_text(encoding="utf-8"), "0")

            fb.wake_display(force=True, backlight_root=Path(tmp))
            self.assertFalse(fb.is_sleeping)
            self.assertEqual((bl_dir / "brightness").read_text(encoding="utf-8"), "65")

    def test_wake_key_event_recovers_from_sleep_without_side_effects(self) -> None:
        app_cls = _import_app_class()
        disp = DummyDisplay()
        app = app_cls(
            config=_make_config(timeout_sec=10.0),
            client=DummyClient(),  # type: ignore[arg-type]
            display=disp,  # type: ignore[arg-type]
            event_queue=queue.Queue(),
        )
        app._enter_power_save()
        app._handle_key_event(KeyEvent(kind="wake"))
        self.assertFalse(app._is_power_saving)
        self.assertEqual(disp.wake_calls, 1)
        self.assertEqual(app.state.input_text, "")

        # 通常時の wake イベントは入力欄に一切影響しないこと
        app._handle_key_event(KeyEvent(kind="wake"))
        self.assertEqual(app.state.input_text, "")

    def test_silent_refresh_skips_redraw_when_unchanged(self) -> None:
        from src.xangi_client import ChatMessage, SessionDetail

        class FixedClient:
            def get_session_detail(self, session_id: str, limit: int = 30) -> SessionDetail:
                return SessionDetail(
                    session_id=session_id,
                    title="CardputerZero",
                    platform="web",
                    messages=[ChatMessage(message_id="m1", role="assistant", content="hello")],
                )

        app_cls = _import_app_class()
        disp = DummyDisplay()
        app = app_cls(
            config=_make_config(timeout_sec=60.0),
            client=FixedClient(),  # type: ignore[arg-type]
            display=disp,  # type: ignore[arg-type]
            event_queue=queue.Queue(),
        )
        app.state.current_session_id = "s1"
        app.state.current_session_title = "CardputerZero"
        app.state.current_platform = "web"
        app.state.connection_status = "online"
        app.state.messages = [ChatMessage(message_id="m1", role="assistant", content="hello")]
        app._dirty.clear()

        app._refresh_current_session(silent=True)
        self.assertFalse(app._dirty.is_set())

    def test_pcm16_level_calculation(self) -> None:
        import struct
        from src.audio import compute_pcm16_levels

        pcm = struct.pack("<4h", 1000, -1000, 1000, -1000)
        rms, peak = compute_pcm16_levels(pcm)
        self.assertEqual(rms, 1000.0)
        self.assertEqual(peak, 1000)

    def test_device_id_and_client_headers(self) -> None:
        from src.config import resolve_device_id
        from src.xangi_client import XangiClient

        with tempfile.TemporaryDirectory() as tmp:
            mid = Path(tmp) / "machine-id"
            mid.write_text("0123456789abcdef0123456789abcdef\n", encoding="utf-8")
            auto_id = resolve_device_id("", machine_id_path=mid)
            self.assertTrue(auto_id.startswith("cpz-"))
            self.assertEqual(auto_id, resolve_device_id("", machine_id_path=mid))

        self.assertEqual(resolve_device_id("cpz-living!@#"), "cpz-living")

        client = XangiClient(
            base_url="http://127.0.0.1:8795",
            token="tok",
            device_id="cpz-desk",
            ssh_user="pi",
        )
        headers = client._build_headers({"Accept": "application/json"})
        self.assertEqual(headers["X-CPZ-Device-Id"], "cpz-desk")
        self.assertEqual(headers["X-CPZ-Device-User"], "pi")
        self.assertEqual(headers["Authorization"], "Bearer tok")


if __name__ == "__main__":
    unittest.main()
