"""内蔵 i2c-1 バスのロックを検知して grove_fun=0 へ自己回復するヘルスガード。"""

from __future__ import annotations

import glob
import os
import time
from pathlib import Path
from typing import Callable


def default_i2c_probe_paths() -> list[Path]:
    """CardputerZero の内蔵 i2c-1 デバイス（bq27220 / m5ioe1）の sysfs プローブ候補を返す。"""
    paths: list[Path] = []
    for candidate in (
        "/sys/class/power_supply/bq27220-0/voltage_now",
        "/sys/class/power_supply/bq27220-0/capacity",
    ):
        p = Path(candidate)
        if p.exists():
            paths.append(p)
    for dev in sorted(glob.glob("/sys/bus/iio/devices/iio:device*")):
        name_path = Path(dev) / "name"
        try:
            if name_path.is_file() and name_path.read_text(encoding="utf-8").strip() == "m5ioe1":
                temp_path = Path(dev) / "in_temp4_raw"
                if temp_path.exists():
                    paths.append(temp_path)
        except OSError:
            pass
    return paths


class I2CBusHealthGuard:
    """grove_fun=1/255 時に内蔵 i2c-1 読み取りが連続失敗したら自動で grove_fun=0 へ戻す。"""

    def __init__(
        self,
        grove_fun_path: Path = Path("/sys/class/leds/grove_fun/brightness"),
        probe_paths_fn: Callable[[], list[Path]] = default_i2c_probe_paths,
        check_interval_sec: float = 15.0,
        failure_threshold: int = 2,
    ) -> None:
        self.grove_fun_path = grove_fun_path
        self.probe_paths_fn = probe_paths_fn
        self.check_interval_sec = max(1.0, float(check_interval_sec))
        self.failure_threshold = max(1, int(failure_threshold))
        self._consecutive_failures = 0
        self._last_check_at = 0.0

    def _is_grove_i2c_enabled(self) -> bool:
        try:
            if not self.grove_fun_path.is_file():
                return False
            raw = self.grove_fun_path.read_text(encoding="utf-8").strip()
            return raw not in ("", "0")
        except OSError:
            return False

    def _reset_grove_fun(self) -> bool:
        try:
            self.grove_fun_path.write_text("0\n", encoding="utf-8")
            return True
        except OSError:
            return False

    def check_and_recover(self, now: float | None = None, force: bool = False) -> bool:
        """I2C バス健全性を確認し、自動復旧（grove_fun=0）を実行した場合に True を返す。"""
        current = time.monotonic() if now is None else now
        if not force and (current - self._last_check_at) < self.check_interval_sec:
            return False
        self._last_check_at = current

        if not self._is_grove_i2c_enabled():
            self._consecutive_failures = 0
            return False

        probe_paths = self.probe_paths_fn()
        if not probe_paths:
            return False

        # いずれか 1 つでも正常に読めれば I2C1 バスは健全（正規の I2C センサー接続中）
        any_ok = False
        for path in probe_paths:
            try:
                _ = path.read_text(encoding="utf-8").strip()
                any_ok = True
                break
            except OSError:
                continue

        if any_ok:
            self._consecutive_failures = 0
            return False

        self._consecutive_failures += 1
        if self._consecutive_failures >= self.failure_threshold:
            self._consecutive_failures = 0
            return self._reset_grove_fun()
        return False
