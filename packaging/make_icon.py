"""Gera assets/icon.ico e assets/icon.png: o prompt "> ▌" em âmbar sobre fundo escuro.

Uso: python packaging/make_icon.py   (precisa do Pillow, em requirements-build.txt)
"""

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
BG = (13, 14, 11, 255)
EDGE = (43, 44, 35, 255)
AMBER = (219, 168, 74, 255)


def draw(size: int = 1024) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size / 256
    d.rounded_rectangle([8 * s, 8 * s, 248 * s, 248 * s], radius=44 * s, fill=BG, outline=EDGE, width=round(6 * s))
    # ">" do marcador de ação
    d.line([(62 * s, 78 * s), (122 * s, 128 * s), (62 * s, 178 * s)], fill=AMBER, width=round(26 * s), joint="curve")
    for x, y in ((62, 78), (62, 178), (122, 128)):
        r = 13 * s
        d.ellipse([x * s - r, y * s - r, x * s + r, y * s + r], fill=AMBER)
    # cursor
    d.rectangle([148 * s, 160 * s, 198 * s, 186 * s], fill=AMBER)
    return img


def main() -> None:
    assets = ROOT / "assets"
    assets.mkdir(exist_ok=True)
    big = draw()
    big.resize((256, 256), Image.LANCZOS).save(assets / "icon.png")
    big.save(assets / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"ícones gravados em {assets}")


if __name__ == "__main__":
    main()
