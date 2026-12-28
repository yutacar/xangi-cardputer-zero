"""cardputer.cc 公開用パッケージ規約（app-builder.json・8-bit PNG・.desktop）の検証テスト。"""

from __future__ import annotations

import json
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read_png_ihdr(path: Path) -> tuple[int, int, int, int]:
    """PNG ファイルの IHDR チャンクから (width, height, bit_depth, color_type) を読む。"""
    raw = path.read_bytes()
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("PNG シグネチャ不正")
    width, height, bit_depth, color_type = struct.unpack(">IIBB", raw[16:26])
    return width, height, bit_depth, color_type


class TestCardputerStorePackaging(unittest.TestCase):
    """cardputer.cc ストア提出要件を満たしているか決定論的に検証する。"""

    def test_app_builder_json_and_icon_compliance(self) -> None:
        manifest_path = ROOT / "app-builder.json"
        self.assertTrue(manifest_path.is_file())
        data = json.loads(manifest_path.read_text(encoding="utf-8"))

        pkg = data["package_name"]
        self.assertEqual(pkg, "xangi-cardputer-zero")
        self.assertTrue(pkg[0].islower())
        self.assertEqual(data["bin_name"], pkg)
        self.assertIn("store", data)
        self.assertTrue(data["store"]["summary"])
        self.assertTrue(data["store"]["categories"])

        # アイコンが存在し、APPLaunch 必須の 8-bit PNG であること
        icon_path = ROOT / data["store"]["icon"]
        self.assertTrue(icon_path.is_file(), f"Icon missing: {icon_path}")
        width, height, bit_depth, _color_type = _read_png_ihdr(icon_path)
        self.assertGreaterEqual(width, 64)
        self.assertGreaterEqual(height, 64)
        self.assertEqual(bit_depth, 8, "APPLaunch は 8-bit PNG が必須です")

        # .desktop エントリがパッケージ名プレフィックスと一致していること
        desktop_path = ROOT / "applaunch" / f"{pkg}.desktop"
        self.assertTrue(desktop_path.is_file())
        desktop_text = desktop_path.read_text(encoding="utf-8")
        self.assertIn(f"Exec=/usr/bin/{pkg}", desktop_text)
        self.assertIn(f"Icon=share/images/{pkg}.png", desktop_text)


if __name__ == "__main__":
    unittest.main()
