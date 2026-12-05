# xangi-cardputer-zero

[English](./README.md) | **日本語** | [中文](./README.zh.md)

M5Stack **CardputerZero**（Raspberry Pi CM0 / ARM64 / RAM 512MB / 320×170 LCD）で、母艦上の自作 AI アシスタント基盤 **xangi** を快適に操作・音声会話するための軽量 Framebuffer クライアントアプリです。

> 母艦側の HTTP/SSE 軽量ブリッジ・専用エンドポイント・preflight 最適化プラグインは別リポジトリ [`xangi-cardputer-zero-plugin`](https://github.com/yutacar/xangi-cardputer-zero-plugin) を参照してください。

## 主な特徴

- **超軽量 Framebuffer 直接描画（320×170 / RGB565）**: 既定フォントサイズ 12px、余白を詰めた高密度チャット表示、新着 `xangi:` 返答の**書き出し行への自動フォーカス**。
- **SSE リアルタイムストリーミング表示**: `GET /api/events/stream` を購読して応答を逐次描画（切断時は指数バックオフ付きポーリングへ自動フォールバック）。
- **オープン中セッションのみ表示**: クローズ済み・アーカイブ済みセッションを一覧から自動除外。
- **公式ランチャー `APPLaunch` 完全統合**: ダークモードアイコン（`applaunch/xangi.png`）と `.desktop` 登録に対応。`ESC` 長押しまたは `[Quit -> Launcher]` で即座にランチャーへ復帰。
- **3 言語対応（英語 `en` / 日本語 `ja` / 中国語 `zh`、既定: 英語 `en`）**: `[Settings]` の `Language` から UI 表示と音声認識言語を一括切替可能。
- **物理キーボード＆日本語入力対応**: `tca8418c` 全 30 記号対応。日本語モード（`ja`）時のみ `Alt` / `Ctrl+J` で `[A] → [あ] → [ア]` の入力切替が可能。
- **Cloud STT 音声入力（Groq / Gemini / OpenAI）**:
  - PipeWire（`pw-record`）優先録音＋RAM ディスク（`/dev/shm/ptt_rec.wav`）使用＋処理後自動削除。
  - 各言語コード（`en` / `ja` / `zh`）および言語別プロンプトを各 STT API へ自動送信。
  - **Voice AutoSend（既定 ON）**: 音声認識完了と同時に自動送信（`[Settings]` で ON/OFF 切替可）。
  - 録音前の API キー設定チェック（未設定時は録音せず設定画面を案内）。
- **アプリ内 `[Settings]` 画面**: Language・URL・トークン・STT プロバイダ・Voice AutoSend・API キー（`********` 完全マスク）・フォントサイズを実機上で設定可能（`.env` は `0600` 保存）。
- **カメラ自動検出＆ライブファインダー撮影（`Ctrl+P`）**: CSI（`rpicam-vid`/`rpicam-still`）または USB/V4L2 カメラを自動検出（非搭載機には影響ゼロ）。正立（既定 180° 回転）のリアルタイムファインダーを見ながら撮影し、文字または `F1` 音声でコメントを添えて `xangi` へ送信可能。
- **自動省エネモード**: 無操作タイマー（`CPZ_POWER_SAVE_SEC`、既定 `60` 秒）でバックライト消灯＆ポーリング停止。任意の物理キー押下で確実に復帰。
- **複数台識別（`CPZ_DEVICE_ID`）**: 端末固有の ID（`X-CPZ-Device-Id`）を自動送信し、母艦側で複数台 CardputerZero と DHCP による IP 変化を自動追従。

## セットアップ（CardputerZero 実機）

### 1. リポジトリ配置・依存導入・ランチャー登録
```bash
git clone https://github.com/yutacar/xangi-cardputer-zero.git
cd xangi-cardputer-zero
bash scripts/install_on_device.sh
```

### 2. 接続先と Cloud STT API キーを設定
`.env` を編集するか、アプリ起動後に `Tab` → `[Settings]` から設定します：
```bash
cp .env.example .env
chmod 600 .env
```
主な設定項目：
- `CPZ_UI_LANG`: `en`（既定） / `ja` / `zh`
- `XANGI_BASE_URL`: 母艦の `xangi`（例：`http://<host>:18888`）または `xangi-cardputer-zero-plugin`（例：`http://<host>:8795`）
- `GROQ_API_KEY` / `GEMINI_API_KEY` / `OPENAI_API_KEY`: 音声入力用の Cloud STT キー

### 3. 開発 PC からのデプロイ（テストゲート付き）
```bash
REMOTE_USER=pi REMOTE_HOST=<CardputerZeroのIP> ./scripts/deploy.sh
```

## キー操作一覧

| キー | 動作 |
|---|---|
| `Enter` | メッセージ送信 / 選択確定 |
| `F1`（押しっぱなし） | Push-to-Talk 録音（離すと文字起こし→自動送信） |
| `Ctrl+M` | トグル録音開始／停止 |
| `Ctrl+P` | カメラ・ライブファインダー起動（`Enter`/`Space` で撮影→コメント/音声入力→`Enter` で送信、`R` で撮り直し） |
| `F` / `X` または `↑` / `↓` | メニュー上下移動 / 会話ログスクロール（入力欄が空のとき） |
| `Alt` / `Ctrl+J` | 入力モード切替 `[A] → [あ] → [ア]`（日本語モード時のみ） |
| `Tab` | メニュー（`+ New Session`・`[Settings]`・`[Quit -> Launcher]`・オープン中セッション） |
| `ESC` 長押し（0.7秒） / `Ctrl+Q` | アプリ終了してランチャーへ復帰 |

## テスト

```bash
python3 -m unittest discover -s tests -v
```

## ライセンス

[MIT License](./LICENSE)
