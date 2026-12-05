"""CardputerZero 向けカメラ自動検出・JPEG 撮影モジュール（CSI / USB V4L2 自動対応）。"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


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


@dataclass(frozen=True)
class CaptureResult:
    """写真撮影の結果。"""

    photo_path: Path
    jpeg_bytes: bytes
    backend: str


class CameraController:
    """CSI (rpicam-still / libcamera-still) および USB (fswebcam / ffmpeg) を自動判別して撮影する。"""

    def __init__(
        self,
        mode: str = "auto",
        width: int = 640,
        height: int = 480,
        quality: int = 80,
        output_path: Path | None = None,
    ) -> None:
        self.mode = (mode or "auto").strip().lower()
        self.width = max(160, min(1280, int(width)))
        self.height = max(120, min(960, int(height)))
        self.quality = max(40, min(95, int(quality)))
        self.output_path = output_path or default_shm_photo_path()
        self._detected_backend: str = ""
        self._v4l2_device: str = ""

    @property
    def is_available(self) -> bool:
        """カメラが利用可能かどうかを返す。"""
        return bool(self._detected_backend)

    @property
    def backend_name(self) -> str:
        """検出されたカメラバックエンド名を返す。"""
        return self._detected_backend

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
            # Raspberry Pi の bcm2835-codec / isp は video10〜31 を使うため 0..9 を優先チェック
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

    def capture(self) -> CaptureResult:
        """静止画（JPEG）を撮影して CaptureResult を返す。"""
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
                "-o",
                str(self.output_path),
            ]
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
                str(self.output_path),
            ]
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
                "-frames:v",
                "1",
                str(self.output_path),
            ]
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

    def __init__(self, available: bool = True, output_path: Path | None = None) -> None:
        super().__init__(mode="auto", output_path=output_path)
        self._mock_available = available

    def detect(self) -> bool:
        self._detected_backend = "mock" if self._mock_available else ""
        return self._mock_available

    def capture(self) -> CaptureResult:
        if not self._mock_available:
            raise RuntimeError("モックカメラは無効です")
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        # 最小限の有効 JPEG ヘッダ付きダミーバイト列
        fake_jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
        self.output_path.write_bytes(fake_jpeg)
        return CaptureResult(photo_path=self.output_path, jpeg_bytes=fake_jpeg, backend="mock")
