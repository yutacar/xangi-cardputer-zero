"""CardputerZero APPLaunch 用の 100x100 PNG アイコンを生成するスクリプト。"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def generate_icon(output_path: Path) -> None:
    """xangi 用の 100x100 PNG アイコンを生成して保存する。"""
    size = 100
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 角丸ダーク背景
    draw.rounded_rectangle((4, 4, size - 5, size - 5), radius=20, fill=(18, 24, 38, 255), outline=(74, 168, 255, 255), width=3)

    # 中央の "X" マーク（ネオンシアン系）
    draw.line((28, 24, 72, 68), fill=(74, 168, 255, 255), width=8)
    draw.line((72, 24, 28, 68), fill=(118, 214, 160, 255), width=8)

    # 下部ラベル "xangi"
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont
    font_candidates = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    )
    font = ImageFont.load_default()
    for candidate in font_candidates:
        if Path(candidate).is_file():
            try:
                font = ImageFont.truetype(candidate, size=14)
                break
            except OSError:
                pass

    label = "xangi"
    text_w = int(font.getlength(label))
    draw.text(((size - text_w) // 2, 74), label, fill=(232, 238, 248, 255), font=font)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path, format="PNG")


def main() -> int:
    """CLI エントリーポイント。"""
    if len(sys.argv) < 2:
        print("使い方: python3 generate_icon.py <出力PNGパス>", file=sys.stderr)
        return 1
    generate_icon(Path(sys.argv[1]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
