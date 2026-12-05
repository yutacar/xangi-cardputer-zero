"""xangi Web API クライアントモジュール（Python 標準ライブラリのみ使用）。"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class SessionSummary:
    """セッション一覧に表示する要約情報。"""

    session_id: str
    title: str
    platform: str
    updated_at: str = ""
    message_count: int = 0
    is_active: bool = False


@dataclass
class ChatMessage:
    """チャット画面に表示する1件のメッセージ。"""

    message_id: str
    role: str
    content: str
    created_at: str = ""


@dataclass
class SessionDetail:
    """選択中セッションの詳細とメッセージ一覧。"""

    session_id: str
    title: str
    platform: str
    messages: list[ChatMessage] = field(default_factory=list)


def clean_markdown_text(text: str, max_chars: int = 4000, collapse_newlines: bool = False) -> str:
    """320x170 の小型液晶向けに Markdown 装飾や制御ヘッダを整形する。"""
    if not text:
        return ""
    cleaned = text
    # コードブロック記号・インラインコードを除去
    cleaned = re.sub(r"```[\w-]*\n?", "", cleaned)
    cleaned = cleaned.replace("`", "")
    # 見出し・引用・リスト記号を簡略化
    cleaned = re.sub(r"^\s{0,3}#{1,6}\s*", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^\s{0,3}>\s?", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^\s{0,3}[-*+]\s+", "・", cleaned, flags=re.MULTILINE)
    # 強調記号を除去
    cleaned = re.sub(r"\*\*(.+?)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"__(.+?)__", r"\1", cleaned)
    cleaned = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"\1", cleaned)
    # 画像記法を削除し、リンクはラベルのみ残す
    cleaned = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", cleaned)

    if collapse_newlines:
        cleaned = re.sub(r"\n{2,}", " / ", cleaned)
        cleaned = cleaned.replace("\n", " ")
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
    else:
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    if len(cleaned) > max_chars:
        cleaned = cleaned[: max_chars - 1].rstrip() + "…"
    return cleaned


def _extract_readable_text(value: object) -> str:
    """dict / list / JSON文字列から人間が読む本文テキストのみを抽出する。"""
    if value is None:
        return ""
    if isinstance(value, str):
        stripped = value.strip()
        # JSON 文字列がそのまま入っている場合はパースして本文を取り出す
        if (stripped.startswith("{") and stripped.endswith("}")) or (
            stripped.startswith("[") and stripped.endswith("]")
        ):
            try:
                parsed = json.loads(stripped)
                extracted = _extract_readable_text(parsed)
                if extracted:
                    return extracted
            except (ValueError, json.JSONDecodeError):
                pass
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, dict):
                item_type = str(item.get("type") or "")
                # ツール呼び出しや内部メタデータの生 JSON は画面に出さない
                if item_type in ("tool_use", "tool_result", "thinking", "reasoning"):
                    continue
            text = _extract_readable_text(item).strip()
            if text:
                parts.append(text)
        return "\n".join(parts)
    if isinstance(value, dict):
        item_type = str(value.get("type") or "")
        if item_type in ("tool_use", "tool_result", "thinking", "reasoning"):
            return ""
        for key in ("text", "result", "response", "message", "content"):
            if key in value:
                extracted = _extract_readable_text(value.get(key)).strip()
                if extracted:
                    return extracted
        return ""
    return str(value)


def clean_session_message_content(content: object, max_chars: int = 4000) -> str:
    """xangi セッション本文からシステム付加ヘッダや生 JSON を取り除き表示用文字列を返す。"""
    raw_text = _extract_readable_text(content)
    # xangi の USER PROMPT HOOK CONTEXT（xangi-search-preflight 等）の自動注入ブロックを除去
    raw_text = re.sub(
        r"\[USER PROMPT HOOK CONTEXT:[^\]]*\].*?\[END USER PROMPT HOOK CONTEXT:[^\]]*\]",
        "",
        raw_text,
        flags=re.DOTALL,
    )
    # 閉じタグが切れている場合も開始行以降を除去
    raw_text = re.sub(
        r"\[USER PROMPT HOOK CONTEXT:[^\]]*\].*$",
        "",
        raw_text,
        flags=re.DOTALL,
    )
    # XML タグ形式のシステムプロンプト／コンテキスト注入ブロックを除去
    raw_text = re.sub(
        r"<(system-reminder|system_instruction|context|metadata|tool_call|tool_response|xangi_search_preflight)[^>]*>.*?</\1>",
        "",
        raw_text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    filtered_lines: list[str] = []
    skip_rest = False
    ignored_prefixes = (
        "[runtime]",
        "[プラットフォーム:",
        "[応答ガイド:",
        "[チャンネル:",
        "[発言者:",
        "[現在時刻:",
        "[添付ファイル]",
        "[system]",
        "[System]",
    )
    for line in raw_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[チャンネルルール"):
            skip_rest = True
        if skip_rest:
            continue
        if stripped.startswith(ignored_prefixes):
            continue
        filtered_lines.append(line)
    return clean_markdown_text("\n".join(filtered_lines), max_chars=max_chars, collapse_newlines=False)


class XangiClient:
    """母艦上の xangi Web API と通信するクライアント。"""

    def __init__(
        self,
        base_url: str,
        token: str = "",
        source_name: str = "cardputer-zero",
        inbox_path: str = "/api/cardputer/inbox",
        device_id: str = "",
        ssh_user: str = "pi",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token.strip()
        self.source_name = source_name
        normalized_inbox = inbox_path.strip() or "/api/cardputer/inbox"
        self.inbox_path = normalized_inbox if normalized_inbox.startswith("/") else f"/{normalized_inbox}"
        self.device_id = device_id.strip()
        self.ssh_user = ssh_user.strip() or "pi"

    def _build_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        """認証および複数台識別ヘッダを付与した HTTP ヘッダ辞書を構築する。"""
        headers = dict(extra or {})
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.device_id:
            headers["X-CPZ-Device-Id"] = self.device_id
        if self.ssh_user:
            headers["X-CPZ-Device-User"] = self.ssh_user
        return headers

    def _request_json(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        timeout: float = 10.0,
    ) -> dict:
        """HTTP リクエストを送信して JSON レスポンスを返す。"""
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = self._build_headers({"Content-Type": "application/json"})

        url = f"{self.base_url}{path}"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:200]
            raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"接続失敗: {exc.reason}") from exc

        return json.loads(raw) if raw else {}

    def list_sessions(
        self,
        limit: int = 15,
        platforms: tuple[str, ...] = ("web", "discord", "slack"),
        title_prefix: str = "",
    ) -> list[SessionSummary]:
        """xangi のセッション一覧を取得する（必要に応じてプラットフォーム・タイトル接頭辞で絞り込む）。"""
        data = self._request_json("GET", "/api/sessions", None, timeout=6.0)
        raw_sessions = data.get("sessions", []) if isinstance(data, dict) else []
        results: list[SessionSummary] = []
        prefix_lower = title_prefix.strip().lower()

        for item in raw_sessions:
            if not isinstance(item, dict):
                continue
            # クローズ済み・アーカイブ済みセッションは一覧へ表示しない
            status_val = str(item.get("status") or item.get("lifecycle") or item.get("state") or "").strip().lower()
            if (
                item.get("closed") is True
                or item.get("isClosed") is True
                or bool(item.get("closedAt"))
                or status_val in ("closed", "archived")
            ):
                continue
            platform = str(item.get("platform") or "")
            if platform not in platforms:
                continue
            session_id = str(item.get("id") or "").strip()
            if not session_id:
                continue
            title = clean_markdown_text(str(item.get("title") or session_id), max_chars=40, collapse_newlines=True)
            if prefix_lower and not title.lower().startswith(prefix_lower):
                continue
            results.append(
                SessionSummary(
                    session_id=session_id,
                    title=title or session_id,
                    platform=platform,
                    updated_at=str(item.get("updatedAt") or ""),
                    message_count=int(item.get("messageCount") or 0),
                    is_active=item.get("isActive") is True,
                )
            )

        # 更新日時とアクティブ状態を優先して並び替える
        results.sort(
            key=lambda s: (
                s.updated_at,
                1 if s.is_active else 0,
                2 if s.platform in ("discord", "slack") else 1,
            ),
            reverse=True,
        )
        return results[: max(1, limit)]

    def get_session_detail(self, session_id: str, limit: int = 30) -> SessionDetail:
        """指定セッションの会話履歴を取得する（ブリッジ経由時は母艦側で軽量化）。"""
        quoted_id = urllib.parse.quote(session_id, safe="")
        safe_limit = max(1, int(limit))
        data = self._request_json(
            "GET",
            f"/api/sessions/{quoted_id}?compact=1&limit={safe_limit}",
            None,
            timeout=15.0,
        )
        raw_messages = data.get("messages", []) if isinstance(data, dict) else []

        # メッセージ数が数百件あるセッションで CPU 負荷を抑えるため、末尾から必要件数のみ整形する
        messages: list[ChatMessage] = []
        for msg in reversed(raw_messages):
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "")
            if role not in ("user", "assistant"):
                continue
            content = clean_session_message_content(msg.get("content"), max_chars=2000)
            if not content:
                continue
            messages.append(
                ChatMessage(
                    message_id=str(msg.get("id") or ""),
                    role=role,
                    content=content,
                    created_at=str(msg.get("createdAt") or ""),
                )
            )
            if len(messages) >= limit:
                break
        messages.reverse()

        title = clean_markdown_text(str(data.get("title") or session_id), max_chars=40, collapse_newlines=True)
        return SessionDetail(
            session_id=str(data.get("id") or session_id),
            title=title or session_id,
            platform=str(data.get("platform") or "web"),
            messages=messages,
        )

    def create_web_session(self, title: str = "CardputerZero") -> SessionDetail:
        """新しい Web セッションを作成してタイトルを設定する。"""
        created = self._request_json("POST", "/api/sessions", {}, timeout=8.0)
        session_id = str(created.get("sessionId") or created.get("id") or "").strip()
        if not session_id:
            raise RuntimeError("sessionId が返却されませんでした")
        quoted_id = urllib.parse.quote(session_id, safe="")
        self._request_json("PATCH", f"/api/sessions/{quoted_id}", {"title": title}, timeout=8.0)
        return SessionDetail(session_id=session_id, title=title, platform="web", messages=[])

    def close_session(self, session_id: str) -> dict:
        """指定セッションをクローズする（xangi 公式の close-waiting API を使用）。"""
        sid = session_id.strip()
        if not sid:
            raise ValueError("session_id が空です")
        try:
            return self._request_json("POST", "/api/sessions/close-waiting", {"ids": [sid]}, timeout=8.0)
        except RuntimeError as exc:
            if "HTTP 404:" in str(exc):
                quoted_id = urllib.parse.quote(sid, safe="")
                return self._request_json("DELETE", f"/api/sessions/{quoted_id}", None, timeout=8.0)
            raise

    def send_message(
        self,
        session_id: str,
        platform: str,
        text: str,
        image_bytes: bytes | None = None,
        image_mime: str = "image/jpeg",
    ) -> dict:
        """セッション種別（web / discord）に応じてメッセージ（任意で画像添付）を送信する。"""
        cleaned_text = text.strip()
        if not cleaned_text:
            raise ValueError("送信テキストが空です")

        if platform == "web":
            payload: dict[str, object] = {
                "appSessionId": session_id,
                "source": self.source_name,
                "text": cleaned_text,
            }
            if image_bytes:
                payload["image"] = {
                    "mimeType": image_mime,
                    "dataBase64": base64.b64encode(image_bytes).decode("ascii"),
                }
            timeout_sec = 25.0 if image_bytes else 10.0
            try:
                return self._request_json(
                    "POST",
                    self.inbox_path,
                    payload,
                    timeout=timeout_sec,
                )
            except RuntimeError as exc:
                # 母艦側が専用エンドポイント未導入(404)の場合のみ既存 /api/terminal/inbox へフォールバックする
                if self.inbox_path != "/api/terminal/inbox" and "HTTP 404:" in str(exc):
                    return self._request_json(
                        "POST",
                        "/api/terminal/inbox",
                        payload,
                        timeout=timeout_sec,
                    )
                raise

        if platform == "discord":
            quoted_id = urllib.parse.quote(session_id, safe="")
            return self._request_json(
                "POST",
                f"/api/sessions/{quoted_id}/discord-continue",
                {"message": cleaned_text},
                timeout=120.0,
            )

        raise RuntimeError(f"{platform} セッションは読み取り専用です")

    def stream_turn_events(
        self,
        events_url: str,
        on_event: Callable[[dict], None],
        stop_event: threading.Event | None = None,
        timeout: float = 90.0,
    ) -> None:
        """xangi の SSE (/api/events/stream) を購読し、turn.complete / agent.error までコールバックへ渡す。"""
        url = events_url if events_url.startswith(("http://", "https://")) else f"{self.base_url}{events_url}"
        headers = self._build_headers({"Accept": "text/event-stream"})

        req = urllib.request.Request(url, method="GET", headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
                if stop_event is not None and stop_event.is_set():
                    break
                line = raw_line.decode("utf-8", "replace").strip()
                if not line or line.startswith(":") or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str:
                    continue
                try:
                    payload = json.loads(data_str)
                except (ValueError, json.JSONDecodeError):
                    continue
                if not isinstance(payload, dict):
                    continue
                on_event(payload)
                if payload.get("type") in ("turn.complete", "agent.error"):
                    break

    def transcribe_audio(self, pcm_bytes: bytes, stt_url: str = "") -> str:
        """16kHz mono s16le の生 PCM を母艦 Bridge (/stt) へ送り、文字起こしテキストを返す。"""
        if not pcm_bytes:
            return ""
        target_url = stt_url.strip() or f"{self.base_url}/stt"
        headers = {"Content-Type": "application/octet-stream"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        req = urllib.request.Request(target_url, data=pcm_bytes, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60.0) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:200]
            raise RuntimeError(f"STT HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"STT 接続失敗: {exc.reason}") from exc

        obj = json.loads(raw) if raw else {}
        if "error" in obj:
            raise RuntimeError(f"STT エラー: {obj['error']}")
        return str(obj.get("text") or "").strip()


class MockXangiClient(XangiClient):
    """オフライン動作確認・デスクトッププレビュー用のモッククライアント。"""

    def __init__(self) -> None:
        super().__init__(base_url="http://mock.local", token="", source_name="cardputer-zero")
        self._sessions: dict[str, SessionDetail] = {
            "cpz-demo-1": SessionDetail(
                session_id="cpz-demo-1",
                title="CardputerZero Demo",
                platform="web",
                messages=[
                    ChatMessage("m1", "assistant", "こんにちは！CardputerZero から xangi に接続されています。"),
                    ChatMessage("m2", "user", "今日の予定と進捗を教えて"),
                    ChatMessage(
                        "m3",
                        "assistant",
                        "・14:00 定例MTG\n・16:30 CardputerZero プロトタイプ確認\n他に確認したいことはありますか？",
                    ),
                ],
            ),
            "discord-general": SessionDetail(
                session_id="discord-general",
                title="#general (Discord)",
                platform="discord",
                messages=[
                    ChatMessage("d1", "user", "ビルド状況どう？"),
                    ChatMessage("d2", "assistant", "すべてのテストが通過しています！"),
                ],
            ),
        }

    def list_sessions(
        self,
        limit: int = 15,
        platforms: tuple[str, ...] = ("web", "discord", "slack"),
        title_prefix: str = "",
    ) -> list[SessionSummary]:
        """モックセッション一覧を返す。"""
        prefix_lower = title_prefix.strip().lower()
        results: list[SessionSummary] = []
        for detail in self._sessions.values():
            if detail.platform not in platforms:
                continue
            if prefix_lower and not detail.title.lower().startswith(prefix_lower):
                continue
            results.append(
                SessionSummary(
                    session_id=detail.session_id,
                    title=detail.title,
                    platform=detail.platform,
                    updated_at="2026-11-30T18:30:00Z",
                    message_count=len(detail.messages),
                    is_active=False,
                )
            )
        return results[:limit]

    def get_session_detail(self, session_id: str, limit: int = 30) -> SessionDetail:
        """モックセッション詳細を返す。"""
        detail = self._sessions[session_id]
        return SessionDetail(
            session_id=detail.session_id,
            title=detail.title,
            platform=detail.platform,
            messages=list(detail.messages[-limit:]),
        )

    def create_web_session(self, title: str = "CardputerZero") -> SessionDetail:
        """モック Web セッションを作成する。"""
        session_id = f"cpz-{int(time.time())}"
        detail = SessionDetail(session_id=session_id, title=title, platform="web", messages=[])
        self._sessions[session_id] = detail
        return detail

    def close_session(self, session_id: str) -> dict:
        """モックセッションをクローズ（削除）する。"""
        self._sessions.pop(session_id, None)
        return {"ok": True, "closed": [session_id]}

    def send_message(self, session_id: str, platform: str, text: str) -> dict:
        """モック応答を生成して履歴へ追加する。"""
        detail = self._sessions[session_id]
        now_id = str(int(time.time() * 1000))
        detail.messages.append(ChatMessage(f"u-{now_id}", "user", text))
        time.sleep(0.4)
        detail.messages.append(
            ChatMessage(f"a-{now_id}", "assistant", f"了解しました: 「{text}」を受信しました。")
        )
        return {"ok": True}

    def transcribe_audio(self, pcm_bytes: bytes, stt_url: str = "") -> str:
        """モック文字起こし結果を返す。"""
        time.sleep(0.3)
        return "音声入力のテストです"
