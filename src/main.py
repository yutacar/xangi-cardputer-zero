"""CardputerZero 向け xangi 常駐クライアント エントリーポイント。"""

from __future__ import annotations

import argparse
from dataclasses import replace
import json
import os
import queue
import signal
import sys
import threading
import time
from pathlib import Path

from .audio import AudioRecorder, MockAudioRecorder
from .camera import CameraController, MockCameraController, cleanup_photo
from .config import AppConfig, compute_poll_interval, update_env_file
from .display import DisplayBackend, FramebufferDisplay, KeyEvent, PreviewDisplay
from .health_guard import I2CBusHealthGuard
from .i18n import SUPPORTED_LANGUAGES, tr
from .input_evdev import EvdevKeyboardReader
from .romaji import RomajiBuffer, hiragana_to_katakana
from .stt_backends import CloudSttEngine, build_stt_engine
from .ui import CardputerUiRenderer, UiState
from .xangi_client import ChatMessage, MockXangiClient, XangiClient, clean_session_message_content


def _state_file_path() -> Path:
    """最後の入力モード等を永続化する状態ファイルのパスを返す。"""
    base = os.environ.get("XDG_CONFIG_HOME", "").strip()
    root = Path(base) if base else (Path.home() / ".config")
    return root / "xangi-cardputer-zero" / "state.json"


IME_MODE_CYCLE = ("en", "jp", "kata")

# アプリ内設定画面の項目定義: (表示名, envキー, 秘密フラグ, 選択肢タプルまたはNone)
SETTINGS_SPEC: tuple[tuple[str, str, bool, tuple[str, ...] | None], ...] = (
    ("Language", "CPZ_UI_LANG", False, SUPPORTED_LANGUAGES),
    ("xangi URL", "XANGI_BASE_URL", False, None),
    ("xangi Token", "XANGI_TOKEN", True, None),
    ("STT Provider", "CPZ_STT_PROVIDER", False, ("auto", "groq", "gemini", "openai")),
    ("Voice AutoSend", "CPZ_STT_AUTO_SEND", False, ("on", "off")),
    ("Groq Key", "GROQ_API_KEY", True, None),
    ("Gemini Key", "GEMINI_API_KEY", True, None),
    ("OpenAI Key", "OPENAI_API_KEY", True, None),
    ("Font Size", "CPZ_FONT_SIZE", False, ("12", "14", "15", "16", "18")),
)


def mask_secret(value: str, lang: str = "en") -> str:
    """API キーやトークンを完全マスクして表示用文字列を返す。"""
    return "********" if value.strip() else tr(lang, "not_set")


def load_saved_ime_mode() -> str:
    """保存済みの入力モードを読み込む（未保存・異常時は既定の 'en'）。"""
    path = _state_file_path()
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            mode = str(data.get("ime_mode") or "")
            if mode in IME_MODE_CYCLE:
                return mode
    except (OSError, ValueError, TypeError):
        pass
    return "en"


def save_ime_mode(mode: str) -> None:
    """選択された入力モードを状態ファイルへ保存する。"""
    if mode not in IME_MODE_CYCLE:
        return
    path = _state_file_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"ime_mode": mode}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


class CardputerXangiApp:
    """画面描画・キー入力・xangi API 通信を統合管理するアプリ本体。"""

    def __init__(
        self,
        config: AppConfig,
        client: XangiClient,
        display: DisplayBackend,
        event_queue: "queue.Queue[KeyEvent]",
        keyboard_reader: EvdevKeyboardReader | None = None,
        recorder: AudioRecorder | None = None,
        stt_engine: CloudSttEngine | None = None,
        camera: CameraController | None = None,
    ) -> None:
        self.config = config
        self.client = client
        self.display = display
        self.event_queue = event_queue
        self.keyboard_reader = keyboard_reader
        self.recorder = recorder or AudioRecorder(
            device=config.audio_device,
            sample_rate=config.audio_rate,
        )
        self.camera = camera or CameraController(
            mode=config.camera_enabled,
            width=config.camera_width,
            height=config.camera_height,
            quality=config.camera_quality,
            rotation=config.camera_rotation,
        )
        camera_ok = self.camera.detect()
        if camera_ok:
            print(f"[cpz] カメラ検出: backend={self.camera.backend_name}", file=sys.stderr, flush=True)
        self.stt_engine = stt_engine or build_stt_engine(
            provider=config.stt_provider,
            groq_api_key=config.groq_api_key,
            groq_model=config.groq_model,
            gemini_api_key=config.gemini_api_key,
            gemini_model=config.gemini_model,
            openai_api_key=config.openai_api_key,
            openai_model=config.openai_model,
            language=config.stt_language,
            timeout_sec=config.stt_timeout_sec,
        )
        self.renderer = CardputerUiRenderer(
            width=config.screen_width,
            height=config.screen_height,
            font_path=config.font_path,
            font_size=config.font_size,
        )
        initial_ime = load_saved_ime_mode() if config.ui_language == "ja" else "en"
        self.state = UiState(
            ui_language=config.ui_language,
            ime_mode=initial_ime,
            camera_available=camera_ok,
        )
        self._pending_photo_bytes: bytes | None = None
        self._romaji = RomajiBuffer()
        self._state_lock = threading.Lock()
        self._dirty = threading.Event()
        self._stop_event = threading.Event()
        self._sending = False
        self._streaming_sse = False
        self._sse_cancel_event = threading.Event()
        self._fast_poll_until: float = 0.0
        self._poll_failures: int = 0
        self._last_clock = ""
        self._last_activity_at: float = time.monotonic()
        self._is_power_saving: bool = False
        self._i2c_guard = I2CBusHealthGuard(check_interval_sec=15.0, failure_threshold=2)

    def _touch_activity(self) -> None:
        """ユーザー操作や応答受信の最終時刻を更新する。"""
        self._last_activity_at = time.monotonic()

    def _can_enter_power_save(self, now: float | None = None) -> bool:
        """無操作タイムアウトに達しており、処理中でなければ省エネ移行可能と判定する。"""
        timeout = self.config.power_save_timeout_sec
        if timeout <= 0 or self._is_power_saving:
            return False
        if self._sending or self._streaming_sse or self.recorder.is_recording:
            return False
        with self._state_lock:
            if (
                self.state.is_recording
                or self.state.is_transcribing
                or self.state.photo_capturing
                or self.state.view_mode in ("camera_live", "camera_preview")
            ):
                return False
        current = time.monotonic() if now is None else now
        return (current - self._last_activity_at) >= timeout

    def _enter_power_save(self) -> None:
        """画面消灯・ポーリング一時停止の省エネモードへ移行する。"""
        if self._is_power_saving:
            return
        self._is_power_saving = True
        sleep_fn = getattr(self.display, "sleep_display", None)
        if callable(sleep_fn):
            sleep_fn()
        print("[cpz] 省エネモードへ移行しました", file=sys.stderr, flush=True)

    def _exit_power_save(self) -> None:
        """省エネモードを解除し、画面復帰と再描画を行う。"""
        was_saving = self._is_power_saving
        self._is_power_saving = False
        self._touch_activity()
        wake_fn = getattr(self.display, "wake_display", None)
        if callable(wake_fn):
            wake_fn(force=was_saving)
        if was_saving:
            print("[cpz] 省エネモードから復帰しました", file=sys.stderr, flush=True)
            self.request_redraw()

    def request_redraw(self) -> None:
        """再描画フラグを立てる。"""
        self._dirty.set()

    def stop(self) -> None:
        """アプリケーションの終了を要求する。"""
        self._stop_event.set()
        self._dirty.set()

    def run(self) -> None:
        """メインループを開始する。"""
        if self.keyboard_reader is not None:
            devices = self.keyboard_reader.start()
            print(f"[cpz] 検出した入力デバイス: {devices}", file=sys.stderr)

        # 初回データ取得と定期ポーリングをバックグラウンドで開始
        threading.Thread(target=self._initial_sync, daemon=True).start()
        threading.Thread(target=self._poll_loop, daemon=True).start()

        self.request_redraw()

        try:
            while not self._stop_event.is_set():
                if isinstance(self.display, PreviewDisplay):
                    self.display.pump_events()
                    if self.display.closed:
                        break
                    self._drain_key_events()
                else:
                    # キーイベントが来たら即座に反応し、無操作時（特に省エネ中）は待機を伸ばして省CPU化する
                    wait_timeout = 0.25 if self._is_power_saving else 0.05
                    try:
                        first_ev = self.event_queue.get(timeout=wait_timeout)
                        self._handle_key_event(first_ev)
                        self._drain_key_events()
                    except queue.Empty:
                        pass

                # 一定時間操作がなければ省エネモードへ移行する
                if self._can_enter_power_save():
                    self._enter_power_save()

                # 録音中は経過秒数をリアルタイムに更新し、arecord が異常終了した場合はエラー表示する
                if self.recorder.is_recording:
                    elapsed = self.recorder.elapsed_sec
                    with self._state_lock:
                        if int(elapsed) != int(self.state.rec_elapsed_sec) or not self.state.is_recording:
                            self.state.is_recording = True
                            self.state.rec_elapsed_sec = elapsed
                            self.request_redraw()
                else:
                    with self._state_lock:
                        was_recording = self.state.is_recording
                    if was_recording:
                        err_msg = "録音が途中で終了しました"
                        try:
                            self.recorder.stop()
                        except Exception as exc:
                            err_msg = str(exc)
                        with self._state_lock:
                            self.state.is_recording = False
                            self.state.rec_elapsed_sec = 0.0
                            self.state.status_notice = err_msg
                        self.request_redraw()

                # 分単位で時刻が変わった場合もステータスバーを更新する（省エネ中はスキップ）
                now_clock = time.strftime("%H:%M")
                if not self._is_power_saving and now_clock != self._last_clock:
                    self._last_clock = now_clock
                    self.request_redraw()

                if not self._is_power_saving and self._dirty.is_set():
                    self._dirty.clear()
                    # ロック保持時間を最小化するためスナップショットを取得してから描画する
                    with self._state_lock:
                        snapshot = replace(
                            self.state,
                            messages=list(self.state.messages),
                            sessions=list(self.state.sessions),
                            settings_items=list(self.state.settings_items),
                        )
                        had_focus_req = snapshot.focus_latest_assistant_top
                        self.state.focus_latest_assistant_top = False
                    frame = self.renderer.render(snapshot)
                    if had_focus_req:
                        with self._state_lock:
                            self.state.scroll_offset = snapshot.scroll_offset
                    self.display.render(frame)

                if isinstance(self.display, PreviewDisplay):
                    time.sleep(0.02)
        finally:
            self._stop_event.set()
            self.camera.stop_live_stream()
            cleanup_photo(self.state.photo_path)
            if self.keyboard_reader is not None:
                self.keyboard_reader.stop()
            self.display.close()

    def _initial_sync(self) -> None:
        """起動時にセッション一覧を取得し、最新セッション（または新規セッション）を開く。"""
        self._refresh_sessions(auto_select=True)

    def _poll_loop(self) -> None:
        """現在のセッション履歴を定期的にポーリングする（送信直後は1秒、連続失敗時は指数バックオフ）。"""
        while True:
            if time.monotonic() < self._fast_poll_until and self._poll_failures == 0:
                interval = 1.0
            else:
                interval = compute_poll_interval(self.config.poll_interval_sec, self._poll_failures)
            if self._stop_event.wait(interval):
                break
            if not self._is_power_saving and self._i2c_guard.check_and_recover():
                print(
                    "[cpz] 内蔵 i2c-1 バス異常を検知したため grove_fun=0 へ自動復旧しました",
                    file=sys.stderr,
                    flush=True,
                )
                with self._state_lock:
                    self.state.status_notice = tr(self.config.ui_language, "i2c_recovered")
                self.request_redraw()
            with self._state_lock:
                session_id = self.state.current_session_id
                view_mode = self.state.view_mode
                busy_voice = self.state.is_recording or self.state.is_transcribing
            if (
                not self._is_power_saving
                and view_mode == "chat"
                and session_id
                and not self._sending
                and not self._streaming_sse
                and not busy_voice
                and not self.recorder.is_recording
            ):
                self._refresh_current_session(silent=True)

    def _refresh_sessions(self, auto_select: bool = False) -> None:
        """CardputerZero が作成した Web セッションのみを xangi から取得して状態を更新する。"""
        try:
            sessions = self.client.list_sessions(
                limit=15,
                platforms=("web",),
                title_prefix=self.config.default_session_title,
            )
            print(
                f"[cpz] CardputerZero セッション一覧取得: {len(sessions)}件",
                file=sys.stderr,
                flush=True,
            )
            with self._state_lock:
                self.state.sessions = sessions
                self.state.connection_status = "online"
                self.state.status_notice = ""
                current_id = self.state.current_session_id

            if auto_select and not current_id:
                if sessions:
                    self._open_session(sessions[0].session_id)
                else:
                    self._create_and_open_session()
            else:
                self.request_redraw()
        except Exception as exc:
            print(f"[cpz] セッション一覧取得エラー: {exc}", file=sys.stderr, flush=True)
            with self._state_lock:
                self.state.connection_status = "offline"
                self.state.status_notice = f"接続エラー: {exc}"
            self.request_redraw()

    def _open_session(self, session_id: str) -> None:
        """指定したセッションの履歴を取得してチャット画面を開く。"""
        self._sse_cancel_event.set()
        with self._state_lock:
            self.state.current_session_id = session_id
            self.state.view_mode = "chat"
            self.state.scroll_offset = 0
            self.state.status_notice = "読み込み中..."
        self.request_redraw()
        self._refresh_current_session(silent=False)

    def _create_and_open_session(self) -> None:
        """新しい Web セッションを作成してチャット画面を開く。"""
        with self._state_lock:
            self.state.connection_status = "busy"
            self.state.status_notice = "新規セッション作成中..."
            self.state.view_mode = "chat"
        self.request_redraw()

        try:
            new_title = f"{self.config.default_session_title} {time.strftime('%m/%d %H:%M')}"
            detail = self.client.create_web_session(title=new_title)
            with self._state_lock:
                self.state.current_session_id = detail.session_id
                self.state.current_session_title = detail.title
                self.state.current_platform = detail.platform
                self.state.messages = []
                self.state.scroll_offset = 0
                self.state.connection_status = "online"
                self.state.status_notice = ""
            self._refresh_sessions(auto_select=False)
        except Exception as exc:
            with self._state_lock:
                self.state.connection_status = "offline"
                self.state.status_notice = f"作成エラー: {exc}"
        self.request_redraw()

    def _refresh_current_session(self, silent: bool = False) -> None:
        """開いているセッションの最新メッセージを取得する。"""
        with self._state_lock:
            session_id = self.state.current_session_id
        if not session_id:
            return
        try:
            detail = self.client.get_session_detail(session_id, limit=30)
            self._poll_failures = 0
            if not silent:
                print(
                    f"[cpz] セッション開く: [{detail.platform}] {detail.title} (履歴={len(detail.messages)}件)",
                    file=sys.stderr,
                    flush=True,
                )
            changed = not silent
            with self._state_lock:
                if self.state.current_session_id == session_id:
                    prev_sig = [
                        (m.message_id, m.role, m.content) for m in self.state.messages
                    ]
                    new_sig = [
                        (m.message_id, m.role, m.content) for m in detail.messages
                    ]
                    prev_assistant_ids = [
                        (m.message_id, m.content) for m in self.state.messages if m.role == "assistant"
                    ]
                    new_assistant_ids = [
                        (m.message_id, m.content) for m in detail.messages if m.role == "assistant"
                    ]
                    assistant_updated = bool(new_assistant_ids) and (new_assistant_ids != prev_assistant_ids)
                    new_conn = "busy" if self._sending else "online"

                    if (
                        new_sig != prev_sig
                        or self.state.current_session_title != detail.title
                        or self.state.current_platform != detail.platform
                        or self.state.connection_status != new_conn
                    ):
                        changed = True

                    self.state.current_session_title = detail.title
                    self.state.current_platform = detail.platform
                    self.state.messages = detail.messages
                    if assistant_updated or not silent:
                        # 新着返答が届いたとき／セッションを開いたときは最新返答の書き出し行へフォーカス
                        self.state.focus_latest_assistant_top = True
                    self.state.connection_status = new_conn
                    if not self._sending:
                        if self.state.status_notice:
                            changed = True
                        self.state.status_notice = ""
            if changed:
                self.request_redraw()
        except Exception as exc:
            self._poll_failures += 1
            print(f"[cpz] セッション詳細取得エラー (連続{self._poll_failures}回): {exc}", file=sys.stderr, flush=True)
            if not silent:
                with self._state_lock:
                    self.state.connection_status = "offline"
                    self.state.status_notice = tr(self.config.ui_language, "fetch_error", err=exc)
                self.request_redraw()

    def _send_input_async(
        self,
        text: str,
        image_bytes: bytes | None = None,
        image_mime: str = "image/jpeg",
    ) -> None:
        """入力テキスト（任意で撮影画像付き）をバックグラウンドスレッドで送信する。"""
        display_text = f"[Photo] {text}" if image_bytes else text
        with self._state_lock:
            session_id = self.state.current_session_id
            platform = self.state.current_platform
            self._sending = True
            self.state.connection_status = "busy"
            self.state.status_notice = tr(self.config.ui_language, "sending")
            self.state.scroll_offset = 0
            # 送信直後に画面上へ即時反映する
            self.state.messages.append(ChatMessage(message_id="pending", role="user", content=display_text))
        self.request_redraw()

        def worker() -> None:
            try:
                target_id = session_id
                target_platform = platform
                if not target_id:
                    new_title = f"{self.config.default_session_title} {time.strftime('%m/%d %H:%M')}"
                    created = self.client.create_web_session(title=new_title)
                    target_id = created.session_id
                    target_platform = created.platform
                    with self._state_lock:
                        self.state.current_session_id = target_id
                        self.state.current_session_title = created.title
                        self.state.current_platform = target_platform

                print(
                    f"[cpz] 送信: platform={target_platform} session={target_id} image={len(image_bytes) if image_bytes else 0}B text={text!r}",
                    file=sys.stderr,
                    flush=True,
                )
                resp = self.client.send_message(
                    target_id,
                    target_platform,
                    text,
                    image_bytes=image_bytes,
                    image_mime=image_mime,
                )
                print(f"[cpz] 送信完了: {resp}", file=sys.stderr, flush=True)
                self._poll_failures = 0

                events_url = (
                    str(resp.get("eventsUrl") or resp.get("events_url") or "").strip()
                    if isinstance(resp, dict)
                    else ""
                )
                if target_platform == "web" and not isinstance(self.client, MockXangiClient):
                    if not events_url:
                        events_url = f"/api/events/stream?thread_id=web%3A{target_id}"
                    with self._state_lock:
                        self.state.connection_status = "busy"
                        self.state.status_notice = tr(self.config.ui_language, "thinking")
                    self.request_redraw()
                    self._start_sse_stream(target_id, events_url)
                else:
                    self._fast_poll_until = time.monotonic() + 30.0
                    detail = self.client.get_session_detail(target_id, limit=30)
                    with self._state_lock:
                        self.state.messages = detail.messages
                        self.state.focus_latest_assistant_top = True
                        self.state.connection_status = "online"
                        self.state.status_notice = ""
            except Exception as exc:
                self._poll_failures += 1
                print(f"[cpz] 送信エラー: {exc}", file=sys.stderr, flush=True)
                with self._state_lock:
                    # 失敗時は仮表示メッセージを取り除き、打ち直し不要で再送できるよう入力欄へ復元する
                    if self.state.messages and self.state.messages[-1].message_id == "pending":
                        self.state.messages.pop()
                    if not self.state.input_text:
                        self.state.input_text = text
                    self.state.connection_status = "offline"
                    self.state.status_notice = tr(self.config.ui_language, "send_error", err=exc)
            finally:
                self._sending = False
                self._touch_activity()
                self.request_redraw()

        threading.Thread(target=worker, daemon=True).start()

    def _start_sse_stream(self, session_id: str, events_url: str) -> None:
        """送信後の xangi 応答を SSE (/api/events/stream) でリアルタイム受信する。"""
        self._sse_cancel_event.set()
        cancel_ev = threading.Event()
        self._sse_cancel_event = cancel_ev
        self._streaming_sse = True

        def sse_worker() -> None:
            last_redraw = 0.0
            first_delta_seen = False
            completed = False
            completed_with_text = False

            def on_event(payload: dict) -> None:
                nonlocal last_redraw, first_delta_seen, completed, completed_with_text
                if cancel_ev.is_set() or self._stop_event.is_set():
                    return
                ev_type = str(payload.get("type") or "")

                if ev_type == "turn.started":
                    with self._state_lock:
                        if self.state.current_session_id == session_id:
                            self.state.connection_status = "busy"
                            self.state.status_notice = tr(self.config.ui_language, "thinking")
                    self.request_redraw()
                    return

                if ev_type == "message.delta":
                    raw_text = (
                        payload.get("full_text")
                        or payload.get("fullText")
                        or payload.get("text")
                        or ""
                    )
                    chunk_text = str(payload.get("chunk") or "")
                    cleaned = clean_session_message_content(raw_text, max_chars=2000) if raw_text else ""
                    if not cleaned and not chunk_text:
                        return
                    now = time.monotonic()
                    with self._state_lock:
                        if self.state.current_session_id != session_id:
                            return
                        if self.state.messages and self.state.messages[-1].message_id == "streaming":
                            if cleaned:
                                self.state.messages[-1].content = cleaned
                            else:
                                self.state.messages[-1].content += chunk_text
                        else:
                            initial = cleaned or chunk_text
                            self.state.messages.append(
                                ChatMessage(message_id="streaming", role="assistant", content=initial)
                            )
                        self.state.status_notice = ""
                        if not first_delta_seen:
                            first_delta_seen = True
                            self.state.focus_latest_assistant_top = True
                    # CardputerZero の CPU 負荷を抑えるため 120ms 間隔で再描画を間引く
                    if now - last_redraw >= 0.12:
                        last_redraw = now
                        self.request_redraw()
                    return

                if ev_type == "turn.complete":
                    completed = True
                    raw_text = payload.get("text") or ""
                    cleaned = clean_session_message_content(raw_text, max_chars=2000)
                    with self._state_lock:
                        if self.state.current_session_id == session_id:
                            if cleaned:
                                completed_with_text = True
                                if self.state.messages and self.state.messages[-1].message_id == "streaming":
                                    self.state.messages[-1].content = cleaned
                                else:
                                    self.state.messages.append(
                                        ChatMessage(message_id="completed", role="assistant", content=cleaned)
                                    )
                            elif self.state.messages and self.state.messages[-1].message_id == "streaming" and self.state.messages[-1].content:
                                completed_with_text = True
                            self.state.focus_latest_assistant_top = True
                            self.state.connection_status = "online"
                            self.state.status_notice = ""
                    self.request_redraw()
                    return

                if ev_type == "agent.error":
                    completed = True
                    err_msg = str(payload.get("message") or "agent error")
                    with self._state_lock:
                        if self.state.current_session_id == session_id:
                            self.state.connection_status = "online"
                            self.state.status_notice = tr(self.config.ui_language, "xangi_error", err=err_msg)
                    self.request_redraw()

            try:
                self.client.stream_turn_events(
                    events_url=events_url,
                    on_event=on_event,
                    stop_event=cancel_ev,
                    timeout=90.0,
                )
            except Exception as exc:
                print(f"[cpz] SSE ストリーム終了/フォールバック: {exc}", file=sys.stderr, flush=True)
            finally:
                self._streaming_sse = False
                if not completed and not cancel_ev.is_set():
                    # SSE が完了前に切れた場合は高速ポーリングへフォールバックする
                    self._fast_poll_until = time.monotonic() + 20.0
                # SSE で本文確定済みの場合は直後の全件再取得をスキップして負荷を削減する
                if not completed_with_text and not cancel_ev.is_set() and not self._stop_event.is_set():
                    self._refresh_current_session(silent=True)

        threading.Thread(target=sse_worker, daemon=True).start()

    def _start_recording(self) -> None:
        """マイク録音を開始する（API キー未設定時・録音中・認識中は開始しない）。"""
        with self._state_lock:
            if self.state.is_transcribing or self.state.is_recording or self.recorder.is_recording:
                return
        if not self.stt_engine.is_configured:
            with self._state_lock:
                self.state.status_notice = tr(self.config.ui_language, "need_api_key")
            print("[cpz] 録音スキップ: STT APIキー未設定", file=sys.stderr, flush=True)
            self.request_redraw()
            return
        try:
            self.recorder.start()
            with self._state_lock:
                self.state.is_recording = True
                self.state.rec_elapsed_sec = 0.0
                self.state.status_notice = ""
            print("[cpz] 録音開始", file=sys.stderr, flush=True)
        except Exception as exc:
            print(f"[cpz] 録音開始エラー: {exc}", file=sys.stderr, flush=True)
            with self._state_lock:
                self.state.is_recording = False
                self.state.status_notice = tr(self.config.ui_language, "mic_error", err=exc)
        self.request_redraw()

    def _stop_recording_and_transcribe(self) -> None:
        """マイク録音を停止し、/dev/shm/ptt_rec.wav を Cloud/Local ハイブリッド STT で文字起こしする。"""
        with self._state_lock:
            if self.state.is_transcribing:
                return
            if not (self.state.is_recording or self.recorder.is_recording):
                return
            self.state.is_recording = False
            self.state.rec_elapsed_sec = 0.0
            self.state.is_transcribing = True
            self.state.transcribing_label = self.stt_engine.active_label
            self.state.connection_status = "busy"
            self.state.status_notice = ""
        self.request_redraw()

        def stt_worker() -> None:
            auto_send_text = ""
            try:
                rec = self.recorder.stop_to_wav()
                if rec.skipped_too_short or rec.wav_path is None:
                    print(
                        f"[cpz] 録音スキップ（{rec.duration_sec:.2f}s < 0.4s）",
                        file=sys.stderr,
                        flush=True,
                    )
                    with self._state_lock:
                        self.state.status_notice = tr(self.config.ui_language, "rec_too_short")
                        self.state.connection_status = "online"
                    return

                print(
                    f"[cpz] 録音完了: {rec.duration_sec:.2f}s ({rec.pcm_bytes} bytes, rms={rec.rms_level}, peak={rec.peak_level}) -> {rec.wav_path}",
                    file=sys.stderr,
                    flush=True,
                )
                result = self.stt_engine.transcribe_wav(rec.wav_path, cleanup=True)
                print(
                    f"[cpz] STT 完了: backend={result.backend_label} elapsed={result.elapsed_sec:.2f}s text={result.text!r}",
                    file=sys.stderr,
                    flush=True,
                )
                with self._state_lock:
                    if result.text:
                        if self.state.input_text and not self.state.input_text.endswith(" "):
                            self.state.input_text += " "
                        self.state.input_text += result.text
                        self.state.status_notice = ""
                        if (
                            self.config.stt_auto_send
                            and self.state.view_mode == "chat"
                            and not self._sending
                        ):
                            auto_send_text = self.state.input_text.strip()
                            self.state.input_text = ""
                            self._romaji.clear()
                            self.state.ime_pending = ""
                    else:
                        self.state.status_notice = tr(self.config.ui_language, "stt_empty")
                    self.state.connection_status = "online"
            except Exception as exc:
                print(f"[cpz] STT エラー: {exc}", file=sys.stderr, flush=True)
                with self._state_lock:
                    self.state.connection_status = "online"
                    self.state.status_notice = tr(self.config.ui_language, "stt_error", err=exc)
            finally:
                with self._state_lock:
                    self.state.is_transcribing = False
                if auto_send_text:
                    self._send_input_async(auto_send_text)
                else:
                    self.request_redraw()

        threading.Thread(target=stt_worker, daemon=True).start()

    def _toggle_recording(self) -> None:
        """トグル操作でマイク録音の開始・停止を切り替える。"""
        with self._state_lock:
            currently_recording = self.state.is_recording or self.recorder.is_recording
        if not currently_recording:
            self._start_recording()
        else:
            self._stop_recording_and_transcribe()

    def _drain_key_events(self) -> None:
        """キューに溜まったキーイベントを処理する。"""
        while True:
            try:
                ev = self.event_queue.get_nowait()
            except queue.Empty:
                break
            self._handle_key_event(ev)

    def _handle_key_event(self, ev: KeyEvent) -> None:
        """画面モードに応じてキーイベントを振り分ける。"""
        if ev.kind in ("ctrl_q", "quit"):
            self._exit_power_save()
            self.stop()
            return

        if self._is_power_saving:
            # 省エネ復帰の 1 打目は画面点灯のみに使い、誤入力・誤送信を防ぐ
            self._exit_power_save()
            return

        self._touch_activity()
        wake_fn = getattr(self.display, "wake_display", None)
        if callable(wake_fn):
            wake_fn()

        if ev.kind == "wake":
            return

        with self._state_lock:
            view_mode = self.state.view_mode

        if view_mode == "sessions":
            self._handle_sessions_key(ev)
        elif view_mode == "settings":
            self._handle_settings_key(ev)
        elif view_mode == "camera_live":
            self._handle_camera_live_key(ev)
        elif view_mode == "camera_preview":
            self._handle_camera_preview_key(ev)
        else:
            self._handle_chat_key(ev)

    def _open_camera_finder(self) -> None:
        """ライブファインダー（camera_live）を起動し、未対応環境のみ静止画撮影へフォールバックする。"""
        with self._state_lock:
            if not self.state.camera_available:
                self.state.status_notice = tr(self.config.ui_language, "camera_unavailable")
                self.request_redraw()
                return
            self.state.view_mode = "camera_live"
            self.state.live_frame_bytes = None
            self.state.status_notice = ""
        self.request_redraw()

        last_frame_at = 0.0

        def on_frame(jpeg_bytes: bytes) -> None:
            nonlocal last_frame_at
            now = time.monotonic()
            # 描画負荷を抑えるため最大約 8fps でフレーム更新する
            if now - last_frame_at < 0.12:
                return
            last_frame_at = now
            with self._state_lock:
                if self.state.view_mode != "camera_live":
                    return
                self.state.live_frame_bytes = jpeg_bytes
            self.request_redraw()

        if not self.camera.start_live_stream(on_frame, fps=6):
            # ライブストリーム非対応環境（fswebcam のみ等）は従来の静止画撮影へフォールバック
            self._capture_photo_async()

    def _handle_camera_live_key(self, ev: KeyEvent) -> None:
        """ライブファインダー画面でのシャッター・キャンセル操作を処理する。"""
        if ev.kind == "esc":
            self.camera.stop_live_stream()
            with self._state_lock:
                self.state.live_frame_bytes = None
                self.state.view_mode = "chat"
                self.state.status_notice = tr(self.config.ui_language, "cancelled")
            self.request_redraw()
            return

        if ev.kind == "enter" or (ev.kind == "char" and ev.text == " "):
            with self._state_lock:
                frame = self.state.live_frame_bytes
            if frame:
                self.camera.stop_live_stream()
                try:
                    res = self.camera.save_frame_as_photo(frame)
                    with self._state_lock:
                        self._pending_photo_bytes = res.jpeg_bytes
                        self.state.photo_path = str(res.photo_path)
                        self.state.live_frame_bytes = None
                        self.state.photo_capturing = False
                        self.state.view_mode = "camera_preview"
                        self.state.status_notice = ""
                    print(
                        f"[cpz] ファインダーから写真確定: bytes={len(res.jpeg_bytes)} path={res.photo_path}",
                        file=sys.stderr,
                        flush=True,
                    )
                    self.request_redraw()
                    return
                except Exception as exc:
                    print(f"[cpz] ライブフレーム保存失敗、静止画撮影へフォールバック: {exc}", file=sys.stderr, flush=True)
            self._capture_photo_async()

    def _capture_photo_async(self) -> None:
        """カメラで写真を 1 枚撮影し、プレビュー画面へ遷移する。"""
        with self._state_lock:
            if not self.state.camera_available:
                self.state.status_notice = tr(self.config.ui_language, "camera_unavailable")
                self.request_redraw()
                return
            if self.state.photo_capturing:
                return
            self.state.photo_capturing = True
            self.state.view_mode = "camera_preview"
            self.state.status_notice = ""
        self.request_redraw()

        def worker() -> None:
            try:
                res = self.camera.capture()
                with self._state_lock:
                    self._pending_photo_bytes = res.jpeg_bytes
                    self.state.photo_path = str(res.photo_path)
                    self.state.photo_capturing = False
                    self.state.status_notice = ""
                print(
                    f"[cpz] 写真撮影完了: backend={res.backend} bytes={len(res.jpeg_bytes)} path={res.photo_path}",
                    file=sys.stderr,
                    flush=True,
                )
            except Exception as exc:
                print(f"[cpz] 写真撮影エラー: {exc}", file=sys.stderr, flush=True)
                with self._state_lock:
                    self._pending_photo_bytes = None
                    self.state.photo_path = ""
                    self.state.photo_capturing = False
                    self.state.view_mode = "chat"
                    self.state.status_notice = tr(self.config.ui_language, "camera_error", err=exc)
            self._touch_activity()
            self.request_redraw()

        threading.Thread(target=worker, daemon=True).start()

    def _cancel_camera_preview(self) -> None:
        """撮影プレビューを破棄してチャット画面へ戻る。"""
        with self._state_lock:
            old_path = self.state.photo_path
            self._pending_photo_bytes = None
            self.state.photo_path = ""
            self.state.photo_capturing = False
            self.state.view_mode = "chat"
            self.state.status_notice = tr(self.config.ui_language, "cancelled")
        cleanup_photo(old_path)
        self.request_redraw()

    def _handle_camera_preview_key(self, ev: KeyEvent) -> None:
        """写真プレビュー＆コメント入力画面でのキー操作を処理する。"""
        if ev.kind == "esc":
            self._cancel_camera_preview()
            return

        if ev.kind == "take_photo":
            self._open_camera_finder()
            return

        if ev.kind == "rec_start":
            self._start_recording()
            return
        if ev.kind == "rec_stop":
            self._stop_recording_and_transcribe()
            return
        if ev.kind == "toggle_rec":
            self._toggle_recording()
            return

        if ev.kind == "toggle_ime":
            if self.config.ui_language != "ja":
                return
            with self._state_lock:
                flushed = self._romaji.flush()
                if flushed:
                    if self.state.ime_mode == "kata":
                        flushed = hiragana_to_katakana(flushed)
                    self.state.input_text += flushed
                self.state.ime_pending = ""
                cur_idx = IME_MODE_CYCLE.index(self.state.ime_mode) if self.state.ime_mode in IME_MODE_CYCLE else 0
                self.state.ime_mode = IME_MODE_CYCLE[(cur_idx + 1) % len(IME_MODE_CYCLE)]
                new_mode = self.state.ime_mode
            save_ime_mode(new_mode)
            self.request_redraw()
            return

        if ev.kind == "backspace":
            with self._state_lock:
                if self.state.ime_mode in ("jp", "kata") and self._romaji.backspace():
                    self.state.ime_pending = self._romaji.pending
                else:
                    self.state.input_text = self.state.input_text[:-1]
            self.request_redraw()
            return

        if ev.kind == "char":
            with self._state_lock:
                # 入力欄が空のときに R を押すと撮り直し
                if not self.state.input_text and not self.state.ime_pending and ev.text.lower() == "r":
                    do_retake = True
                else:
                    do_retake = False
                    if self.state.ime_mode in ("jp", "kata"):
                        committed = self._romaji.feed(ev.text)
                        if committed:
                            if self.state.ime_mode == "kata":
                                committed = hiragana_to_katakana(committed)
                            self.state.input_text += committed
                        self.state.ime_pending = self._romaji.pending
                    else:
                        self.state.input_text += ev.text
            if do_retake:
                self._open_camera_finder()
            else:
                self.request_redraw()
            return

        if ev.kind == "enter":
            with self._state_lock:
                if self.state.photo_capturing or self._sending:
                    return
                flushed = self._romaji.flush()
                if flushed:
                    if self.state.ime_mode == "kata":
                        flushed = hiragana_to_katakana(flushed)
                    self.state.input_text += flushed
                self.state.ime_pending = ""
                comment = self.state.input_text.strip() or tr(self.config.ui_language, "camera_default_prompt")
                photo_bytes = self._pending_photo_bytes
                old_path = self.state.photo_path
                self.state.input_text = ""
                self._pending_photo_bytes = None
                self.state.photo_path = ""
                self.state.view_mode = "chat"
            cleanup_photo(old_path)
            if photo_bytes:
                self._send_input_async(comment, image_bytes=photo_bytes, image_mime="image/jpeg")
            else:
                self.request_redraw()

    def _handle_chat_key(self, ev: KeyEvent) -> None:
        """チャット画面でのキー入力を処理する。"""
        if ev.kind == "tab":
            with self._state_lock:
                self.state.view_mode = "sessions"
                self.state.selected_session_index = 0
            self.request_redraw()
            threading.Thread(target=self._refresh_sessions, kwargs={"auto_select": False}, daemon=True).start()
            return

        if ev.kind == "ctrl_r":
            self._poll_failures = 0
            threading.Thread(target=self._refresh_current_session, kwargs={"silent": False}, daemon=True).start()
            return

        if ev.kind == "take_photo":
            self._open_camera_finder()
            return

        if ev.kind == "up":
            with self._state_lock:
                self.state.scroll_offset += 2
            self.request_redraw()
            return

        if ev.kind == "down":
            with self._state_lock:
                self.state.scroll_offset = max(0, self.state.scroll_offset - 2)
            self.request_redraw()
            return

        if ev.kind == "rec_start":
            self._start_recording()
            return

        if ev.kind == "rec_stop":
            self._stop_recording_and_transcribe()
            return

        if ev.kind == "toggle_rec":
            self._toggle_recording()
            return

        if ev.kind == "toggle_ime":
            # キーボード入力切替（[A]->[あ]->[ア]）は日本語 UI 時のみ有効にする
            if self.config.ui_language != "ja":
                return
            with self._state_lock:
                flushed = self._romaji.flush()
                if flushed:
                    if self.state.ime_mode == "kata":
                        flushed = hiragana_to_katakana(flushed)
                    self.state.input_text += flushed
                self.state.ime_pending = ""
                cur_idx = IME_MODE_CYCLE.index(self.state.ime_mode) if self.state.ime_mode in IME_MODE_CYCLE else 0
                self.state.ime_mode = IME_MODE_CYCLE[(cur_idx + 1) % len(IME_MODE_CYCLE)]
                new_mode = self.state.ime_mode
            save_ime_mode(new_mode)
            self.request_redraw()
            return

        if ev.kind == "backspace":
            with self._state_lock:
                if self.state.ime_mode in ("jp", "kata") and self._romaji.backspace():
                    self.state.ime_pending = self._romaji.pending
                else:
                    self.state.input_text = self.state.input_text[:-1]
            self.request_redraw()
            return

        if ev.kind == "char":
            lower_ch = ev.text.lower()
            with self._state_lock:
                # 入力欄が空のときは F / X キーでもチャット履歴を上下スクロールできるようにする
                if not self.state.input_text and not self.state.ime_pending and lower_ch in ("f", "x"):
                    if lower_ch == "f":
                        self.state.scroll_offset += 2
                    else:
                        self.state.scroll_offset = max(0, self.state.scroll_offset - 2)
                    self.request_redraw()
                    return
                if self.state.ime_mode in ("jp", "kata"):
                    committed = self._romaji.feed(ev.text)
                    if committed:
                        if self.state.ime_mode == "kata":
                            committed = hiragana_to_katakana(committed)
                        self.state.input_text += committed
                    self.state.ime_pending = self._romaji.pending
                else:
                    self.state.input_text += ev.text
            self.request_redraw()
            return

        if ev.kind == "enter":
            with self._state_lock:
                flushed = self._romaji.flush()
                if flushed:
                    if self.state.ime_mode == "kata":
                        flushed = hiragana_to_katakana(flushed)
                    self.state.input_text += flushed
                self.state.ime_pending = ""
                text = self.state.input_text.strip()
                if not text or self._sending:
                    return
                self.state.input_text = ""
            self._send_input_async(text)

    def _handle_sessions_key(self, ev: KeyEvent) -> None:
        """セッション一覧画面でのキー入力を処理する。"""
        if ev.kind in ("esc", "tab"):
            with self._state_lock:
                self.state.view_mode = "chat"
            self.request_redraw()
            return

        if ev.kind == "ctrl_r" or (ev.kind == "char" and ev.text.lower() == "r"):
            threading.Thread(target=self._refresh_sessions, kwargs={"auto_select": False}, daemon=True).start()
            return

        if ev.kind == "up" or (ev.kind == "char" and ev.text.lower() == "f"):
            with self._state_lock:
                self.state.selected_session_index = max(0, self.state.selected_session_index - 1)
            self.request_redraw()
            return

        if ev.kind == "down" or (ev.kind == "char" and ev.text.lower() == "x"):
            with self._state_lock:
                fixed_count = 4 if self.state.camera_available else 3
                max_idx = len(self.state.sessions) + fixed_count - 1
                self.state.selected_session_index = min(max_idx, self.state.selected_session_index + 1)
            self.request_redraw()
            return

        if ev.kind == "enter":
            with self._state_lock:
                idx = self.state.selected_session_index
                sessions = list(self.state.sessions)
                has_cam = self.state.camera_available
            if idx == 0:
                threading.Thread(target=self._create_and_open_session, daemon=True).start()
            elif has_cam and idx == 1:
                self._open_camera_finder()
            else:
                settings_idx = 2 if has_cam else 1
                quit_idx = 3 if has_cam else 2
                sess_offset = 4 if has_cam else 3
                if idx == settings_idx:
                    self._open_settings_view()
                elif idx == quit_idx:
                    self.stop()
                elif sess_offset <= idx < sess_offset + len(sessions):
                    target_id = sessions[idx - sess_offset].session_id
                    threading.Thread(target=self._open_session, args=(target_id,), daemon=True).start()
            return

        if ev.kind == "backspace" or (ev.kind == "char" and ev.text.lower() == "d"):
            with self._state_lock:
                idx = self.state.selected_session_index
                sessions = list(self.state.sessions)
                sess_offset = 4 if self.state.camera_available else 3
            if sess_offset <= idx < sess_offset + len(sessions):
                target = sessions[idx - sess_offset]
                threading.Thread(
                    target=self._close_session_async,
                    args=(target.session_id, target.title),
                    daemon=True,
                ).start()

    def _close_session_async(self, session_id: str, title: str) -> None:
        """選択中セッションをクローズして一覧から除外する。"""
        try:
            self.client.close_session(session_id)
            next_session_id = ""
            with self._state_lock:
                self.state.sessions = [s for s in self.state.sessions if s.session_id != session_id]
                max_idx = len(self.state.sessions) + 2
                self.state.selected_session_index = min(self.state.selected_session_index, max_idx)
                if self.state.current_session_id == session_id:
                    if self.state.sessions:
                        next_session_id = self.state.sessions[0].session_id
                    else:
                        self.state.current_session_id = ""
                        self.state.current_session_title = "xangi"
                        self.state.messages = []
                self.state.status_notice = tr(self.config.ui_language, "session_closed", title=title)
            self.request_redraw()
            if next_session_id:
                self._open_session(next_session_id)
        except Exception as exc:
            with self._state_lock:
                self.state.status_notice = tr(self.config.ui_language, "close_error", err=exc)
            self.request_redraw()

    def _build_settings_display_items(self) -> list[tuple[str, str, bool]]:
        """現在の設定から画面表示用リストを生成する（秘密項目は必ずマスク）。"""
        lang = self.config.ui_language
        raw_values = {
            "CPZ_UI_LANG": self.config.ui_language,
            "XANGI_BASE_URL": self.config.xangi_base_url,
            "XANGI_TOKEN": self.config.xangi_token,
            "CPZ_STT_PROVIDER": self.config.stt_provider,
            "CPZ_STT_AUTO_SEND": "on" if self.config.stt_auto_send else "off",
            "GROQ_API_KEY": self.config.groq_api_key,
            "GEMINI_API_KEY": self.config.gemini_api_key,
            "OPENAI_API_KEY": self.config.openai_api_key,
            "CPZ_FONT_SIZE": str(self.config.font_size),
        }
        items: list[tuple[str, str, bool]] = []
        for label, env_key, is_secret, _choices in SETTINGS_SPEC:
            val = raw_values.get(env_key, "")
            shown = mask_secret(val, lang=lang) if is_secret else (val or tr(lang, "not_set"))
            items.append((label, shown, is_secret))
        return items

    def _open_settings_view(self) -> None:
        """設定画面を開く。"""
        with self._state_lock:
            self.state.view_mode = "settings"
            self.state.selected_setting_index = 0
            self.state.editing_setting = False
            self.state.editing_setting_value = ""
            self.state.settings_items = self._build_settings_display_items()
            self.state.status_notice = ""
        self.request_redraw()

    def _apply_setting_update(self, env_key: str, new_value: str) -> None:
        """設定値を .env へ保存し、実行中のクライアント・STT・UI へ即時反映する。"""
        updates = {env_key: new_value.strip()}
        if env_key == "CPZ_UI_LANG":
            # UI 言語の切替時は音声認識の言語コードも自動で同期する
            updates["CPZ_STT_LANG"] = new_value.strip()
        update_env_file(self.config.env_path, updates)
        self.config = AppConfig.from_env(str(self.config.env_path))

        # モック以外の実クライアント・STT エンジン・レンダラを再構築して即時反映
        if not isinstance(self.client, MockXangiClient):
            self.client = XangiClient(
                base_url=self.config.xangi_base_url,
                token=self.config.xangi_token,
                source_name=self.config.source_name,
                inbox_path=self.config.xangi_inbox_path,
                device_id=self.config.device_id,
                ssh_user=self.config.ssh_user,
            )
        self.stt_engine = build_stt_engine(
            provider=self.config.stt_provider,
            groq_api_key=self.config.groq_api_key,
            groq_model=self.config.groq_model,
            gemini_api_key=self.config.gemini_api_key,
            gemini_model=self.config.gemini_model,
            openai_api_key=self.config.openai_api_key,
            openai_model=self.config.openai_model,
            language=self.config.stt_language,
            timeout_sec=self.config.stt_timeout_sec,
        )
        self.renderer = CardputerUiRenderer(
            width=self.config.screen_width,
            height=self.config.screen_height,
            font_path=self.config.font_path,
            font_size=self.config.font_size,
        )
        with self._state_lock:
            self.state.ui_language = self.config.ui_language
            if self.config.ui_language != "ja":
                self._romaji.clear()
                self.state.ime_pending = ""
                self.state.ime_mode = "en"
            self.state.settings_items = self._build_settings_display_items()
            self.state.status_notice = tr(self.config.ui_language, "saved", key=env_key)
        self.request_redraw()

        if env_key in ("XANGI_BASE_URL", "XANGI_TOKEN"):
            threading.Thread(target=self._refresh_sessions, kwargs={"auto_select": False}, daemon=True).start()

    def _handle_settings_key(self, ev: KeyEvent) -> None:
        """設定画面でのキー入力を処理する。"""
        with self._state_lock:
            is_editing = self.state.editing_setting
            sel_idx = self.state.selected_setting_index

        if is_editing:
            if ev.kind == "esc":
                with self._state_lock:
                    self.state.editing_setting = False
                    self.state.editing_setting_value = ""
                    self.state.status_notice = tr(self.config.ui_language, "cancelled")
                self.request_redraw()
                return
            if ev.kind == "backspace":
                with self._state_lock:
                    self.state.editing_setting_value = self.state.editing_setting_value[:-1]
                self.request_redraw()
                return
            if ev.kind == "char":
                with self._state_lock:
                    self.state.editing_setting_value += ev.text
                self.request_redraw()
                return
            if ev.kind == "enter":
                label, env_key, is_secret, _choices = SETTINGS_SPEC[sel_idx]
                with self._state_lock:
                    new_val = self.state.editing_setting_value.strip()
                    self.state.editing_setting = False
                    self.state.editing_setting_value = ""
                # 秘密項目を空で確定した場合は既存値を消さずキャンセル扱いにする（誤削除防止）
                if is_secret and not new_val:
                    with self._state_lock:
                        self.state.status_notice = tr(self.config.ui_language, "unchanged", label=label)
                    self.request_redraw()
                    return
                self._apply_setting_update(env_key, new_val)
            return

        if ev.kind in ("esc", "tab"):
            with self._state_lock:
                self.state.view_mode = "chat"
                self.state.status_notice = ""
            self.request_redraw()
            return

        if ev.kind == "up" or (ev.kind == "char" and ev.text.lower() == "f"):
            with self._state_lock:
                self.state.selected_setting_index = max(0, self.state.selected_setting_index - 1)
            self.request_redraw()
            return

        if ev.kind == "down" or (ev.kind == "char" and ev.text.lower() == "x"):
            with self._state_lock:
                self.state.selected_setting_index = min(
                    len(SETTINGS_SPEC) - 1,
                    self.state.selected_setting_index + 1,
                )
            self.request_redraw()
            return

        if ev.kind == "enter":
            label, env_key, is_secret, choices = SETTINGS_SPEC[sel_idx]
            if choices is not None:
                # 選択肢項目は Enter ごとに次の選択肢へ切り替え＆即時保存
                current_map = {
                    "CPZ_UI_LANG": self.config.ui_language,
                    "CPZ_STT_PROVIDER": self.config.stt_provider,
                    "CPZ_STT_AUTO_SEND": "on" if self.config.stt_auto_send else "off",
                    "CPZ_FONT_SIZE": str(self.config.font_size),
                }
                cur = current_map.get(env_key, choices[0])
                next_idx = (choices.index(cur) + 1) % len(choices) if cur in choices else 0
                self._apply_setting_update(env_key, choices[next_idx])
                return

            # テキスト編集モードへ入る（秘密項目は既存値を画面に出さず空欄から新規入力）
            initial_val = "" if is_secret else (self.config.xangi_base_url if env_key == "XANGI_BASE_URL" else "")
            with self._state_lock:
                self.state.editing_setting = True
                self.state.editing_setting_label = label
                self.state.editing_setting_value = initial_val
                self.state.editing_setting_secret = is_secret
                self.state.status_notice = ""
            self.request_redraw()


def parse_args() -> argparse.Namespace:
    """コマンドライン引数を解析する。"""
    parser = argparse.ArgumentParser(description="CardputerZero 向け xangi 常駐クライアント")
    parser.add_argument("--env", default=None, help="読み込む .env ファイルのパス")
    parser.add_argument(
        "--preview",
        action="store_true",
        help="実機フレームバッファではなくデスクトッププレビューウィンドウで起動する",
    )
    parser.add_argument("--scale", type=int, default=2, help="プレビューウィンドウの拡大倍率（既定: 2）")
    parser.add_argument("--mock", action="store_true", help="xangi へ接続せずモックデータで動作確認する")
    parser.add_argument("--debug", action="store_true", help="キー入力や通信の詳細ログを標準エラー出力へ表示する")
    parser.add_argument("--no-grab", action="store_true", help="evdev デバイスの排他取得 (grab) を無効にする")
    return parser.parse_args()


def main() -> int:
    """CLI エントリーポイント。"""
    args = parse_args()
    config = AppConfig.from_env(args.env)
    event_queue: "queue.Queue[KeyEvent]" = queue.Queue()

    client: XangiClient = (
        MockXangiClient()
        if args.mock
        else XangiClient(
            base_url=config.xangi_base_url,
            token=config.xangi_token,
            source_name=config.source_name,
            inbox_path=config.xangi_inbox_path,
            device_id=config.device_id,
            ssh_user=config.ssh_user,
        )
    )

    keyboard_reader: EvdevKeyboardReader | None = None
    if args.preview:
        display: DisplayBackend = PreviewDisplay(
            event_queue=event_queue,
            width=config.screen_width,
            height=config.screen_height,
            scale=args.scale,
        )
    else:
        display = FramebufferDisplay(
            device_path=config.fb_device,
            width=config.screen_width,
            height=config.screen_height,
        )
        keyboard_reader = EvdevKeyboardReader(
            event_queue=event_queue,
            device_path=config.input_device,
            grab=not args.no_grab,
            debug=args.debug,
        )

    recorder: AudioRecorder = (
        MockAudioRecorder()
        if args.mock
        else AudioRecorder(device=config.audio_device, sample_rate=config.audio_rate)
    )
    camera: CameraController = (
        MockCameraController(available=True)
        if args.mock
        else CameraController(
            mode=config.camera_enabled,
            width=config.camera_width,
            height=config.camera_height,
            quality=config.camera_quality,
            rotation=config.camera_rotation,
        )
    )

    app = CardputerXangiApp(
        config=config,
        client=client,
        display=display,
        event_queue=event_queue,
        keyboard_reader=keyboard_reader,
        recorder=recorder,
        camera=camera,
    )

    def _handle_signal(_signum: int, _frame: object) -> None:
        app.stop()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    app.run()
    # バックグラウンドの通信スレッド終了待ちでハングしないよう確実に終了する
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
