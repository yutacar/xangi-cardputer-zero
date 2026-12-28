"""cardputer.cc 公開用パッケージ規約（Battleship 構成準拠）の決定論的検証テスト。"""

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
    """cardputer.cc (Battleship 準拠) のストア提出要件を検証する。"""

    def test_app_builder_json_and_icon_compliance(self) -> None:
        manifest_path = ROOT / "app-builder.json"
        self.assertTrue(manifest_path.is_file())
        data = json.loads(manifest_path.read_text(encoding="utf-8"))

        pkg = data["package_name"]
        self.assertEqual(pkg, "xangi-cardputer-zero")
        self.assertTrue(pkg[0].islower())
        self.assertRegex(data["version"], r"^\d+\.\d+\.\d+-\d+$")
        self.assertTrue(data.get("description"))

        store = data["store"]
        self.assertTrue(store["summary"])
        self.assertTrue(store["description"])
        self.assertTrue(store["categories"])
        self.assertEqual(store["license"], "MIT")
        self.assertEqual(store["author"]["github"], "yutacar")
        self.assertEqual(len(store["share_code"]), 4)

        # permissions 7 項目がすべて bool で定義されていること
        expected_perms = {
            "camera",
            "microphone",
            "imu",
            "network",
            "additional_hardware",
            "background_service",
            "external_display",
        }
        self.assertEqual(set(store["permissions"].keys()), expected_perms)
        for v in store["permissions"].values():
            self.assertIsInstance(v, bool)

        # 3 言語ローカライズ（en / ja / zh-CN）が揃っていること
        for loc in ("en", "ja", "zh-CN"):
            self.assertIn(loc, store["locales"])
            for field in ("title", "summary", "description"):
                self.assertTrue(store["locales"][loc].get(field))

        # アイコンが存在し、APPLaunch 必須の 8-bit PNG であること
        icon_path = ROOT / store["icon"]
        self.assertTrue(icon_path.is_file(), f"Icon missing: {icon_path}")
        width, height, bit_depth, _color_type = _read_png_ihdr(icon_path)
        self.assertGreaterEqual(width, 64)
        self.assertGreaterEqual(height, 64)
        self.assertEqual(bit_depth, 8, "APPLaunch は 8-bit PNG が必須です")

        # ストア必須の 320x170 8-bit PNG スクリーンショットがすべて揃っていること
        self.assertGreaterEqual(len(store["screenshots"]), 1)
        for rel_shot in store["screenshots"]:
            shot_path = ROOT / rel_shot
            self.assertTrue(shot_path.is_file(), f"Screenshot missing: {shot_path}")
            sw, sh, sbit, _ = _read_png_ihdr(shot_path)
            self.assertEqual((sw, sh), (320, 170), f"320x170 required: {shot_path}")
            self.assertEqual(sbit, 8)

        # .desktop エントリが Battleship 準拠の APPLaunch 相対パスであること
        desktop_path = ROOT / "applaunch" / f"{pkg}.desktop"
        self.assertTrue(desktop_path.is_file())
        desktop_text = desktop_path.read_text(encoding="utf-8")
        self.assertIn(f"Exec=bin/{pkg}-launch", desktop_text)
        self.assertIn(f"Icon=share/images/{pkg}.png", desktop_text)


if __name__ == "__main__":
    unittest.main()
