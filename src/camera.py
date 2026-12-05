"""CardputerZero 向けカメラ自動検出・ライブファインダー・JPEG 撮影モジュール（CSI / USB V4L2 自動対応）。"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


def default_shm_photo_path() -> Path:
    """SD カード保護のため /dev/shm を優先した一時写真パスを返す。"""
    shm_dir = Path("/dev/shm")
    if shm_dir.is_dir() and os.access(shm_dir, os.W_OK):
        return shm_dir / "cpz_photo.jpg"
    return Path("/tmp/cpz_photo.jpg")


def cleanup_photo(path: Path | str | None) -> None:
    """一時写真ファイルを安全に削除する。"""
    if not path:
        return
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def extract_mjpeg_frames(buf: bytearray) -> list[bytes]:
    """MJPEG ストリームバッファから完全な JPEG フレーム（FFD8..FFD9）をすべて抽出する。"""
    frames: list[bytes] = []
    while True:
        start = buf.find(b"\xff\xd8")
        if start < 0:
            buf.clear()
            break
        if start > 0:
            del buf[:start]
        end = buf.find(b"\xff\xd9", 2)
        if end < 0:
            # バッファ暴走防止（異常データ時はリセット）
            if len(buf) > 2 * 1024 * 1024:
                buf.clear()
            break
        frames.append(bytes(buf[: end + 2]))
        del buf[: end + 2]
    return frames


@dataclass(frozen=True)
class CaptureResult:
    """写真撮影の結果。"""

    photo_path: Path
    jpeg_bytes: bytes
    backend: str


class CameraController:
    """CSI (rpicam-still / rpicam-vid) および USB (fswebcam / ffmpeg) を自動判別して撮影・ライブ表示する。"""

    def __init__(
        self,
        mode: str = "auto",
        width: int = 640,
        height: int = 480,
        quality: int = 80,
        rotation: int = 180,
        output_path: Path | None = None,
    ) -> None:
        self.mode = (mode or "auto").strip().lower()
        self.width = max(160, min(1280, int(width)))
        self.height = max(120, min(960, int(height)))
        self.quality = max(40, min(95, int(quality)))
        self.rotation = int(rotation) % 360 if int(rotation) in (0, 90, 180, 270) else 180
        self.output_path = output_path or default_shm_photo_path()
        self._detected_backend: str = ""
        self._v4l2_device: str = ""
        self._live_lock = threading.Lock()
        self._live_proc: subprocess.Popen[bytes] | None = None
        self._live_stop = threading.Event()
        self._live_thread: threading.Thread | None = None

    @property
    def is_available(self) -> bool:
        """カメラが利用可能かどうかを返す。"""
        return bool(self._detected_backend)

    @property
    def backend_name(self) -> str:
        """検出されたカメラバックエンド名を返す。"""
        return self._detected_backend

    @property
    def is_live_running(self) -> bool:
        """ライブファインダーが稼働中かどうかを返す。"""
        with self._live_lock:
            return self._live_proc is not None and self._live_proc.poll() is None

    def detect(self) -> bool:
        """接続中のカメラを自動検出する（CSI 優先、次に USB / V4L2）。"""
        self._detected_backend = ""
        self._v4l2_device = ""
        if self.mode in ("off", "0", "false", "no"):
            return False

        # 1. CSI カメラ（rpicam-still / libcamera-still）
        for bin_name in ("rpicam-still", "libcamera-still"):
            bin_path = shutil.which(bin_name)
            if not bin_path:
                continue
            try:
                proc = subprocess.run(
                    [bin_path, "--list-cameras"],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                    check=False,
                )
                combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
                if "Available cameras" in combined and "No cameras available" not in combined:
                    self._detected_backend = bin_name
                    return True
            except (OSError, subprocess.SubprocessError):
                pass

        # 2. USB / V4L2 カメラ（/dev/video0..9 + fswebcam または ffmpeg）
        video_devs = self._find_usb_video_devices()
        if video_devs:
            if shutil.which("fswebcam"):
                self._detected_backend = "fswebcam"
                self._v4l2_device = video_devs[0]
                return True
            if shutil.which("ffmpeg"):
                self._detected_backend = "ffmpeg"
                self._v4l2_device = video_devs[0]
                return True

        return False

    @staticmethod
    def _find_usb_video_devices() -> list[str]:
        """Raspberry Pi 内部コーデックノード(/dev/video10以降等)を避け、実カメラの /dev/video* を探す。"""
        candidates: list[str] = []
        for dev_path in sorted(glob.glob("/dev/video*")):
            base = os.path.basename(dev_path)
            idx_str = base.replace("video", "")
            if not idx_str.isdigit():
                continue
            if int(idx_str) >= 10:
                continue
            name_file = Path(f"/sys/class/video4linux/{base}/name")
            name = ""
            try:
                if name_file.is_file():
                    name = name_file.read_text(encoding="utf-8", errors="replace").strip().lower()
            except OSError:
                pass
            if any(skip in name for skip in ("bcm2835-codec", "bcm2835-isp", "rpivid")):
                continue
            candidates.append(dev_path)
        return candidates

    def _build_live_cmd(self, fps: int = 6) -> list[str] | None:
        """ライブファインダー用の MJPEG ストリームコマンドを構築する。"""
        if not self._detected_backend:
            self.detect()
        if self._detected_backend in ("rpicam-still", "libcamera-still"):
            vid_bin = shutil.which("rpicam-vid") or shutil.which("libcamera-vid")
            if not vid_bin:
                return None
            cmd = [
                vid_bin,
                "-n",
                "-t",
                "0",
                "--codec",
                "mjpeg",
                "--width",
                str(self.width),
                "--height",
                str(self.height),
                "--framerate",
                str(fps),
                "--quality",
                str(self.quality),
            ]
            if self.rotation in (90, 180, 270):
                cmd.extend(["--rotation", str(self.rotation)])
            cmd.extend(["-o", "-"])
            return cmd

        if self._detected_backend in ("fswebcam", "ffmpeg"):
            ff = shutil.which("ffmpeg")
            if not ff:
                return None
            cmd = [
                ff,
                "-loglevel",
                "error",
                "-f",
                "v4l2",
                "-video_size",
                f"{self.width}x{self.height}",
                "-framerate",
                str(fps),
                "-i",
                self._v4l2_device or "/dev/video0",
            ]
            if self.rotation == 180:
                cmd.extend(["-vf", "hflip,vflip"])
            elif self.rotation == 90:
                cmd.extend(["-vf", "transpose=1"])
            elif self.rotation == 270:
                cmd.extend(["-vf", "transpose=2"])
            cmd.extend(["-f", "mjpeg", "-q:v", "6", "pipe:1"])
            return cmd
        return None

    def start_live_stream(self, on_frame: Callable[[bytes], None], fps: int = 6) -> bool:
        """MJPEG ライブファインダーを開始し、フレーム到着ごとに on_frame を呼ぶ。"""
        self.stop_live_stream()
        cmd = self._build_live_cmd(fps=fps)
        if not cmd:
            return False

        self._live_stop.clear()
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        with self._live_lock:
            self._live_proc = proc

        def reader() -> None:
            assert proc.stdout is not None
            buf = bytearray()
            try:
                while not self._live_stop.is_set():
                    chunk = proc.stdout.read(8192)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    frames = extract_mjpeg_frames(buf)
                    if frames:
                        # 複数フレーム溜まっていた場合は最新フレームのみ採用して遅延を防ぐ
                        on_frame(frames[-1])
            except OSError:
                pass

        thread = threading.Thread(target=reader, daemon=True)
        self._live_thread = thread
        thread.start()
        return True

    def stop_live_stream(self) -> None:
        """稼働中のライブファインダープロセスを確実に停止する。"""
        self._live_stop.set()
        with self._live_lock:
            proc = self._live_proc
            self._live_proc = None
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.0)
        if self._live_thread is not None:
            self._live_thread.join(timeout=1.0)
            self._live_thread = None

    def save_frame_as_photo(self, jpeg_bytes: bytes) -> CaptureResult:
        """ライブファインダーから取得済みの JPEG フレームをそのまま一時写真として保存する。"""
        if len(jpeg_bytes) < 4 or jpeg_bytes[:3] != b"\xff\xd8\xff":
            raise RuntimeError("ライブフレームが有効な JPEG ではありません")
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self.output_path.write_bytes(jpeg_bytes)
        return CaptureResult(
            photo_path=self.output_path,
            jpeg_bytes=jpeg_bytes,
            backend=self._detected_backend or "live",
        )

    def capture(self) -> CaptureResult:
        """静止画（JPEG）を撮影して CaptureResult を返す。"""
        self.stop_live_stream()
        if not self._detected_backend:
            self.detect()
        if not self._detected_backend:
            raise RuntimeError("利用可能なカメラが見つかりません")

        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        cleanup_photo(self.output_path)

        if self._detected_backend in ("rpicam-still", "libcamera-still"):
            cmd = [
                self._detected_backend,
                "-n",
                "-t",
                "300",
                "--width",
                str(self.width),
                "--height",
                str(self.height),
                "-q",
                str(self.quality),
            ]
            if self.rotation in (90, 180, 270):
                cmd.extend(["--rotation", str(self.rotation)])
            cmd.extend(["-o", str(self.output_path)])
        elif self._detected_backend == "fswebcam":
            cmd = [
                "fswebcam",
                "-q",
                "-d",
                self._v4l2_device or "/dev/video0",
                "-r",
                f"{self.width}x{self.height}",
                "--no-banner",
                "--jpeg",
                str(self.quality),
            ]
            if self.rotation in (90, 180, 270):
                cmd.extend(["--rotate", str(self.rotation)])
            cmd.append(str(self.output_path))
        elif self._detected_backend == "ffmpeg":
            cmd = [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "v4l2",
                "-video_size",
                f"{self.width}x{self.height}",
                "-i",
                self._v4l2_device or "/dev/video0",
            ]
            if self.rotation == 180:
                cmd.extend(["-vf", "hflip,vflip"])
            elif self.rotation == 90:
                cmd.extend(["-vf", "transpose=1"])
            elif self.rotation == 270:
                cmd.extend(["-vf", "transpose=2"])
            cmd.extend(["-frames:v", "1", str(self.output_path)])
        else:
            raise RuntimeError(f"未対応のカメラバックエンドです: {self._detected_backend}")

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10.0, check=False)
        if proc.returncode != 0 or not self.output_path.is_file():
            detail = (proc.stderr or proc.stdout or "").strip()[:160]
            raise RuntimeError(f"撮影に失敗しました ({self._detected_backend}): {detail or proc.returncode}")

        jpeg_bytes = self.output_path.read_bytes()
        if len(jpeg_bytes) < 4 or jpeg_bytes[:3] != b"\xff\xd8\xff":
            cleanup_photo(self.output_path)
            raise RuntimeError("撮影データが有効な JPEG ではありません")

        return CaptureResult(
            photo_path=self.output_path,
            jpeg_bytes=jpeg_bytes,
            backend=self._detected_backend,
        )


class MockCameraController(CameraController):
    """--mock モード・単体テスト用のモックカメラ。"""

    def __init__(self, available: bool = True, output_path: Path | None = None, live_supported: bool = True) -> None:
        super().__init__(mode="auto", output_path=output_path)
        self._mock_available = available
        self._mock_live_supported = live_supported
        self._mock_jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"

    def detect(self) -> bool:
        self._detected_backend = "mock" if self._mock_available else ""
        return self._mock_available

    def start_live_stream(self, on_frame: Callable[[bytes], None], fps: int = 6) -> bool:
        if not self._mock_available or not self._mock_live_supported:
            return False
        self._live_stop.clear()

        def feeder() -> None:
            on_frame(self._mock_jpeg)
            while not self._live_stop.wait(0.2):
                on_frame(self._mock_jpeg)

        self._live_thread = threading.Thread(target=feeder, daemon=True)
        self._live_thread.start()
        return True

    def capture(self) -> CaptureResult:
        if not self._mock_available:
            raise RuntimeError("モックカメラは無効です")
        return self.save_frame_as_photo(self._mock_jpeg)
