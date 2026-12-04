"""xangi_client および RGB565 変換・テキスト整形のユニットテスト。"""

from __future__ import annotations

import struct
import unittest
from unittest import mock

from src.audio import MockAudioRecorder
from src.display import rgb888_to_rgb565_le
from src.romaji import RomajiBuffer, hiragana_to_katakana
from src.xangi_client import (
    MockXangiClient,
    XangiClient,
    clean_markdown_text,
    clean_session_message_content,
)


class TestXangiCardputerZero(unittest.TestCase):
    """主要ロジックの基本動作を検証するテストケース。"""

    def test_clean_markdown_text(self) -> None:
        raw = "## 見出し\n- **太字** と `code`\n[リンク](https://example.com)"
        cleaned = clean_markdown_text(raw, collapse_newlines=False)
        self.assertIn("見出し", cleaned)
        self.assertIn("・太字 と code", cleaned)
        self.assertIn("リンク", cleaned)
        self.assertNotIn("https://example.com", cleaned)

    def test_clean_session_message_content_strips_system_headers(self) -> None:
        raw = (
            "[プラットフォーム: discord]\n"
            "[チャンネル: general]\n"
            "こんにちは！\n"
            "[チャンネルルール]\n"
            "ここ以降は非表示"
        )
        cleaned = clean_session_message_content(raw)
        self.assertEqual(cleaned, "こんにちは！")

    def test_rgb888_to_rgb565_le(self) -> None:
        # 赤 (255,0,0) -> 0xF800, 緑 (0,255,0) -> 0x07E0, 青 (0,0,255) -> 0x001F
        rgb = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255])
        out = rgb888_to_rgb565_le(rgb)
        values = struct.unpack("<3H", out)
        self.assertEqual(values, (0xF800, 0x07E0, 0x001F))

    def test_mock_client_flow(self) -> None:
        client = MockXangiClient()
        sessions = client.list_sessions()
        self.assertGreaterEqual(len(sessions), 1)
        created = client.create_web_session("Test Session")
        client.send_message(created.session_id, "web", "テスト送信")
        detail = client.get_session_detail(created.session_id)
        self.assertEqual(len(detail.messages), 2)
        self.assertEqual(detail.messages[0].role, "user")
        self.assertEqual(detail.messages[1].role, "assistant")

    def test_romaji_buffer(self) -> None:
        buf = RomajiBuffer()
        out = "".join(buf.feed(ch) for ch in "konnnichiha,kyouno-tenki!")
        out += buf.flush()
        self.assertEqual(out, "こんにちは、きょうのーてんき！")

        buf2 = RomajiBuffer()
        out2 = "".join(buf2.feed(ch) for ch in "kitte") + buf2.flush()
        self.assertEqual(out2, "きって")
        self.assertEqual(hiragana_to_katakana("かーどぴゅーたー"), "カードピューター")

    def test_clean_session_message_content_extracts_json_text(self) -> None:
        raw_list = [
            {"type": "tool_use", "name": "bash", "input": {"cmd": "ls"}},
            {"type": "text", "text": "確認できました！"},
        ]
        self.assertEqual(clean_session_message_content(raw_list), "確認できました！")

        raw_json_str = '{"type":"result","result":"テスト応答です"}'
        self.assertEqual(clean_session_message_content(raw_json_str), "テスト応答です")

    def test_clean_session_message_content_strips_hook_context(self) -> None:
        raw = (
            "おはよう\n\n"
            "[USER PROMPT HOOK CONTEXT: xangi-search-preflight]\n"
            "<xangi_search_preflight>\n根拠候補...\n</xangi_search_preflight>\n"
            "[END USER PROMPT HOOK CONTEXT: xangi-search-preflight]"
        )
        self.assertEqual(clean_session_message_content(raw), "おはよう")

    def test_mock_client_filters_cardputer_sessions(self) -> None:
        client = MockXangiClient()
        filtered = client.list_sessions(platforms=("web",), title_prefix="CardputerZero")
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0].title, "CardputerZero Demo")

    def test_mock_audio_and_stt_flow(self) -> None:
        recorder = MockAudioRecorder()
        recorder.start()
        self.assertTrue(recorder.is_recording)
        pcm = recorder.stop()
        self.assertFalse(recorder.is_recording)
        self.assertEqual(len(pcm), 19200)

        client = MockXangiClient()
        text = client.transcribe_audio(pcm)
        self.assertEqual(text, "音声入力のテストです")

    def test_stream_turn_events_stops_on_complete(self) -> None:
        raw_sse = [
            b": keepalive\n",
            b'data: {"type":"turn.started"}\n',
            'data: {"type":"message.delta","full_text":"こん"}\n'.encode("utf-8"),
            'data: {"type":"turn.complete","text":"こんにちは"}\n'.encode("utf-8"),
            b'data: {"type":"ignored.after.complete"}\n',
        ]

        class _FakeSseResp:
            def __iter__(self):
                return iter(raw_sse)

            def __enter__(self):
                return self

            def __exit__(self, *args: object) -> None:
                return None

        received: list[dict] = []
        client = XangiClient(base_url="http://127.0.0.1:18888")
        with mock.patch("urllib.request.urlopen", return_value=_FakeSseResp()):
            client.stream_turn_events("/api/events/stream?thread_id=web%3A1", received.append)

        self.assertEqual([e["type"] for e in received], ["turn.started", "message.delta", "turn.complete"])
        self.assertEqual(received[-1]["text"], "こんにちは")

    def test_send_message_prefers_cardputer_inbox_and_falls_back_on_404(self) -> None:
        client = XangiClient(base_url="http://127.0.0.1:18888")
        called_paths: list[str] = []

        def _fake_request(method: str, path: str, body: dict | None = None, timeout: float = 10.0) -> dict:
            called_paths.append(path)
            if path == "/api/cardputer/inbox":
                raise RuntimeError("HTTP 404: Not Found")
            return {"ok": True, "eventsUrl": "/api/events/stream?thread_id=web%3As1"}

        with mock.patch.object(client, "_request_json", side_effect=_fake_request):
            resp = client.send_message("s1", "web", "テスト")

        self.assertTrue(resp["ok"])
        self.assertEqual(called_paths, ["/api/cardputer/inbox", "/api/terminal/inbox"])

    def test_clean_session_message_strips_short_reply_guide(self) -> None:
        raw = (
            "[プラットフォーム: Web (CardputerZero)]\n"
            "[応答ガイド: 320x170小型液晶向け。簡潔に回答してください。]\n"
            "今日の天気は？"
        )
        self.assertEqual(clean_session_message_content(raw), "今日の天気は？")

    def test_stt_auto_send_default_and_override(self) -> None:
        import os
        import tempfile
        from pathlib import Path
        from src.config import AppConfig

        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = Path(tmpdir) / ".env"
            env_path.write_text("XANGI_BASE_URL=http://127.0.0.1:18888\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CPZ_STT_AUTO_SEND", None)
                cfg_default = AppConfig.from_env(str(env_path))
                self.assertTrue(cfg_default.stt_auto_send)

                os.environ["CPZ_STT_AUTO_SEND"] = "off"
                cfg_off = AppConfig.from_env(str(env_path))
                self.assertFalse(cfg_off.stt_auto_send)

    def test_get_session_detail_requests_compact_query(self) -> None:
        client = XangiClient(base_url="http://127.0.0.1:8795")
        captured: list[str] = []

        def _fake_request(method: str, path: str, body: dict | None = None, timeout: float = 15.0) -> dict:
            captured.append(path)
            return {"id": "s1", "title": "CardputerZero", "platform": "web", "messages": []}

        with mock.patch.object(client, "_request_json", side_effect=_fake_request):
            client.get_session_detail("s1", limit=25)

        self.assertEqual(captured, ["/api/sessions/s1?compact=1&limit=25"])

    def test_list_sessions_excludes_closed_sessions(self) -> None:
        client = XangiClient(base_url="http://127.0.0.1:18888")
        fake_response = {
            "sessions": [
                {"id": "open-1", "title": "CardputerZero 1", "platform": "web", "closed": False},
                {"id": "closed-1", "title": "CardputerZero 2", "platform": "web", "closed": True},
                {"id": "closed-2", "title": "CardputerZero 3", "platform": "web", "isClosed": True},
                {"id": "closed-3", "title": "CardputerZero 4", "platform": "web", "status": "closed"},
                {"id": "closed-4", "title": "CardputerZero 5", "platform": "web", "closedAt": "2026-12-01T00:00:00Z"},
            ]
        }
        with mock.patch.object(client, "_request_json", return_value=fake_response):
            sessions = client.list_sessions(platforms=("web",), title_prefix="CardputerZero")
        self.assertEqual([s.session_id for s in sessions], ["open-1"])

    def test_close_session_calls_close_waiting_api(self) -> None:
        client = XangiClient(base_url="http://127.0.0.1:18888")
        captured: list[tuple[str, str, dict | None]] = []

        def _fake_request(method: str, path: str, body: dict | None = None, timeout: float = 8.0) -> dict:
            captured.append((method, path, body))
            return {"ok": True}

        with mock.patch.object(client, "_request_json", side_effect=_fake_request):
            res = client.close_session("sess-123")

        self.assertTrue(res["ok"])
        self.assertEqual(captured, [("POST", "/api/sessions/close-waiting", {"ids": ["sess-123"]})])

    def test_i18n_defaults_to_english_and_supports_ja_zh(self) -> None:
        from src.i18n import gemini_stt_prompt, tr

        self.assertIn("Connected to xangi", tr("en", "connected_hint"))
        self.assertIn("xangi 接続済み", tr("ja", "connected_hint"))
        self.assertIn("已连接 xangi", tr("zh", "connected_hint"))
        self.assertEqual(tr("en", "saved", key="CPZ_UI_LANG"), "Saved (CPZ_UI_LANG)")
        self.assertEqual(tr("ja", "saved", key="CPZ_UI_LANG"), "保存しました (CPZ_UI_LANG)")
        self.assertEqual(tr("zh", "saved", key="CPZ_UI_LANG"), "已保存 (CPZ_UI_LANG)")
        self.assertIn("English", gemini_stt_prompt("en"))
        self.assertIn("日本語", gemini_stt_prompt("ja"))
        self.assertIn("简体中文", gemini_stt_prompt("zh"))


if __name__ == "__main__":
    unittest.main()
