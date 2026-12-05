"""英語 (en) / 日本語 (ja) / 中国語 (zh) の 3 言語メッセージ辞書。"""

from __future__ import annotations

SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "ja", "zh")


def normalize_language(lang: str | None) -> str:
    """言語コードを en / ja / zh へ正規化する（既定: en）。"""
    raw = (lang or "").strip().lower()
    if raw.startswith("ja"):
        return "ja"
    if raw.startswith("zh"):
        return "zh"
    return "en"


_MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "sessions_title": "Sessions (Enter:Select)",
        "settings_title": "Settings (Enter:Edit)",
        "connected_hint": "Connected to xangi. Type or press F1 to speak.",
        "shortcut_hint": "[Tab] Menu  [F/X or Up/Down] Scroll",
        "rec_hint": "● REC {mm:02d}:{ss:02d} (Release/Ctrl+M)",
        "transcribing": "Transcribing ({label})...",
        "sessions_footer": "F/X:Move  Enter:OK  D/BS:Close  Esc:Back",
        "settings_footer": "F/X:Move  Enter:Edit  Esc:Back",
        "session_closed": "Closed: {title}",
        "close_error": "Close failed: {err}",
        "not_set": "(unset)",
        "sending": "Sending...",
        "thinking": "xangi thinking...",
        "send_error": "Send error (restored): {err}",
        "fetch_error": "Fetch error: {err}",
        "need_api_key": "Please set STT API key ([Settings])",
        "mic_error": "Mic error: {err}",
        "rec_too_short": "Recording too short (skipped)",
        "stt_empty": "Could not recognize speech",
        "stt_error": "STT error: {err}",
        "xangi_error": "xangi error: {err}",
        "saved": "Saved ({key})",
        "cancelled": "Cancelled",
        "unchanged": "{label}: unchanged",
        "menu_take_photo": "[Take Photo (Ctrl+P)]",
        "camera_live_title": "Camera Finder (Enter/Space:Shoot)",
        "camera_live_hint": "Enter/Space:Shoot  Esc:Cancel",
        "camera_starting": "Starting camera...",
        "camera_preview_title": "Photo Preview (Enter:Send)",
        "camera_capturing": "Capturing photo...",
        "camera_unavailable": "No camera detected",
        "camera_error": "Camera error: {err}",
        "camera_hint": "Comment/F1  Enter:Send  R:Retake  Esc:Cancel",
        "camera_default_prompt": "Please describe this image.",
        "i2c_recovered": "I2C bus recovered (grove_fun=0)",
    },
    "ja": {
        "sessions_title": "Sessions (Enter:選択)",
        "settings_title": "Settings (Enter:変更)",
        "connected_hint": "xangi 接続済み。下の入力欄か F1 音声で送信できます。",
        "shortcut_hint": "[Tab] メニュー  [F/X・↑/↓] スクロール",
        "rec_hint": "● REC {mm:02d}:{ss:02d} (離す/Ctrl+M)",
        "transcribing": "認識中 ({label})...",
        "sessions_footer": "F/X:移動  Enter:開く  D/BS:閉じる  Esc:戻る",
        "settings_footer": "F/X・↑/↓:移動  Enter:変更  Esc:戻る",
        "session_closed": "閉じました: {title}",
        "close_error": "クローズ失敗: {err}",
        "not_set": "(未設定)",
        "sending": "送信中...",
        "thinking": "xangi 思考中...",
        "send_error": "送信エラー（入力復元済み）: {err}",
        "fetch_error": "取得エラー: {err}",
        "need_api_key": "APIキーを設定してください ([Settings])",
        "mic_error": "マイクエラー: {err}",
        "rec_too_short": "録音が短いためスキップしました",
        "stt_empty": "音声を認識できませんでした",
        "stt_error": "STTエラー: {err}",
        "xangi_error": "xangiエラー: {err}",
        "saved": "保存しました ({key})",
        "cancelled": "キャンセルしました",
        "unchanged": "{label}: 変更なし",
        "menu_take_photo": "[写真撮影 (Ctrl+P)]",
        "camera_live_title": "カメラ (Enter/Space:撮影)",
        "camera_live_hint": "Enter/Space:撮影  Esc:キャンセル",
        "camera_starting": "カメラ起動中...",
        "camera_preview_title": "写真プレビュー (Enter:送信)",
        "camera_capturing": "撮影中...",
        "camera_unavailable": "カメラが見つかりません",
        "camera_error": "カメラエラー: {err}",
        "camera_hint": "コメント/F1  Enter:送信  R:撮直  Esc:取消",
        "camera_default_prompt": "この画像を見て簡潔に説明してください。",
        "i2c_recovered": "I2Cバスを自動復旧しました (grove_fun=0)",
    },
    "zh": {
        "sessions_title": "会话列表 (Enter:选择)",
        "settings_title": "设置 (Enter:修改)",
        "connected_hint": "已连接 xangi。可输入文字或按 F1 语音发送。",
        "shortcut_hint": "[Tab] 菜单  [F/X 或 ↑/↓] 滚动",
        "rec_hint": "● REC {mm:02d}:{ss:02d} (松开/Ctrl+M)",
        "transcribing": "识别中 ({label})...",
        "sessions_footer": "F/X:移动  Enter:打开  D/BS:关闭  Esc:返回",
        "settings_footer": "F/X:移动  Enter:修改  Esc:返回",
        "session_closed": "已关闭: {title}",
        "close_error": "关闭失败: {err}",
        "not_set": "(未设置)",
        "sending": "发送中...",
        "thinking": "xangi 思考中...",
        "send_error": "发送失败(已恢复输入): {err}",
        "fetch_error": "获取失败: {err}",
        "need_api_key": "请先在 [Settings] 设置语音 API Key",
        "mic_error": "麦克风错误: {err}",
        "rec_too_short": "录音过短，已跳过",
        "stt_empty": "未能识别语音",
        "stt_error": "语音识别错误: {err}",
        "xangi_error": "xangi 错误: {err}",
        "saved": "已保存 ({key})",
        "cancelled": "已取消",
        "unchanged": "{label}: 未更改",
        "menu_take_photo": "[拍照 (Ctrl+P)]",
        "camera_live_title": "相机取景 (Enter/Space:拍照)",
        "camera_live_hint": "Enter/Space:拍照  Esc:取消",
        "camera_starting": "正在启动相机...",
        "camera_preview_title": "照片预览 (Enter:发送)",
        "camera_capturing": "正在拍照...",
        "camera_unavailable": "未检测到摄像头",
        "camera_error": "摄像头错误: {err}",
        "camera_hint": "备注/F1  Enter:发送  R:重拍  Esc:取消",
        "camera_default_prompt": "请简要描述这张图片。",
        "i2c_recovered": "已自动恢复 I2C 总线 (grove_fun=0)",
    },
}


def tr(lang: str | None, msg_key: str, /, **kwargs: object) -> str:
    """指定言語の翻訳テキストを返す（未定義時は英語へフォールバック）。"""
    code = normalize_language(lang)
    template = _MESSAGES.get(code, _MESSAGES["en"]).get(msg_key) or _MESSAGES["en"].get(msg_key, msg_key)
    return template.format(**kwargs) if kwargs else template


def gemini_stt_prompt(lang: str | None) -> str:
    """Gemini STT API 向けに各言語へ最適化した文字起こしプロンプトを返す。"""
    code = normalize_language(lang)
    if code == "ja":
        return (
            "この音声をそのまま日本語で正確に文字起こししてください。"
            "余計な説明・挨拶・記号の装飾は付けず、文字起こしテキストのみを出力してください。"
            "無音や聞き取れない場合は空文字を返してください。"
        )
    if code == "zh":
        return (
            "请准确将这段音频转录为简体中文。"
            "不要添加任何解释、问候或多余符号，只输出转录后的纯文本。"
            "如果音频静音或无法辨识，请返回空字符串。"
        )
    return (
        "Transcribe this audio accurately in English. "
        "Output only the transcribed plain text with no extra explanations, greetings, or markdown. "
        "Return an empty string if silent or unintelligible."
    )
