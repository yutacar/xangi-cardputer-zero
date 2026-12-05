"""CardputerZero 内蔵 MEMS マイク録音モジュール（RAM ディスク /dev/shm へ 16kHz/16bit/mono WAV 出力）。"""

from __future__ import annotations

import array
import math
import os
import shutil
import subprocess
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

MIN_RECORD_DURATION_SEC = 0.4


def default_shm_wav_path() -> Path:
    """SDカード保護のため /dev/shm を優先した一時 WAV パスを返す。"""
    shm_dir = Path("/dev/shm")
    if shm_dir.is_dir() and os.access(shm_dir, os.W_OK):
        return shm_dir / "ptt_rec.wav"
    return Path("/tmp/ptt_rec.wav")


def cleanup_wav(path: Path | None) -> None:
    """一時 WAV ファイルを安全に削除する。"""
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


@dataclass(frozen=True)
class RecordingResult:
    """録音完了時の結果（WAV パス・録音秒数・有効データサイズ・音量レベル）。"""

    wav_path: Path | None
    duration_sec: float
    pcm_bytes: int
    skipped_too_short: bool = False
    rms_level: float = 0.0
    peak_level: int = 0


def compute_pcm16_levels(pcm: bytes) -> tuple[float, int]:
    """16-bit signed LE PCM の平均音量（RMS）とピーク振幅を算出する。"""
    if len(pcm) < 2:
        return 0.0, 0
    samples = array.array("h")
    samples.frombytes(pcm[: (len(pcm) // 2) * 2])
    if not samples:
        return 0.0, 0
    peak = max(abs(min(samples)), abs(max(samples)))
    # 長時間録音でも低 CPU で概算するため最大 4000 サンプルへ間引いて RMS を計算
    step = max(1, len(samples) // 4000)
    sampled = samples[::step]
    rms = math.sqrt(sum(s * s for s in sampled) / float(len(sampled)))
    return round(rms, 1), int(peak)


class AudioRecorder:
    """PipeWire (pw-record) 優先 / ALSA (arecord) フォールバックで非同期録音し WAV 保存する。"""

    def __init__(
        self,
        device: str = "plughw:CARD=ES8389Audio,DEV=0",
        sample_rate: int = 16000,
        max_duration_sec: float = 60.0,
        min_duration_sec: float = MIN_RECORD_DURATION_SEC,
        wav_path: Path | None = None,
    ) -> None:
        self.device = device.strip() or "plughw:CARD=ES8389Audio,DEV=0"
        self.sample_rate = sample_rate
        self.max_duration_sec = max_duration_sec
        self.min_duration_sec = min_duration_sec
        self.wav_path = wav_path or default_shm_wav_path()
        self._proc: subprocess.Popen[bytes] | None = None
        self._chunks: list[bytes] = []
        self._reader_thread: threading.Thread | None = None
        self._started_at: float = 0.0
        self._lock = threading.Lock()
        self._last_error: str = ""

    @property
    def is_recording(self) -> bool:
        """現在録音中かどうかを返す。"""
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    @property
    def elapsed_sec(self) -> float:
        """録音開始からの経過秒数を返す。"""
        if not self.is_recording:
            return 0.0
        return max(0.0, time.monotonic() - self._started_at)

    def _build_record_cmd(self) -> tuple[list[str], dict[str, str]]:
        """利用可能な録音コマンド（PipeWire pw-record 優先、無ければ arecord）と環境変数を返す。"""
        env = os.environ.copy()
        if not env.get("XDG_RUNTIME_DIR"):
            runtime_dir = f"/run/user/{os.getuid()}"
            if os.path.isdir(runtime_dir):
                env["XDG_RUNTIME_DIR"] = runtime_dir

        pw_record = shutil.which("pw-record")
        if pw_record and env.get("XDG_RUNTIME_DIR") and os.path.exists(f"{env['XDG_RUNTIME_DIR']}/pipewire-0"):
            cmd = [
                pw_record,
                "--rate",
                str(self.sample_rate),
                "--channels",
                "1",
                "--format",
                "s16",
                "-",
            ]
            return cmd, env

        arecord_bin = shutil.which("arecord")
        if not arecord_bin:
            raise RuntimeError("pw-record / arecord が見つかりません")

        cmd = [
            arecord_bin,
            "-D",
            self.device,
            "-f",
            "S16_LE",
            "-r",
            str(self.sample_rate),
            "-c",
            "1",
            "-t",
            "raw",
            "-q",
            "-d",
            str(int(self.max_duration_sec)),
        ]
        return cmd, env

    def start(self) -> None:
        """録音プロセスを起動して録音を開始する。"""
        cmd, env = self._build_record_cmd()
        cleanup_wav(self.wav_path)

        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return
            self._chunks = []
            self._last_error = ""
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            self._started_at = time.monotonic()
            proc = self._proc

        self._reader_thread = threading.Thread(
            target=self._read_stdout,
            args=(proc,),
            daemon=True,
        )
        self._reader_thread.start()

    def _read_stdout(self, proc: subprocess.Popen[bytes]) -> None:
        """録音プロセスの標準出力から生 PCM データを読み取り続ける。"""
        assert proc.stdout is not None
        try:
            while True:
                data = proc.stdout.read(4096)
                if not data:
                    break
                with self._lock:
                    self._chunks.append(data)
        except OSError:
            pass

    def stop(self) -> bytes:
        """録音を停止し、蓄積した生 PCM バイト列を返す。"""
        with self._lock:
            proc = self._proc
            self._proc = None

        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.0)
            if proc.stderr is not None:
                try:
                    err = proc.stderr.read().decode("utf-8", "replace").strip()
                    if err:
                        self._last_error = err
                except OSError:
                    pass

        if self._reader_thread is not None:
            self._reader_thread.join(timeout=1.0)
            self._reader_thread = None

        with self._lock:
            pcm = b"".join(self._chunks)
            self._chunks = []

        if not pcm and self._last_error:
            raise RuntimeError(f"録音失敗: {self._last_error}")
        return pcm

    def stop_to_wav(self) -> RecordingResult:
        """録音を停止し、/dev/shm/ptt_rec.wav に 16kHz/16bit/mono WAV を保存して返す。"""
        elapsed = max(0.0, time.monotonic() - self._started_at) if self._started_at > 0 else 0.0
        pcm = self.stop()
        # 2 バイト境界へ揃える
        valid_len = (len(pcm) // 2) * 2
        pcm = pcm[:valid_len]

        # PCM データ量から正確な録音秒数を算出する
        bytes_per_sec = self.sample_rate * 2
        pcm_duration = (len(pcm) / float(bytes_per_sec)) if bytes_per_sec > 0 else elapsed
        duration = max(pcm_duration, 0.0)

        rms_level, peak_level = compute_pcm16_levels(pcm)

        if duration < self.min_duration_sec:
            cleanup_wav(self.wav_path)
            return RecordingResult(
                wav_path=None,
                duration_sec=duration,
                pcm_bytes=len(pcm),
                skipped_too_short=True,
                rms_level=rms_level,
                peak_level=peak_level,
            )

        self.wav_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(self.wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(pcm)

        return RecordingResult(
            wav_path=self.wav_path,
            duration_sec=duration,
            pcm_bytes=len(pcm),
            skipped_too_short=False,
            rms_level=rms_level,
            peak_level=peak_level,
        )


class MockAudioRecorder(AudioRecorder):
    """--mock モード・単体テスト用のモックレコーダ。"""

    def __init__(self, duration_sec: float = 0.6, wav_path: Path | None = None) -> None:
        super().__init__(device="mock", sample_rate=16000, wav_path=wav_path)
        self._active = False
        self._mock_duration_sec = duration_sec

    @property
    def is_recording(self) -> bool:
        return self._active

    @property
    def elapsed_sec(self) -> float:
        return max(0.0, time.monotonic() - self._started_at) if self._active else 0.0

    def start(self) -> None:
        self._active = True
        self._started_at = time.monotonic()

    def stop(self) -> bytes:
        self._active = False
        sample_count = int(self.sample_rate * self._mock_duration_sec)
        return b"\x00\x00" * sample_count
