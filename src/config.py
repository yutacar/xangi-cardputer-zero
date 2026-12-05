"""アプリケーション設定の読み込みモジュール。"""

from __future__ import annotations

import hashlib
import os
import re
import socket
import uuid
from dataclasses import dataclass
from pathlib import Path

from .i18n import normalize_language


def load_dotenv(env_path: Path) -> None:
    """指定された .env ファイルを読み込み、未設定の環境変数へ反映する。"""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def update_env_file(env_path: Path, updates: dict[str, str]) -> None:
    """指定された .env ファイルのキーを安全に更新・追記し、パーミッションを 0600 に保つ。"""
    env_path.parent.mkdir(parents=True, exist_ok=True)
    existing_lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.is_file() else []

    remaining = dict(updates)
    new_lines: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in remaining:
            val = remaining.pop(key)
            new_lines.append(f"{key}={val}")
        else:
            new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass

    # 同一プロセス内の環境変数にも即時反映する
    for key, val in updates.items():
        os.environ[key] = val


def resolve_device_id(explicit: str = "", machine_id_path: Path = Path("/etc/machine-id")) -> str:
    """複数台 CardputerZero を識別するための安定したデバイス ID を生成・正規化する。"""
    cleaned = re.sub(r"[^a-zA-Z0-9._-]", "", (explicit or "").strip())[:32]
    if cleaned:
        return cleaned
    seed = ""
    try:
        if machine_id_path.is_file():
            seed = machine_id_path.read_text(encoding="utf-8").strip()
    except OSError:
        seed = ""
    if not seed:
        seed = f"{socket.gethostname()}-{uuid.getnode()}"
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8]
    return f"cpz-{digest}"


def compute_poll_interval(base_interval: float, consecutive_failures: int, max_interval: float = 30.0) -> float:
    """連続失敗回数に応じた指数バックオフ待機時間（秒）を返す。"""
    base = max(1.0, float(base_interval))
    if consecutive_failures <= 0:
        return base
    exponent = min(consecutive_failures, 6)
    return min(max_interval, base * (2 ** exponent))


@dataclass(frozen=True)
class AppConfig:
    """CardputerZero クライアントの動作設定。"""

    env_path: Path
    xangi_base_url: str
    xangi_token: str
    xangi_inbox_path: str
    ui_language: str
    stt_url: str
    stt_provider: str
    stt_language: str
    stt_timeout_sec: float
    stt_auto_send: bool
    groq_api_key: str
    groq_model: str
    gemini_api_key: str
    gemini_model: str
    openai_api_key: str
    openai_model: str
    audio_device: str
    audio_rate: int
    fb_device: str
    input_device: str
    font_path: str
    font_size: int
    screen_width: int
    screen_height: int
    poll_interval_sec: float
    source_name: str
    default_session_title: str
    power_save_timeout_sec: float = 60.0
    device_id: str = ""
    ssh_user: str = "pi"
    camera_enabled: str = "auto"
    camera_width: int = 640
    camera_height: int = 480
    camera_quality: int = 80
    camera_rotation: int = 180

    @classmethod
    def from_env(cls, env_file: str | None = None) -> "AppConfig":
        """環境変数（および .env ファイル）から設定を生成する。"""
        candidates = []
        if env_file:
            candidates.append(Path(env_file))
        else:
            candidates.append(Path.cwd() / ".env")
            candidates.append(Path(__file__).resolve().parent.parent / ".env")
            candidates.append(Path("/etc/xangi-cardputer-zero.env"))

        resolved_env_path = Path(env_file) if env_file else (Path(__file__).resolve().parent.parent / ".env")
        for path in candidates:
            if path.is_file():
                resolved_env_path = path
                load_dotenv(path)
                break

        base_url = os.environ.get("XANGI_BASE_URL", "http://127.0.0.1:18888").strip().rstrip("/")
        token = os.environ.get("XANGI_TOKEN", "").strip()
        inbox_path = os.environ.get("XANGI_INBOX_PATH", "/api/cardputer/inbox").strip() or "/api/cardputer/inbox"
        ui_language = normalize_language(os.environ.get("CPZ_UI_LANG", "en"))
        stt_url = os.environ.get("CPZ_STT_URL", "").strip()
        stt_provider = os.environ.get("CPZ_STT_PROVIDER", "auto").strip().lower() or "auto"
        stt_lang_raw = os.environ.get("CPZ_STT_LANG", "").strip()
        stt_language = normalize_language(stt_lang_raw) if stt_lang_raw else ui_language
        stt_timeout_sec = float(os.environ.get("CPZ_STT_TIMEOUT_SEC", "10.0"))
        stt_auto_send_raw = os.environ.get("CPZ_STT_AUTO_SEND", "on").strip().lower()
        stt_auto_send = stt_auto_send_raw not in ("0", "false", "off", "no")
        groq_api_key = os.environ.get("GROQ_API_KEY", "").strip()
        groq_model = os.environ.get("GROQ_STT_MODEL", "whisper-large-v3-turbo").strip() or "whisper-large-v3-turbo"
        gemini_api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        gemini_model = os.environ.get("GEMINI_STT_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
        openai_api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        openai_model = os.environ.get("OPENAI_STT_MODEL", "gpt-4o-mini-transcribe").strip() or "gpt-4o-mini-transcribe"
        audio_device = (
            os.environ.get("AUDIO_DEVICE", "").strip()
            or os.environ.get("CPZ_AUDIO_DEVICE", "plughw:CARD=ES8389Audio,DEV=0").strip()
            or "plughw:CARD=ES8389Audio,DEV=0"
        )
        audio_rate = int(os.environ.get("CPZ_AUDIO_RATE", "16000"))
        fb_device = (
            os.environ.get("CPZ_FB_DEVICE", "").strip()
            or os.environ.get("LV_LINUX_FBDEV_DEVICE", "").strip()
            or "/dev/fb_lcd"
        )
        if not Path(fb_device).exists() and Path("/dev/fb0").exists():
            fb_device = "/dev/fb0"

        return cls(
            env_path=resolved_env_path,
            xangi_base_url=base_url,
            xangi_token=token,
            xangi_inbox_path=inbox_path,
            ui_language=ui_language,
            stt_url=stt_url,
            stt_provider=stt_provider,
            stt_language=stt_language,
            stt_timeout_sec=stt_timeout_sec,
            stt_auto_send=stt_auto_send,
            groq_api_key=groq_api_key,
            groq_model=groq_model,
            gemini_api_key=gemini_api_key,
            gemini_model=gemini_model,
            openai_api_key=openai_api_key,
            openai_model=openai_model,
            audio_device=audio_device,
            audio_rate=audio_rate,
            fb_device=fb_device,
            input_device=os.environ.get("CPZ_INPUT_DEVICE", "").strip(),
            font_path=os.environ.get("CPZ_FONT_PATH", "").strip(),
            font_size=int(os.environ.get("CPZ_FONT_SIZE", "12")),
            screen_width=int(os.environ.get("CPZ_SCREEN_WIDTH", "320")),
            screen_height=int(os.environ.get("CPZ_SCREEN_HEIGHT", "170")),
            poll_interval_sec=float(os.environ.get("CPZ_POLL_INTERVAL_SEC", "3.0")),
            source_name=os.environ.get("CPZ_SOURCE_NAME", "cardputer-zero").strip() or "cardputer-zero",
            default_session_title=os.environ.get("CPZ_SESSION_TITLE", "CardputerZero").strip() or "CardputerZero",
            power_save_timeout_sec=float(os.environ.get("CPZ_POWER_SAVE_SEC", "60.0")),
            device_id=resolve_device_id(os.environ.get("CPZ_DEVICE_ID", "")),
            ssh_user=re.sub(r"[^a-zA-Z0-9._-]", "", os.environ.get("CPZ_SSH_USER", "pi").strip()) or "pi",
            camera_enabled=os.environ.get("CPZ_CAMERA_ENABLED", "auto").strip().lower() or "auto",
            camera_width=int(os.environ.get("CPZ_CAMERA_WIDTH", "640")),
            camera_height=int(os.environ.get("CPZ_CAMERA_HEIGHT", "480")),
            camera_quality=int(os.environ.get("CPZ_CAMERA_QUALITY", "80")),
            camera_rotation=int(os.environ.get("CPZ_CAMERA_ROTATION", "180")),
        )
