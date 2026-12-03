# -*- coding: utf-8 -*-
"""生成 SIU PWA 图标（可复跑）。

输出到项目根 icons/：
  icon-192.png            192x192  any
  icon-512.png            512x512  any
  icon-maskable-512.png   512x512  maskable（内容落在中央 60% 安全区，>=20% 边距）
  apple-touch-icon.png    180x180

配色取自 SIU对话原型.html 的 CSS 变量：
  深色底 --canvas(dark) #24231f；奶油前景 --canvas(light) #f7f5ef；点缀 --accent #c96442。
仅依赖 Pillow。
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ICON_DIR = ROOT / "icons"

BG = (36, 35, 31, 255)        # #24231f dark canvas
FG = (247, 245, 239, 255)     # #f7f5ef light canvas
ACCENT = (201, 100, 66, 255)  # #c96442 accent

FONT_PATH = r"C:\Windows\Fonts\arialbd.ttf"


def _rounded_mask(size: int, radius_ratio: float) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle([0, 0, size - 1, size - 1],
                         radius=int(size * radius_ratio), fill=255)
    return mask


def _draw_glyph(size: int, glyph_box_ratio: float) -> Image.Image:
    """在透明层上画居中的粗体 S，返回 RGBA 层。"""
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    font_size = int(size * glyph_box_ratio)
    font = ImageFont.truetype(FONT_PATH, font_size)
    d.text((size / 2, size / 2), "U", font=font, fill=FG, anchor="mm")
    return layer


def _compose(size: int, *, rounded: bool, glyph_box_ratio: float) -> Image.Image:
    img = Image.new("RGBA", (size, size), BG)
    glyph = _draw_glyph(size, glyph_box_ratio)
    img.alpha_composite(glyph)
    if rounded:
        mask = _rounded_mask(size, 0.24)
        out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        out.paste(img, (0, 0), mask)
        return out
    return img


def main() -> None:
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    outputs = {
        "icon-192.png": _compose(192, rounded=True, glyph_box_ratio=0.58),
        "icon-512.png": _compose(512, rounded=True, glyph_box_ratio=0.58),
        # maskable：内容限制在中央 60%，四周 >=20% 安全边距；背景满铺（系统会裁圆角）
        "icon-maskable-512.png": _compose(512, rounded=False, glyph_box_ratio=0.52),
        "apple-touch-icon.png": _compose(180, rounded=True, glyph_box_ratio=0.58),
    }
    for name, img in outputs.items():
        img.save(ICON_DIR / name, "PNG")

    # 回读校验尺寸
    for name in outputs:
        with Image.open(ICON_DIR / name) as im:
            print(f"{name}: {im.size[0]}x{im.size[1]} mode={im.mode}")


if __name__ == "__main__":
    main()
