# xangi-cardputer-zero

**English** | [日本語](./README.ja.md) | [中文](./README.zh.md)

A lightweight Framebuffer UI and Cloud STT client for using the **xangi** AI assistant on **M5Stack CardputerZero** (Raspberry Pi CM0 / ARM64 / 512MB RAM / 320×170 LCD).

> For the host-side HTTP/SSE bridge, dedicated inbox endpoint, and preflight optimization plugin, see [`xangi-cardputer-zero-plugin`](https://github.com/yutacar/xangi-cardputer-zero-plugin).

## Features

- **Direct Framebuffer UI (320×170 / RGB565)**: 12px default body font, compact spacing without wasted blank lines, and automatic focus on the opening line of new `xangi:` replies.
- **Real-Time SSE Streaming**: Subscribes to `GET /api/events/stream` for incremental rendering, with automatic exponential-backoff polling fallback.
- **Open Sessions Only**: Automatically excludes closed/archived sessions from the session list.
- **Official `APPLaunch` Integration**: Includes a dark-mode icon (`applaunch/xangi.png`) and `.desktop` launcher entry. Hold `ESC` or select `[Quit -> Launcher]` to return cleanly.
- **3-Language Support (`en` / `ja` / `zh`, default: `en`)**: Switch UI and voice recognition language directly in `[Settings]`.
- **Keyboard & Japanese IME**: Full physical keyboard support (`tca8418c`) including all 30 symbols. Keyboard IME switching (`Alt` / `Ctrl+J`: `[A] → [あ] → [ア]`) is enabled in Japanese mode (`ja`).
- **Cloud STT Voice Input (Groq / Gemini / OpenAI)**:
  - PipeWire (`pw-record`) recording to RAM disk (`/dev/shm/ptt_rec.wav`) with automatic cleanup.
  - Passes language-specific hints/ISO codes (`en` / `ja` / `zh`) to each STT backend.
  - **Voice AutoSend (default: ON)**: Automatically sends transcribed text immediately (toggleable in `[Settings]`).
  - Pre-recording API key check: Prompts you to configure an API key in `[Settings]` before recording if unset.
- **In-App `[Settings]`**: Configure Language, xangi URL, Token, STT Provider, Voice AutoSend, API Keys (masked as `********`), and Font Size with `chmod 600` `.env` persistence.
- **Auto-Detected Camera & Live Viewfinder (`Ctrl+P`)**: Automatically detects CSI (`rpicam-vid`/`rpicam-still`) or USB/V4L2 cameras (zero overhead on camera-less units), displays a live 180°-corrected viewfinder on the 320×170 LCD, and lets you attach text or voice (`F1`) comments before sending to `xangi`.
- **Automatic Power-Save Mode**: Turns off the backlight and pauses background polling after idle timeout (`CPZ_POWER_SAVE_SEC`, default `60`s); wakes reliably on any physical key press.
- **Multi-Device ID (`CPZ_DEVICE_ID`)**: Automatically sends a stable device ID (`X-CPZ-Device-Id`) so the host bridge can track multiple CardputerZero units and DHCP IP changes.

## Architecture

```text
[CardputerZero (512MB RAM)]
  └─ xangi-cardputer-zero (Framebuffer UI + evdev + PipeWire + Cloud STT)
       │  HTTP / SSE (LAN)
       ▼
[Host running xangi]
  ├─ xangi-cardputer-zero-plugin (optional, recommended: HTTP/SSE bridge + /api/cardputer/inbox)
  └─ xangi Web API (:18888)
```

## Setup (CardputerZero)

### 1. Install Dependencies & Register with APPLaunch
```bash
git clone https://github.com/yutacar/xangi-cardputer-zero.git
cd xangi-cardputer-zero
bash scripts/install_on_device.sh
```

### 2. Configure Connection & Cloud STT API Key
Edit `.env` or configure via `Tab` → `[Settings]` inside the app:
```bash
cp .env.example .env
chmod 600 .env
```
Key variables:
- `CPZ_UI_LANG`: `en` (default), `ja`, or `zh`
- `XANGI_BASE_URL`: URL of `xangi` (`http://<host>:18888`) or `xangi-cardputer-zero-plugin` (`http://<host>:8795`)
- `GROQ_API_KEY` / `GEMINI_API_KEY` / `OPENAI_API_KEY`: At least one key for voice input

### 3. Deploy from Development PC (with Test Gate)
```bash
REMOTE_USER=pi REMOTE_HOST=<CardputerZero-IP> ./scripts/deploy.sh
```

## Keybindings

| Key | Action |
|---|---|
| `Enter` | Send message / Confirm selection |
| `F1` (hold) | Push-to-Talk voice input (auto-sends on release when Voice AutoSend is ON) |
| `Ctrl+M` | Toggle recording start/stop |
| `Ctrl+P` | Open live camera viewfinder (`Enter`/`Space` to shoot, add comment/voice, `Enter` to send, `R` to retake) |
| `F` / `X` or `↑` / `↓` | Move up/down in menus, or scroll chat when input is empty |
| `Alt` / `Ctrl+J` | Switch keyboard mode `[A] → [あ] → [ア]` (Japanese mode only) |
| `Tab` | Open menu (`+ New Session`, `[Settings]`, `[Quit -> Launcher]`, open sessions) |
| `Hold ESC` (0.7s) / `Ctrl+Q` | Quit and return to APPLaunch |

## Security Notes

- `.env` is saved with `0600` permissions and excluded via `.gitignore`.
- Gemini STT sends the API key via the `x-goog-api-key` header (never in URL query parameters).
- Always configure a Bearer token (`XANGI_TOKEN`) if exposing `xangi` or the bridge outside a private LAN.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

[MIT License](./LICENSE)
