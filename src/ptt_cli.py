"""CardputerZero 向け 超軽量 Push-to-Talk 音声文字起こし CLI（Cloud STT 専用）。

使い方例:
  python3 -m src.ptt_cli --provider groq
  python3 -m src.ptt_cli --provider gemini
  python3 -m src.ptt_cli --provider openai
  python3 -m src.ptt_cli --provider auto --wav /tmp/sample.wav --log /tmp/stt.log
"""

from __future__ import annotations

import argparse
import sys
import textwrap
import time
from pathlib import Path

from .audio import AudioRecorder, RecordingResult
from .config import AppConfig
from .stt_backends import CloudSttEngine, build_stt_engine


def wrap_for_narrow_terminal(text: str, width: int = 34) -> str:
    """320x170 の狭小画面で見やすいよう日本語を意識して折り返す。"""
    lines: list[str] = []
    for paragraph in (text or "").splitlines() or [""]:
        if not paragraph:
            lines.append("")
            continue
        lines.extend(textwrap.wrap(paragraph, width=width, break_long_words=True, break_on_hyphens=False))
    return "\n".join(lines)


def append_log(log_path: str | None, backend_label: str, text: str) -> None:
    """--log 指定時に文字起こし結果をタイムスタンプ付きで追記する。"""
    if not log_path or not text:
        return
    path = Path(log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{ts}] ({backend_label}) {text}\n")


def run_single_wav(engine: CloudSttEngine, wav_path: Path, log_path: str | None = None) -> int:
    """既存の WAV ファイル 1 件を文字起こしして終了する。"""
    if not engine.is_configured:
        print("APIキーを設定してください（GROQ_API_KEY / GEMINI_API_KEY / OPENAI_API_KEY）", file=sys.stderr)
        return 1
    print(f"[認識中 ({engine.active_label})...]", flush=True)
    result = engine.transcribe_wav(wav_path, cleanup=False)
    print(f"[{result.backend_label} {result.elapsed_sec:.2f}s]")
    print(wrap_for_narrow_terminal(result.text or "(認識結果なし)"))
    append_log(log_path, result.backend_label, result.text)
    return 0


def _open_evdev_keyboard(device_path: str = "") -> object:
    """evdev キーボードデバイスを開いて返す。"""
    import evdev  # type: ignore[import-not-found]
    from evdev import ecodes  # type: ignore[import-not-found]

    paths = [device_path] if device_path else list(evdev.list_devices())
    for path in paths:
        try:
            dev = evdev.InputDevice(path)
            caps = dev.capabilities()
            key_codes = caps.get(ecodes.EV_KEY, [])
            if "tca8418" in (dev.name or "").lower() or (
                ecodes.KEY_ENTER in key_codes and ecodes.KEY_A in key_codes
            ):
                return dev
            dev.close()
        except OSError:
            continue
    raise RuntimeError("evdev キーボードデバイスが見つかりません（input グループ権限を確認してください）")


def run_ptt_loop(
    engine: CloudSttEngine,
    recorder: AudioRecorder,
    ptt_key_name: str = "KEY_SPACE",
    device_path: str = "",
    log_path: str | None = None,
) -> int:
    """物理キー押下中のみ録音する Push-to-Talk メインループを実行する。"""
    from evdev import ecodes  # type: ignore[import-not-found]

    if not engine.is_configured:
        print("APIキーを設定してください（GROQ_API_KEY / GEMINI_API_KEY / OPENAI_API_KEY）", file=sys.stderr)
        return 1

    dev = _open_evdev_keyboard(device_path)
    target_code = getattr(ecodes, ptt_key_name, ecodes.KEY_SPACE)

    print(f"=== CardputerZero Cloud STT ({engine.active_label}) ===")
    print(f"PTTキー: {ptt_key_name} (押している間録音 / Ctrl+C または ESC で終了)")
    print("[待機中]", flush=True)

    recording = False
    try:
        for event in dev.read_loop():  # type: ignore[attr-defined]
            if event.type != ecodes.EV_KEY:
                continue
            if event.code == ecodes.KEY_ESC and event.value == 1:
                break
            if event.code != target_code:
                continue

            if event.value == 1 and not recording:
                try:
                    recorder.start()
                    recording = True
                    print("\n[録音中...]", flush=True)
                except Exception as exc:
                    print(f"\n[録音エラー] {exc}", file=sys.stderr, flush=True)
                    print("[待機中]", flush=True)
            elif event.value == 0 and recording:
                recording = False
                try:
                    rec: RecordingResult = recorder.stop_to_wav()
                except Exception as exc:
                    print(f"[録音エラー] {exc}", file=sys.stderr, flush=True)
                    print("[待機中]", flush=True)
                    continue

                if rec.skipped_too_short or rec.wav_path is None:
                    print(f"[スキップ: {rec.duration_sec:.2f}s < 0.4s]")
                    print("[待機中]", flush=True)
                    continue

                print(f"[認識中 ({engine.active_label})...]", flush=True)
                try:
                    result = engine.transcribe_wav(rec.wav_path, cleanup=True)
                    fb_note = " (fallback)" if result.fallback_used else ""
                    print(f"[{result.backend_label}{fb_note} {result.elapsed_sec:.2f}s]")
                    print(wrap_for_narrow_terminal(result.text or "(認識結果なし)"))
                    append_log(log_path, result.backend_label, result.text)
                except Exception as exc:
                    print(f"[認識エラー] {exc}", file=sys.stderr, flush=True)
                print("\n[待機中]", flush=True)
    except KeyboardInterrupt:
        print("\n終了します。")
    finally:
        if recording:
            try:
                recorder.stop_to_wav()
            except Exception:
                pass
        try:
            dev.close()  # type: ignore[attr-defined]
        except OSError:
            pass
    return 0


def parse_args() -> argparse.Namespace:
    """CLI 引数を解析する。"""
    parser = argparse.ArgumentParser(description="CardputerZero 超軽量 PTT 音声文字起こし CLI")
    parser.add_argument("--env", default=None, help="読み込む .env ファイルパス")
    parser.add_argument(
        "--provider",
        choices=("auto", "groq", "gemini", "openai"),
        default=None,
        help="クラウド STT プロバイダ（既定: auto）",
    )
    parser.add_argument(
        "--ptt-key",
        choices=("space", "f1"),
        default="space",
        help="Push-to-Talk に割り当てる物理キー（既定: space）",
    )
    parser.add_argument("--wav", default=None, help="既存 WAV ファイルを 1 回だけ文字起こしして終了する")
    parser.add_argument("--log", default=None, help="文字起こし結果の保存先テキストログパス")
    return parser.parse_args()


def main() -> int:
    """エントリーポイント。"""
    args = parse_args()
    config = AppConfig.from_env(args.env)
    engine = build_stt_engine(
        provider=args.provider or config.stt_provider,
        groq_api_key=config.groq_api_key,
        groq_model=config.groq_model,
        gemini_api_key=config.gemini_api_key,
        gemini_model=config.gemini_model,
        openai_api_key=config.openai_api_key,
        openai_model=config.openai_model,
        language=config.stt_language,
        timeout_sec=config.stt_timeout_sec,
    )

    if args.wav:
        return run_single_wav(engine, Path(args.wav), log_path=args.log)

    ptt_key_name = "KEY_F1" if args.ptt_key == "f1" else "KEY_SPACE"
    recorder = AudioRecorder(device=config.audio_device, sample_rate=config.audio_rate)
    return run_ptt_loop(
        engine=engine,
        recorder=recorder,
        ptt_key_name=ptt_key_name,
        device_path=config.input_device,
        log_path=args.log,
    )


if __name__ == "__main__":
    raise SystemExit(main())
