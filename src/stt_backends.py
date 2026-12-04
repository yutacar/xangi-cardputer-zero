"""Cloud (Groq / Gemini / OpenAI) 音声文字起こしバックエンド。

OOM 回避のため Python 標準ライブラリ（urllib / json / base64）のみで動作する。
"""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .audio import cleanup_wav
from .i18n import gemini_stt_prompt, normalize_language


@dataclass(frozen=True)
class SttResult:
    """文字起こし結果と使用バックエンド情報。"""

    text: str
    backend_label: str
    elapsed_sec: float
    fallback_used: bool = False


class SttBackend(Protocol):
    """文字起こしバックエンドの共通インターフェース。"""

    label: str

    def transcribe(self, wav_path: Path) -> str:
        """WAV ファイルを文字起こししてテキストを返す。"""


def build_multipart_form_data(
    fields: dict[str, str],
    file_field: str,
    filename: str,
    file_bytes: bytes,
    content_type: str = "audio/wav",
) -> tuple[bytes, str]:
    """外部ライブラリ不要で multipart/form-data ボディを組み立てる。"""
    boundary = f"----cpz-stt-{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(f"{value}\r\n".encode("utf-8"))

    chunks.append(f"--{boundary}\r\n".encode("utf-8"))
    chunks.append(
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'.encode("utf-8")
    )
    chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
    chunks.append(file_bytes)
    chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))

    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


class OpenAiCompatibleSttBackend:
    """Groq / OpenAI 共通の /audio/transcriptions クラウド STT バックエンド。"""

    def __init__(
        self,
        label: str,
        endpoint_url: str,
        api_key: str,
        model: str,
        language: str = "ja",
        timeout_sec: float = 10.0,
    ) -> None:
        self.label = label
        self.endpoint_url = endpoint_url
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.language = language.strip()
        self.timeout_sec = timeout_sec

    def transcribe(self, wav_path: Path) -> str:
        """WAV ファイルを OpenAI 互換 Audio Transcriptions API へ送信する。"""
        if not self.api_key:
            raise RuntimeError(f"{self.label} の API キーが未設定です")
        wav_bytes = wav_path.read_bytes()
        fields = {
            "model": self.model,
            "response_format": "json",
        }
        if self.language:
            fields["language"] = self.language

        body, content_type = build_multipart_form_data(
            fields=fields,
            file_field="file",
            filename=wav_path.name,
            file_bytes=wav_bytes,
            content_type="audio/wav",
        )
        req = urllib.request.Request(
            self.endpoint_url,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": content_type,
                "User-Agent": "xangi-cardputer-zero/0.2",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:240]
            raise RuntimeError(f"{self.label} HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"{self.label} 接続エラー: {exc.reason}") from exc

        data = json.loads(raw) if raw else {}
        return str(data.get("text") or "").strip()


class GroqSttBackend(OpenAiCompatibleSttBackend):
    """Groq Whisper API (whisper-large-v3-turbo) バックエンド。"""

    def __init__(
        self,
        api_key: str,
        model: str = "whisper-large-v3-turbo",
        language: str = "ja",
        timeout_sec: float = 10.0,
    ) -> None:
        super().__init__(
            label="Cloud/Groq",
            endpoint_url="https://api.groq.com/openai/v1/audio/transcriptions",
            api_key=api_key,
            model=model,
            language=language,
            timeout_sec=timeout_sec,
        )


class OpenAiSttBackend(OpenAiCompatibleSttBackend):
    """OpenAI Audio Transcriptions API バックエンド。"""

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4o-mini-transcribe",
        language: str = "ja",
        timeout_sec: float = 10.0,
    ) -> None:
        super().__init__(
            label="Cloud/OpenAI",
            endpoint_url="https://api.openai.com/openai/v1/audio/transcriptions",
            api_key=api_key,
            model=model,
            language=language,
            timeout_sec=timeout_sec,
        )


class GeminiSttBackend:
    """Gemini API (generateContent + inline_data WAV) による日本語文字起こしバックエンド。"""

    label = "Cloud/Gemini"

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-2.5-flash",
        language: str = "en",
        timeout_sec: float = 10.0,
    ) -> None:
        self.api_key = api_key.strip()
        self.model = model.strip() or "gemini-2.5-flash"
        self.language = normalize_language(language)
        self.timeout_sec = timeout_sec

    def transcribe(self, wav_path: Path) -> str:
        """WAV ファイルを base64 エンコードして Gemini API で文字起こしする。"""
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY が未設定です")
        wav_b64 = base64.b64encode(wav_path.read_bytes()).decode("ascii")
        prompt = gemini_stt_prompt(self.language)
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt},
                        {
                            "inline_data": {
                                "mime_type": "audio/wav",
                                "data": wav_b64,
                            }
                        },
                    ]
                }
            ],
            "generationConfig": {
                "temperature": 0.0,
            },
        }
        quoted_model = urllib.parse.quote(self.model, safe="")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{quoted_model}:generateContent"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": self.api_key,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:240]
            raise RuntimeError(f"Cloud/Gemini HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Cloud/Gemini 接続エラー: {exc.reason}") from exc

        data = json.loads(raw) if raw else {}
        candidates = data.get("candidates") or []
        if not candidates:
            return ""
        parts = (candidates[0].get("content") or {}).get("parts") or []
        texts = [str(p.get("text") or "") for p in parts if isinstance(p, dict)]
        return "".join(texts).strip()


class CloudSttEngine:
    """Cloud (Groq / Gemini / OpenAI) 音声文字起こしを管理するエンジン。"""

    def __init__(self, cloud_backend: SttBackend | None = None) -> None:
        self.cloud_backend = cloud_backend

    @property
    def is_configured(self) -> bool:
        """利用可能なクラウド STT バックエンド（API キー）が設定済みかを返す。"""
        return self.cloud_backend is not None

    @property
    def active_label(self) -> str:
        """UI 表示用の現在の想定バックエンドラベルを返す。"""
        if self.cloud_backend is not None:
            return self.cloud_backend.label
        return "STT(未設定)"

    def transcribe_wav(self, wav_path: Path, cleanup: bool = True) -> SttResult:
        """指定 WAV をクラウド STT で文字起こしし、処理完了後に必ず WAV を削除する。"""
        started = time.monotonic()
        try:
            if self.cloud_backend is None:
                raise RuntimeError("APIキーを設定してください ([Settings])")
            text = self.cloud_backend.transcribe(wav_path)
            return SttResult(
                text=text,
                backend_label=self.cloud_backend.label,
                elapsed_sec=time.monotonic() - started,
                fallback_used=False,
            )
        finally:
            if cleanup:
                cleanup_wav(wav_path)


def build_stt_engine(
    provider: str = "auto",
    groq_api_key: str = "",
    groq_model: str = "whisper-large-v3-turbo",
    gemini_api_key: str = "",
    gemini_model: str = "gemini-2.5-flash",
    openai_api_key: str = "",
    openai_model: str = "gpt-4o-mini-transcribe",
    language: str = "en",
    timeout_sec: float = 10.0,
) -> CloudSttEngine:
    """設定値から Cloud (Groq / Gemini / OpenAI) STT エンジンを構築する。"""
    prov = provider.strip().lower() or "auto"
    lang_code = normalize_language(language)
    cloud_backend: SttBackend | None = None

    if prov == "groq" or (prov == "auto" and groq_api_key.strip()):
        if groq_api_key.strip():
            cloud_backend = GroqSttBackend(
                api_key=groq_api_key,
                model=groq_model,
                language=lang_code,
                timeout_sec=timeout_sec,
            )
    elif prov == "gemini" or (prov == "auto" and gemini_api_key.strip()):
        if gemini_api_key.strip():
            cloud_backend = GeminiSttBackend(
                api_key=gemini_api_key,
                model=gemini_model,
                language=lang_code,
                timeout_sec=timeout_sec,
            )
    elif prov == "openai" or (prov == "auto" and openai_api_key.strip()):
        if openai_api_key.strip():
            cloud_backend = OpenAiSttBackend(
                api_key=openai_api_key,
                model=openai_model,
                language=lang_code,
                timeout_sec=timeout_sec,
            )

    return CloudSttEngine(cloud_backend=cloud_backend)
