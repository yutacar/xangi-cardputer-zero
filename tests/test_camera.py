"""カメラ自動検出・撮影プレビュー・コメント付き送信の単体テスト。"""

from __future__ import annotations

import base64
import queue
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from src.camera import CameraController, MockCameraController
from src.display import KeyEvent
from src.xangi_client import XangiClient
from tests.test_power_save import DummyDisplay, _import_app_class, _make_config


class CaptureClient:
    """送信されたテキストと画像バイト列を記録するテスト用クライアント。"""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str, bytes | None, str]] = []

    def send_message(
        self,
        session_id: str,
        platform: str,
        text: str,
        image_bytes: bytes | None = None,
        image_mime: str = "image/jpeg",
    ) -> dict:
        self.sent.append((session_id, platform, text, image_bytes, image_mime))
        return {"ok": True, "sessionId": session_id}


class TestCameraCaptureFlow(unittest.TestCase):
    """カメラ有無の自動判別・撮影プレビュー・コメント付き送信・キャンセルを検証する。"""

    def test_camera_off_mode_disables_detection(self) -> None:
        cam = CameraController(mode="off")
        self.assertFalse(cam.detect())
        self.assertFalse(cam.is_available)

    def test_xangi_client_encodes_image_payload(self) -> None:
        client = XangiClient(base_url="http://127.0.0.1:8795")
        captured: dict = {}

        def fake_request(method: str, path: str, body: dict | None = None, timeout: float = 10.0) -> dict:
            captured["method"] = method
            captured["path"] = path
            captured["body"] = body
            return {"ok": True}

        jpeg = b"\xff\xd8\xff\xe0dummy\xff\xd9"
        with patch.object(client, "_request_json", side_effect=fake_request):
            client.send_message("s1", "web", "これ何？", image_bytes=jpeg, image_mime="image/jpeg")

        self.assertEqual(captured["body"]["text"], "これ何？")
        self.assertEqual(captured["body"]["image"]["mimeType"], "image/jpeg")
        self.assertEqual(base64.b64decode(captured["body"]["image"]["dataBase64"]), jpeg)

    def test_capture_preview_comment_and_send_flow(self) -> None:
        app_cls = _import_app_class()
        with tempfile.TemporaryDirectory() as tmp:
            photo_path = Path(tmp) / "photo.jpg"
            cam = MockCameraController(available=True, output_path=photo_path)
            client = CaptureClient()
            app = app_cls(
                config=_make_config(timeout_sec=60.0),
                client=client,  # type: ignore[arg-type]
                display=DummyDisplay(),  # type: ignore[arg-type]
                event_queue=queue.Queue(),
                camera=cam,
            )
            self.assertTrue(app.state.camera_available)
            app.state.current_session_id = "s1"

            # Ctrl+P で撮影開始
            app._handle_key_event(KeyEvent(kind="take_photo"))
            for _ in range(50):
                if not app.state.photo_capturing and app.state.photo_path:
                    break
                time.sleep(0.01)

            self.assertEqual(app.state.view_mode, "camera_preview")
            self.assertTrue(photo_path.is_file())
            # プレビュー中は省エネに移行しない
            self.assertFalse(app._can_enter_power_save(now=app._last_activity_at + 999.0))

            # コメントを入力して Enter で送信
            app._handle_key_event(KeyEvent(kind="char", text="o"))
            app._handle_key_event(KeyEvent(kind="char", text="k"))
            app._handle_key_event(KeyEvent(kind="enter"))

            for _ in range(50):
                if client.sent:
                    break
                time.sleep(0.01)

            self.assertEqual(app.state.view_mode, "chat")
            self.assertFalse(photo_path.exists())
            self.assertEqual(len(client.sent), 1)
            self.assertEqual(client.sent[0][2], "ok")
            self.assertTrue(client.sent[0][3] is not None and client.sent[0][3].startswith(b"\xff\xd8\xff"))

    def test_cancel_preview_cleans_up_temp_photo(self) -> None:
        app_cls = _import_app_class()
        with tempfile.TemporaryDirectory() as tmp:
            photo_path = Path(tmp) / "photo.jpg"
            cam = MockCameraController(available=True, output_path=photo_path)
            app = app_cls(
                config=_make_config(timeout_sec=60.0),
                client=CaptureClient(),  # type: ignore[arg-type]
                display=DummyDisplay(),  # type: ignore[arg-type]
                event_queue=queue.Queue(),
                camera=cam,
            )
            app._handle_key_event(KeyEvent(kind="take_photo"))
            for _ in range(50):
                if not app.state.photo_capturing and app.state.photo_path:
                    break
                time.sleep(0.01)

            self.assertTrue(photo_path.is_file())
            app._handle_key_event(KeyEvent(kind="esc"))
            self.assertEqual(app.state.view_mode, "chat")
            self.assertFalse(photo_path.exists())


if __name__ == "__main__":
    unittest.main()
