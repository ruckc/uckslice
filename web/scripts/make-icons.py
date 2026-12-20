"""Generate PWA icons (brick-layer motif). Usage: python scripts/make-icons.py  (needs pillow)."""
from pathlib import Path
from PIL import Image, ImageDraw

BG, FG, ACC = (24, 32, 51), (236, 240, 247), (79, 140, 255)
out = Path(__file__).parent.parent / "static" / "icons"


def draw(size: int, maskable: bool) -> Image.Image:
    img = Image.new("RGBA", (size, size), BG)
    d = ImageDraw.Draw(img)
    # maskable: keep the motif inside the central 60% safe zone; any: use ~80%
    span = size * (0.58 if maskable else 0.76)
    x0 = (size - span) / 2
    rows, gap = 4, span * 0.04
    h = (span - gap * (rows - 1)) / rows
    brick = span / 2.4
    for r in range(rows):
        y = x0 + r * (h + gap)
        off = (brick / 2 + gap / 2) if r % 2 else 0
        x = x0 - off
        while x < x0 + span:
            a, b = max(x, x0), min(x + brick, x0 + span)
            if b - a > gap * 2:
                d.rounded_rectangle([a, y, b, y + h], radius=h * 0.2, fill=ACC if r == rows - 1 else FG)
            x += brick + gap
    if not maskable:
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=size * 0.22, fill=255)
        img.putalpha(mask)
    return img


for s in (192, 512):
    draw(s, False).save(out / f"icon-{s}.png")
    draw(s, True).save(out / f"maskable-{s}.png")
draw(180, True).convert("RGB").save(out / "apple-touch-icon.png")
