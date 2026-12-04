"""Cloud (Groq / Gemini / OpenAI) 音声文字起こしバックエンドの単体テスト。"""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
import wave
from pathlib import Path
from unittest import mock

from src.audio import MockAudioRecorder
from src.config import compute_poll_interval, update_env_file
from src.stt_backends import (
    CloudSttEngine,
    GeminiSttBackend,
    GroqSttBackend,
    OpenAiSttBackend,
    build_stt_engine,
)


def _create_dummy_wav(path: Path, duration_sec: float = 0.5) -> Path:
    """テスト用の 16kHz/16bit/mono WAV ファイルを生成する。"""
    sample_count = int(16000 * duration_sec)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * sample_count)
    return path


class _FakeHttpResponse:
    """urllib.request.urlopen のモックレスポンス。"""

    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


class TestCloudSttBackends(unittest.TestCase):
    """Cloud 3社・API キー未設定時の検証・一時ファイル削除・短録音スキップを検証する。"""

    def test_groq_stt_backend_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = _create_dummy_wav(Path(tmp) / "ptt_rec.wav")
            backend = GroqSttBackend(api_key="test-groq-key")
            with mock.patch("urllib.request.urlopen", return_value=_FakeHttpResponse({"text": "こんにちはGroq"})) as m:
                text = backend.transcribe(wav)
            self.assertEqual(text, "こんにちはGroq")
            req = m.call_args[0][0]
            self.assertIn("api.groq.com", req.full_url)
            self.assertEqual(req.headers.get("Authorization"), "Bearer test-groq-key")

    def test_openai_stt_backend_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = _create_dummy_wav(Path(tmp) / "ptt_rec.wav")
            backend = OpenAiSttBackend(api_key="test-openai-key")
            with mock.patch("urllib.request.urlopen", return_value=_FakeHttpResponse({"text": "こんにちはOpenAI"})) as m:
                text = backend.transcribe(wav)
            self.assertEqual(text, "こんにちはOpenAI")
            req = m.call_args[0][0]
            self.assertIn("api.openai.com", req.full_url)

    def test_gemini_stt_backend_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = _create_dummy_wav(Path(tmp) / "ptt_rec.wav")
            backend = GeminiSttBackend(api_key="test-gemini-key")
            fake_payload = {"candidates": [{"content": {"parts": [{"text": "こんにちはGemini"}]}}]}
            with mock.patch("urllib.request.urlopen", return_value=_FakeHttpResponse(fake_payload)) as m:
                text = backend.transcribe(wav)
            self.assertEqual(text, "こんにちはGemini")
            req = m.call_args[0][0]
            self.assertIn("generativelanguage.googleapis.com", req.full_url)

    def test_unconfigured_engine_reports_missing_key_and_cleans_wav(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = _create_dummy_wav(Path(tmp) / "ptt_rec.wav")
            engine = build_stt_engine(provider="auto")
            self.assertFalse(engine.is_configured)
            with self.assertRaisesRegex(RuntimeError, "APIキーを設定してください"):
                engine.transcribe_wav(wav, cleanup=True)
            self.assertFalse(wav.exists())

    def test_cloud_error_raises_and_cleans_wav(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav = _create_dummy_wav(Path(tmp) / "ptt_rec.wav")
            cloud = GroqSttBackend(api_key="test-key")
            engine = CloudSttEngine(cloud_backend=cloud)

            with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
                with self.assertRaises(RuntimeError):
                    engine.transcribe_wav(wav, cleanup=True)

            self.assertFalse(wav.exists())

    def test_short_recording_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "ptt_rec.wav"
            recorder = MockAudioRecorder(duration_sec=0.2, wav_path=wav_path)
            recorder.start()
            rec = recorder.stop_to_wav()
            self.assertTrue(rec.skipped_too_short)
            self.assertIsNone(rec.wav_path)
            self.assertFalse(wav_path.exists())

    def test_build_stt_engine_auto_provider_priority(self) -> None:
        # Groq -> Gemini -> OpenAI の優先順で自動選択されること
        e1 = build_stt_engine(provider="auto", groq_api_key="g", gemini_api_key="m", openai_api_key="o")
        self.assertTrue(e1.is_configured)
        self.assertEqual(e1.active_label, "Cloud/Groq")

        e2 = build_stt_engine(provider="auto", gemini_api_key="m", openai_api_key="o")
        self.assertEqual(e2.active_label, "Cloud/Gemini")

        e3 = build_stt_engine(provider="auto", openai_api_key="o")
        self.assertEqual(e3.active_label, "Cloud/OpenAI")

        e4 = build_stt_engine(provider="gemini", groq_api_key="g", gemini_api_key="m")
        self.assertEqual(e4.active_label, "Cloud/Gemini")

        e5 = build_stt_engine(provider="gemini", groq_api_key="g", gemini_api_key="")
        self.assertFalse(e5.is_configured)

    def test_update_env_file_preserves_comments_and_updates_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text("# comment\nXANGI_BASE_URL=http://old:18888\nGROQ_API_KEY=old\n", encoding="utf-8")
            update_env_file(env_path, {"GROQ_API_KEY": "gsk_new", "GEMINI_API_KEY": "AIza_new"})
            content = env_path.read_text(encoding="utf-8")
            self.assertIn("# comment", content)
            self.assertIn("XANGI_BASE_URL=http://old:18888", content)
            self.assertIn("GROQ_API_KEY=gsk_new", content)
            self.assertIn("GEMINI_API_KEY=AIza_new", content)
            self.assertEqual(env_path.stat().st_mode & 0o777, 0o600)

    def test_compute_poll_interval_exponential_backoff(self) -> None:
        self.assertEqual(compute_poll_interval(3.0, 0), 3.0)
        self.assertEqual(compute_poll_interval(3.0, 1), 6.0)
        self.assertEqual(compute_poll_interval(3.0, 2), 12.0)
        self.assertEqual(compute_poll_interval(3.0, 3), 24.0)
        # 最大上限 30 秒で頭打ちになること
        self.assertEqual(compute_poll_interval(3.0, 4), 30.0)
        self.assertEqual(compute_poll_interval(3.0, 10), 30.0)


if __name__ == "__main__":
    unittest.main()
