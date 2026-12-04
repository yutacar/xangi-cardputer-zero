# xangi-cardputer-zero

[English](./README.md) | [日本語](./README.ja.md) | **中文**

专为 **M5Stack CardputerZero**（Raspberry Pi CM0 / ARM64 / 512MB RAM / 320×170 LCD）打造的轻量级 Framebuffer 界面与云端语音（Cloud STT）客户端，用于流畅连接主机上的 **xangi** AI 助手。

> 主机端 HTTP/SSE 轻量网桥、专用接口与 preflight 优化插件请参见 [`xangi-cardputer-zero-plugin`](https://github.com/yutacar/xangi-cardputer-zero-plugin)。

## 主要特性

- **轻量级 Framebuffer 直接渲染（320×170 / RGB565）**：默认 12px 字体、紧凑排版无多余空行，并在收到 `xangi:` 新回复时自动聚焦到首行。
- **SSE 实时流式显示**：订阅 `GET /api/events/stream` 逐字渲染回复，断线时自动回退至指数退避轮询。
- **仅显示未关闭的会话**：自动过滤已关闭或归档的会话。
- **官方 `APPLaunch` 启动器集成**：内置深色图标（`applaunch/xangi.png`）与 `.desktop` 配置，长按 `ESC` 或选择 `[Quit -> Launcher]` 即可返回启动器。
- **三语支持（英文 `en` / 日文 `ja` / 中文 `zh`，默认英文 `en`）**：可在 `[Settings]` 中一键切换界面语言与语音识别语言。
- **实体键盘支持**：完整支持 `tca8418c` 键盘与全部 30 个符号；键盘输入法切换（`Alt` / `Ctrl+J`：`[A] → [あ] → [ア]`）仅在日文模式下启用。
- **Cloud STT 语音输入（Groq / Gemini / OpenAI）**：
  - 优先使用 PipeWire（`pw-record`）录制到内存盘（`/dev/shm/ptt_rec.wav`），识别后自动清理。
  - 自动按当前语言（`en` / `ja` / `zh`）向各语音后端传递语言参数或提示词。
  - **Voice AutoSend（默认开启）**：语音识别完成后自动发送（可在 `[Settings]` 中切换开关）。
  - 录音前 API Key 检查：未配置密钥时不开始录音并提示前往 `[Settings]` 设置。
- **应用内 `[Settings]` 设置界面**：支持配置语言、xangi URL、Token、STT 提供商、自动发送、API Key（全程以 `********` 掩码显示）和字体大小，`.env` 以 `0600` 权限安全保存。

## 安装步骤（CardputerZero 设备端）

### 1. 安装依赖并注册到 APPLaunch
```bash
git clone https://github.com/yutacar/xangi-cardputer-zero.git
cd xangi-cardputer-zero
bash scripts/install_on_device.sh
```

### 2. 配置连接与云端语音 API Key
编辑 `.env` 或启动后按 `Tab` → `[Settings]` 配置：
```bash
cp .env.example .env
chmod 600 .env
```
主要配置项：
- `CPZ_UI_LANG`：`en`（默认）、`ja` 或 `zh`
- `XANGI_BASE_URL`：主机 `xangi`（`http://<host>:18888`）或 `xangi-cardputer-zero-plugin`（`http://<host>:8795`）地址
- `GROQ_API_KEY` / `GEMINI_API_KEY` / `OPENAI_API_KEY`：语音输入所需密钥（至少配置一个）

### 3. 从开发机部署（含自动测试门禁）
```bash
REMOTE_USER=pi REMOTE_HOST=<CardputerZero-IP> ./scripts/deploy.sh
```

## 快捷键说明

| 按键 | 功能 |
|---|---|
| `Enter` | 发送消息 / 确认选择 |
| `F1`（按住） | 按键通话（松开后自动识别并发送） |
| `Ctrl+M` | 切换开始/停止录音 |
| `F` / `X` 或 `↑` / `↓` | 菜单上下移动 / 输入框为空时滚动聊天记录 |
| `Alt` / `Ctrl+J` | 切换输入模式 `[A] → [あ] → [ア]`（仅日文模式） |
| `Tab` | 打开菜单（`+ New Session`、`[Settings]`、`[Quit -> Launcher]`、未关闭会话） |
| `长按 ESC` (0.7秒) / `Ctrl+Q` | 退出并返回 APPLaunch |

## 测试

```bash
python3 -m unittest discover -s tests -v
```

## 许可证

[MIT License](./LICENSE)
