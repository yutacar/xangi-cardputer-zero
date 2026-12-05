"""CardputerZero 320x170 LCD 専用 UI レンダラ。"""

from __future__ import annotations

import io
import time
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .i18n import tr
from .xangi_client import ChatMessage, SessionSummary

# ダークテーマカラーパレット
COLOR_BG = (14, 17, 23)
COLOR_TOP_BAR = (24, 30, 42)
COLOR_INPUT_BG = (22, 27, 36)
COLOR_BORDER = (52, 63, 82)
COLOR_ACCENT = (74, 168, 255)
COLOR_TEXT = (232, 238, 248)
COLOR_TEXT_DIM = (140, 152, 172)
COLOR_USER = (118, 214, 160)
COLOR_ASSISTANT = (232, 238, 248)
COLOR_ONLINE = (72, 209, 132)
COLOR_BUSY = (246, 196, 79)
COLOR_ERROR = (244, 102, 102)
COLOR_SELECT_BG = (38, 60, 96)

# 日本語フォント候補（Raspberry Pi OS / Debian / macOS）
DEFAULT_FONT_CANDIDATES = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
    "/usr/share/fonts/truetype/vlgothic/VL-Gothic-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
)


@dataclass
class UiState:
    """UI 描画に必要なアプリケーション状態。"""

    view_mode: str = "chat"  # "chat" または "sessions"
    connection_status: str = "connecting"  # "online", "busy", "offline", "connecting"
    status_notice: str = ""
    sessions: list[SessionSummary] = field(default_factory=list)
    selected_session_index: int = 0
    current_session_id: str = ""
    current_session_title: str = "xangi"
    current_platform: str = "web"
    messages: list[ChatMessage] = field(default_factory=list)
    scroll_offset: int = 0  # 下端からのスクロール行数
    focus_latest_assistant_top: bool = False  # 新着 xangi 返答の書き出し行を画面上端へ合わせるフラグ
    input_text: str = ""
    ui_language: str = "en"  # "en" / "ja" / "zh"
    ime_mode: str = "en"  # "en" (A), "jp" (あ), "kata" (ア)（日本語時のみ切替可）
    ime_pending: str = ""  # 未確定ローマ字バッファ
    is_recording: bool = False
    rec_elapsed_sec: float = 0.0
    is_transcribing: bool = False
    transcribing_label: str = "STT"
    settings_items: list[tuple[str, str, bool]] = field(default_factory=list)
    selected_setting_index: int = 0
    editing_setting: bool = False
    editing_setting_label: str = ""
    editing_setting_value: str = ""
    editing_setting_secret: bool = False
    camera_available: bool = False
    photo_path: str = ""
    photo_capturing: bool = False
    live_frame_bytes: bytes | None = None


def resolve_font_path(preferred_path: str = "") -> str | None:
    """利用可能な日本語 TrueType フォントのパスを探す。"""
    if preferred_path and Path(preferred_path).is_file():
        return preferred_path
    for candidate in DEFAULT_FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def load_font(font_path: str | None, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """指定サイズのフォントを読み込む。"""
    if font_path:
        try:
            return ImageFont.truetype(font_path, size=size)
        except OSError:
            pass
    return ImageFont.load_default()


def wrap_text_by_width(
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    char_width_cache: dict[str, float] | None = None,
) -> list[str]:
    """文字幅キャッシュを用いて O(N) で日本語・英語混在テキストを折り返す。"""
    cache = char_width_cache if char_width_cache is not None else {}
    lines: list[str] = []
    for paragraph in (text or "").splitlines() or [""]:
        if not paragraph:
            lines.append("")
            continue
        current_chars: list[str] = []
        current_w = 0.0
        for ch in paragraph:
            ch_w = cache.get(ch)
            if ch_w is None:
                ch_w = float(font.getlength(ch))
                cache[ch] = ch_w
            if current_w + ch_w <= max_width or not current_chars:
                current_chars.append(ch)
                current_w += ch_w
            else:
                lines.append("".join(current_chars))
                current_chars = [ch]
                current_w = ch_w
        if current_chars:
            lines.append("".join(current_chars))
    return lines


def truncate_text(
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> str:
    """指定ピクセル幅に収まるよう末尾を省略記号でトリミングする。"""
    if font.getlength(text) <= max_width:
        return text
    ellipsis = "…"
    out = ""
    for ch in text:
        if font.getlength(out + ch + ellipsis) > max_width:
            break
        out += ch
    return out + ellipsis


class CardputerUiRenderer:
    """320x170 のフレーム画像を生成するレンダラ。"""

    def __init__(
        self,
        width: int = 320,
        height: int = 170,
        font_path: str = "",
        font_size: int = 12,
    ) -> None:
        self.width = width
        self.height = height
        self.body_font_size = max(10, min(22, font_size))
        self.small_font_size = max(10, self.body_font_size - 2)
        resolved = resolve_font_path(font_path)
        self.font_small = load_font(resolved, self.small_font_size)
        self.font_body = load_font(resolved, self.body_font_size)
        # テキスト折り返し結果のキャッシュ（全体 + メッセージ単位 + 文字幅）
        self._wrap_cache_key: tuple[object, ...] | None = None
        self._wrap_cache_rows: list[tuple[str, tuple[int, int, int]]] = []
        self._last_assistant_start_row: int | None = None
        self._msg_wrap_cache: dict[tuple[str, str, int], list[str]] = {}
        self._body_char_widths: dict[str, float] = {}
        self._small_char_widths: dict[str, float] = {}
        # カメラプレビュー縮小画像のキャッシュ（コメント入力時の再リサイズを回避）
        self._preview_cache_key: tuple[str, float, int, int] | None = None
        self._preview_cache_img: Image.Image | None = None
        # バッテリー残量キャッシュ（30秒ごとに更新）
        self._battery_cache_text: str = ""
        self._battery_cache_at: float = 0.0

    def _get_battery_text(self) -> str:
        """Linux の power_supply sysfs からバッテリー残量文字列を取得する（30秒キャッシュ）。"""
        now = time.monotonic()
        if now - self._battery_cache_at < 30.0:
            return self._battery_cache_text
        self._battery_cache_at = now

        ps_root = Path("/sys/class/power_supply")
        if ps_root.is_dir():
            for ps_dir in sorted(ps_root.iterdir()):
                cap_path = ps_dir / "capacity"
                if not cap_path.is_file():
                    continue
                try:
                    cap = int(cap_path.read_text(encoding="utf-8").strip())
                    status_path = ps_dir / "status"
                    charging = False
                    if status_path.is_file():
                        status = status_path.read_text(encoding="utf-8").strip().lower()
                        charging = status == "charging"
                    self._battery_cache_text = f"{cap}%+" if charging else f"{cap}%"
                    return self._battery_cache_text
                except (OSError, ValueError):
                    continue

        self._battery_cache_text = ""
        return ""

    def render(self, state: UiState) -> Image.Image:
        """現在の UiState から 320x170 の RGB 画像を生成する。"""
        image = Image.new("RGB", (self.width, self.height), COLOR_BG)
        draw = ImageDraw.Draw(image)

        self._draw_top_bar(draw, state)
        if state.view_mode == "sessions":
            self._draw_sessions_view(draw, state)
        elif state.view_mode == "settings":
            self._draw_settings_view(draw, state)
        elif state.view_mode == "camera_live":
            self._draw_camera_live_view(image, draw, state)
        elif state.view_mode == "camera_preview":
            self._draw_camera_preview_view(image, draw, state)
        else:
            self._draw_chat_view(draw, state)
        return image

    def _draw_top_bar(self, draw: ImageDraw.ImageDraw, state: UiState) -> None:
        """上部ステータスバー（高さ 20px）を描画する。"""
        bar_h = 20
        draw.rectangle((0, 0, self.width, bar_h), fill=COLOR_TOP_BAR)
        draw.line((0, bar_h, self.width, bar_h), fill=COLOR_BORDER, width=1)

        # 接続状態インジケータ丸印
        dot_color = {
            "online": COLOR_ONLINE,
            "busy": COLOR_BUSY,
            "offline": COLOR_ERROR,
        }.get(state.connection_status, COLOR_TEXT_DIM)
        draw.ellipse((6, 6, 13, 13), fill=dot_color)

        # 右端にバッテリー残量と現在時刻
        clock_text = time.strftime("%H:%M")
        battery_text = self._get_battery_text()
        right_text = f"{battery_text} {clock_text}" if battery_text else clock_text
        right_w = int(self.font_small.getlength(right_text))

        # タイトル（右側のステータス表示と重ならない幅に収める）
        if state.view_mode == "sessions":
            title_text = tr(state.ui_language, "sessions_title")
        elif state.view_mode == "settings":
            title_text = tr(state.ui_language, "settings_title")
        elif state.view_mode == "camera_live":
            title_text = tr(state.ui_language, "camera_live_title")
        elif state.view_mode == "camera_preview":
            title_text = tr(state.ui_language, "camera_preview_title")
        else:
            prefix = f"[{state.current_platform}] " if state.current_platform else ""
            title_text = f"{prefix}{state.current_session_title}"
        title_text = truncate_text(title_text, self.font_small, max(60, self.width - right_w - 30))
        draw.text((18, 4), title_text, fill=COLOR_TEXT, font=self.font_small)
        draw.text((self.width - right_w - 6, 4), right_text, fill=COLOR_TEXT_DIM, font=self.font_small)

    def _get_wrapped_rows(
        self,
        state: UiState,
        max_text_w: int,
    ) -> list[tuple[str, tuple[int, int, int]]]:
        """会話ログの折り返し結果をキャッシュ付きで返す。"""
        cache_key = (
            state.ui_language,
            state.current_session_id,
            state.status_notice,
            tuple((m.message_id, m.role, m.content) for m in state.messages),
            max_text_w,
        )
        if self._wrap_cache_key == cache_key:
            return self._wrap_cache_rows

        wrapped_rows: list[tuple[str, tuple[int, int, int]]] = []
        last_assistant_start: int | None = None
        for msg in state.messages:
            cleaned_content = (msg.content or "").rstrip()
            if not cleaned_content:
                continue
            if msg.role == "assistant":
                last_assistant_start = len(wrapped_rows)
            prefix = "You: " if msg.role == "user" else "xangi: "
            color = COLOR_USER if msg.role == "user" else COLOR_ASSISTANT
            msg_key = (msg.role, cleaned_content, max_text_w)
            lines = self._msg_wrap_cache.get(msg_key)
            if lines is None:
                lines = wrap_text_by_width(
                    prefix + cleaned_content,
                    self.font_body,
                    max_text_w,
                    self._body_char_widths,
                )
                while lines and not lines[-1].strip():
                    lines.pop()
                if len(self._msg_wrap_cache) >= 128:
                    self._msg_wrap_cache.clear()
                self._msg_wrap_cache[msg_key] = lines
            for line in lines:
                wrapped_rows.append((line, color))

        if state.status_notice:
            notice_lines = wrap_text_by_width(
                f"* {state.status_notice.rstrip()}",
                self.font_small,
                max_text_w,
                self._small_char_widths,
            )
            for line in notice_lines:
                wrapped_rows.append((line, COLOR_BUSY))

        # 表示末尾の余分な空行を削除する
        while wrapped_rows and not wrapped_rows[-1][0].strip():
            wrapped_rows.pop()

        if not wrapped_rows:
            wrapped_rows = [
                (tr(state.ui_language, "connected_hint"), COLOR_TEXT_DIM),
                (tr(state.ui_language, "shortcut_hint"), COLOR_TEXT_DIM),
            ]

        self._wrap_cache_key = cache_key
        self._wrap_cache_rows = wrapped_rows
        self._last_assistant_start_row = last_assistant_start
        return wrapped_rows

    def _draw_chat_view(self, draw: ImageDraw.ImageDraw, state: UiState) -> None:
        """チャット画面（会話ログ + 下部入力バー）を描画する。"""
        top_y = 22
        input_h = max(26, self.body_font_size + 12)
        input_top = self.height - input_h
        log_bottom = input_top - 2
        line_h = self.body_font_size + 4
        max_text_w = self.width - 12

        wrapped_rows = self._get_wrapped_rows(state, max_text_w)

        visible_lines = max(1, (log_bottom - top_y) // line_h)
        max_scroll = max(0, len(wrapped_rows) - visible_lines)

        # 新着 xangi 返答の書き出し行を画面上端へ自動フォーカスする
        if state.focus_latest_assistant_top:
            state.focus_latest_assistant_top = False
            if self._last_assistant_start_row is not None:
                # 書き出し行が先頭に来るように下端オフセットを算出（短い返答なら 0 = 全文表示）
                desired_end = self._last_assistant_start_row + visible_lines
                state.scroll_offset = max(0, min(max_scroll, len(wrapped_rows) - desired_end))

        clamped_scroll = max(0, min(state.scroll_offset, max_scroll))
        end_idx = len(wrapped_rows) - clamped_scroll
        start_idx = max(0, end_idx - visible_lines)

        y = top_y
        for text_line, color in wrapped_rows[start_idx:end_idx]:
            if text_line:
                draw.text((6, y), text_line, fill=color, font=self.font_body)
            y += line_h

        # スクロールバー表示（履歴が画面を超える場合）
        if len(wrapped_rows) > visible_lines:
            track_h = log_bottom - top_y
            thumb_h = max(12, int(track_h * (visible_lines / len(wrapped_rows))))
            ratio = 1.0 - (clamped_scroll / max_scroll) if max_scroll > 0 else 1.0
            thumb_y = top_y + int((track_h - thumb_h) * ratio)
            draw.rectangle((self.width - 3, thumb_y, self.width - 1, thumb_y + thumb_h), fill=COLOR_BORDER)

        # 下部入力バー（録音中・STT変換中は専用インジケータを表示）
        self._draw_input_bar(draw, state, input_top)

    def _draw_input_bar(self, draw: ImageDraw.ImageDraw, state: UiState, input_top: int) -> None:
        """下部入力バー（チャット画面・カメラプレビュー画面共通）を描画する。"""
        if state.is_recording:
            draw.rectangle((0, input_top, self.width, self.height), fill=(96, 22, 28))
            draw.line((0, input_top, self.width, input_top), fill=COLOR_ERROR, width=1)
            sec = int(state.rec_elapsed_sec)
            rec_label = tr(state.ui_language, "rec_hint", mm=sec // 60, ss=sec % 60)
            draw.text((8, input_top + 6), rec_label, fill=COLOR_TEXT, font=self.font_body)
            return

        draw.rectangle((0, input_top, self.width, self.height), fill=COLOR_INPUT_BG)
        draw.line((0, input_top, self.width, input_top), fill=COLOR_BORDER, width=1)

        if state.is_transcribing:
            label = truncate_text(
                tr(state.ui_language, "transcribing", label=state.transcribing_label),
                self.font_body,
                self.width - 16,
            )
            draw.text((8, input_top + 6), label, fill=COLOR_BUSY, font=self.font_body)
            return

        prompt_prefix = "> "
        composed = state.input_text + state.ime_pending
        display_input = prompt_prefix + composed + "_"
        # 入力が長くなった場合は末尾側が見えるようにトリミングする
        while self.font_body.getlength(display_input) > self.width - 54 and len(display_input) > 3:
            display_input = prompt_prefix + "…" + display_input[len(prompt_prefix) + 2 :]
        draw.text((6, input_top + 6), display_input, fill=COLOR_TEXT, font=self.font_body)

        # 右端に現在の入力モード表示（Alt / Ctrl+J で A -> あ -> ア 切替）
        mode_map = {
            "en": ("[A]", COLOR_ACCENT),
            "jp": ("[あ]", COLOR_USER),
            "kata": ("[ア]", COLOR_BUSY),
        }
        mode_badge, mode_color = mode_map.get(state.ime_mode, ("[A]", COLOR_ACCENT))
        badge_w = int(self.font_small.getlength(mode_badge))
        draw.text((self.width - badge_w - 5, input_top + 8), mode_badge, fill=mode_color, font=self.font_small)

    def _draw_sessions_view(self, draw: ImageDraw.ImageDraw, state: UiState) -> None:
        """セッション一覧画面を描画する。"""
        items: list[tuple[str, str]] = [("+ New Session", "new")]
        if state.camera_available:
            items.append((tr(state.ui_language, "menu_take_photo"), "take_photo"))
        items.extend([
            ("[Settings]", "settings"),
            ("[Quit -> Launcher]", "quit"),
        ])
        for s in state.sessions:
            badge = "*" if s.is_active else ""
            items.append((f"{s.title}{badge}", s.session_id))

        top_y = 24
        row_h = self.body_font_size + 9
        footer_top = self.height - 18
        visible_rows = max(1, (footer_top - top_y) // row_h)

        selected = max(0, min(state.selected_session_index, len(items) - 1))
        start_idx = max(0, selected - visible_rows + 1)
        end_idx = min(len(items), start_idx + visible_rows)

        y = top_y
        for idx in range(start_idx, end_idx):
            label, sid = items[idx]
            is_selected = idx == selected
            if is_selected:
                draw.rectangle((4, y, self.width - 4, y + row_h - 2), fill=COLOR_SELECT_BG)
            marker = "> " if is_selected else "  "
            is_current = sid == state.current_session_id and sid != "new"
            color = COLOR_USER if is_current else COLOR_TEXT
            line = truncate_text(marker + label, self.font_body, self.width - 14)
            draw.text((8, y + 3), line, fill=color, font=self.font_body)
            y += row_h

        # フッター操作ガイド
        draw.line((0, footer_top, self.width, footer_top), fill=COLOR_BORDER, width=1)
        draw.text(
            (6, footer_top + 4),
            truncate_text(tr(state.ui_language, "sessions_footer"), self.font_small, self.width - 12),
            fill=COLOR_TEXT_DIM,
            font=self.font_small,
        )

    def _draw_settings_view(self, draw: ImageDraw.ImageDraw, state: UiState) -> None:
        """接続情報・STT・APIキー設定画面を描画する（秘密項目は完全マスク）。"""
        items = state.settings_items
        top_y = 24
        row_h = self.body_font_size + 7
        input_h = max(28, self.body_font_size + 12) if state.editing_setting else 18
        footer_top = self.height - input_h
        visible_rows = max(1, (footer_top - top_y) // row_h)

        if items:
            selected = max(0, min(state.selected_setting_index, len(items) - 1))
            start_idx = max(0, selected - visible_rows + 1)
            end_idx = min(len(items), start_idx + visible_rows)

            y = top_y
            for idx in range(start_idx, end_idx):
                label, display_val, _is_secret = items[idx]
                is_selected = idx == selected
                if is_selected:
                    draw.rectangle((4, y, self.width - 4, y + row_h - 2), fill=COLOR_SELECT_BG)
                marker = "> " if is_selected else "  "
                row_text = truncate_text(f"{marker}{label}: {display_val}", self.font_body, self.width - 14)
                draw.text((6, y + 2), row_text, fill=COLOR_TEXT, font=self.font_body)
                y += row_h

        draw.rectangle((0, footer_top, self.width, self.height), fill=COLOR_INPUT_BG)
        draw.line((0, footer_top, self.width, footer_top), fill=COLOR_BORDER, width=1)

        if state.editing_setting:
            # APIキー等の秘密項目は入力中も * のみ表示して画面へ平文を出さない
            shown = ("*" * len(state.editing_setting_value)) if state.editing_setting_secret else state.editing_setting_value
            prompt = f"{state.editing_setting_label}: {shown}_"
            while self.font_body.getlength(prompt) > self.width - 12 and len(prompt) > 6:
                prompt = "…" + prompt[2:]
            draw.text((6, footer_top + 6), prompt, fill=COLOR_USER, font=self.font_body)
        else:
            notice = state.status_notice or tr(state.ui_language, "settings_footer")
            draw.text((6, footer_top + 4), truncate_text(notice, self.font_small, self.width - 12), fill=COLOR_TEXT_DIM, font=self.font_small)

    def _draw_camera_live_view(
        self,
        canvas: Image.Image,
        draw: ImageDraw.ImageDraw,
        state: UiState,
    ) -> None:
        """ライブファインダー（MJPEG リアルタイム映像）とシャッターガイドを描画する。"""
        top_y = 22
        footer_top = self.height - 20
        preview_h = max(32, footer_top - top_y - 2)
        preview_w = self.width - 8

        if state.live_frame_bytes:
            try:
                with Image.open(io.BytesIO(state.live_frame_bytes)) as raw_img:
                    raw_img.draft("RGB", (preview_w, preview_h))
                    thumb = raw_img.convert("RGB")
                    thumb.thumbnail((preview_w, preview_h))
                x0 = (self.width - thumb.width) // 2
                y0 = top_y + (preview_h - thumb.height) // 2
                canvas.paste(thumb, (x0, y0))
                draw.rectangle((x0, y0, x0 + thumb.width, y0 + thumb.height), outline=COLOR_ACCENT, width=1)
            except Exception:
                pass
        else:
            msg = tr(state.ui_language, "camera_starting")
            draw.text((12, top_y + preview_h // 2 - 6), msg, fill=COLOR_BUSY, font=self.font_body)

        draw.rectangle((0, footer_top, self.width, self.height), fill=COLOR_INPUT_BG)
        draw.line((0, footer_top, self.width, footer_top), fill=COLOR_BORDER, width=1)
        hint = state.status_notice or tr(state.ui_language, "camera_live_hint")
        draw.text(
            (6, footer_top + 4),
            truncate_text(hint, self.font_small, self.width - 12),
            fill=COLOR_TEXT,
            font=self.font_small,
        )

    def _draw_camera_preview_view(
        self,
        canvas: Image.Image,
        draw: ImageDraw.ImageDraw,
        state: UiState,
    ) -> None:
        """撮影した写真のプレビューとコメント入力バーを描画する。"""
        top_y = 22
        input_h = max(26, self.body_font_size + 12)
        input_top = self.height - input_h
        hint_h = 15
        preview_bottom = input_top - hint_h - 2
        preview_h = max(32, preview_bottom - top_y)
        preview_w = self.width - 8

        if state.photo_capturing:
            msg = tr(state.ui_language, "camera_capturing")
            draw.text((12, top_y + preview_h // 2 - 6), msg, fill=COLOR_BUSY, font=self.font_body)
        elif state.photo_path and Path(state.photo_path).is_file():
            try:
                mtime = Path(state.photo_path).stat().st_mtime
                cache_key = (state.photo_path, mtime, preview_w, preview_h)
                if self._preview_cache_key != cache_key or self._preview_cache_img is None:
                    with Image.open(state.photo_path) as raw_img:
                        thumb = raw_img.convert("RGB")
                        thumb.thumbnail((preview_w, preview_h))
                        self._preview_cache_img = thumb
                        self._preview_cache_key = cache_key
                thumb = self._preview_cache_img
                x0 = (self.width - thumb.width) // 2
                y0 = top_y + (preview_h - thumb.height) // 2
                canvas.paste(thumb, (x0, y0))
                draw.rectangle((x0, y0, x0 + thumb.width, y0 + thumb.height), outline=COLOR_BORDER, width=1)
            except Exception as exc:
                draw.text((8, top_y + 12), truncate_text(str(exc), self.font_small, self.width - 16), fill=COLOR_ERROR, font=self.font_small)

        hint_text = state.status_notice or tr(state.ui_language, "camera_hint")
        draw.text(
            (6, preview_bottom + 2),
            truncate_text(hint_text, self.font_small, self.width - 12),
            fill=COLOR_BUSY if state.status_notice else COLOR_TEXT_DIM,
            font=self.font_small,
        )

        # 下部入力バー（チャット画面と同じ文字/音声入力バーを再利用）
        self._draw_input_bar(draw, state, input_top)
