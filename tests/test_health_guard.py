"""I2CBusHealthGuard（内蔵 i2c-1 バス自己回復）の単体テスト。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.health_guard import I2CBusHealthGuard


class FailingPath:
    """read_text 時に常に OSError (EIO) を投げるテスト用ダミーパス。"""

    def read_text(self, encoding: str = "utf-8") -> str:
        raise OSError(5, "Input/output error")


class TestI2CBusHealthGuard(unittest.TestCase):
    """正常 I2C 接続時の非干渉と、連続失敗時の grove_fun=0 自動復旧を検証する。"""

    def test_skips_when_grove_fun_is_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gf = Path(tmp) / "brightness"
            gf.write_text("0\n", encoding="utf-8")
            guard = I2CBusHealthGuard(
                grove_fun_path=gf,
                probe_paths_fn=lambda: [FailingPath()],  # type: ignore[list-item]
                check_interval_sec=1.0,
                failure_threshold=1,
            )
            self.assertFalse(guard.check_and_recover(now=10.0, force=True))
            self.assertEqual(gf.read_text(encoding="utf-8").strip(), "0")

    def test_does_not_reset_when_internal_i2c_is_healthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gf = Path(tmp) / "brightness"
            gf.write_text("255\n", encoding="utf-8")
            ok_probe = Path(tmp) / "voltage_now"
            ok_probe.write_text("4100000\n", encoding="utf-8")
            guard = I2CBusHealthGuard(
                grove_fun_path=gf,
                probe_paths_fn=lambda: [ok_probe],
                check_interval_sec=1.0,
                failure_threshold=2,
            )
            self.assertFalse(guard.check_and_recover(now=10.0, force=True))
            self.assertFalse(guard.check_and_recover(now=20.0, force=True))
            self.assertEqual(gf.read_text(encoding="utf-8").strip(), "255")

    def test_recovers_to_zero_after_consecutive_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gf = Path(tmp) / "brightness"
            gf.write_text("255\n", encoding="utf-8")
            guard = I2CBusHealthGuard(
                grove_fun_path=gf,
                probe_paths_fn=lambda: [FailingPath()],  # type: ignore[list-item]
                check_interval_sec=1.0,
                failure_threshold=2,
            )
            # 1 回目の失敗ではまだ戻さない
            self.assertFalse(guard.check_and_recover(now=10.0, force=True))
            self.assertEqual(gf.read_text(encoding="utf-8").strip(), "255")
            # 2 回目連続失敗で grove_fun=0 へ自動復旧
            self.assertTrue(guard.check_and_recover(now=20.0, force=True))
            self.assertEqual(gf.read_text(encoding="utf-8").strip(), "0")


if __name__ == "__main__":
    unittest.main()
