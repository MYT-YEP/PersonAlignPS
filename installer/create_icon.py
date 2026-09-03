"""Create the multi-size Windows icon used by the installer and shortcut."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw


SIZE = 512
OUTPUT = Path(__file__).resolve().parent / "assets" / "person-align.ico"
PREVIEW = OUTPUT.with_suffix(".png")


def rounded_line(draw: ImageDraw.ImageDraw, points, fill, width: int) -> None:
    draw.line(points, fill=fill, width=width, joint="curve")
    radius = width // 2
    for x, y in (points[0], points[-1]):
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=fill)


def main() -> None:
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    draw.rounded_rectangle(
        (28, 28, 484, 484),
        radius=92,
        fill=(27, 34, 42, 255),
        outline=(61, 75, 86, 255),
        width=8,
    )

    teal = (51, 210, 196, 255)
    pale = (226, 242, 242, 255)
    coral = (255, 105, 97, 255)

    corner_segments = (
        ((94, 172), (94, 94), (172, 94)),
        ((340, 94), (418, 94), (418, 172)),
        ((94, 340), (94, 418), (172, 418)),
        ((340, 418), (418, 418), (418, 340)),
    )
    for segment in corner_segments:
        rounded_line(draw, segment, teal, 18)

    draw.ellipse((196, 112, 316, 232), fill=pale)
    draw.rounded_rectangle((142, 248, 370, 386), radius=66, fill=pale)
    draw.rectangle((142, 322, 370, 386), fill=pale)

    draw.line((256, 86, 256, 426), fill=(51, 210, 196, 120), width=7)
    draw.line((86, 212, 426, 212), fill=(51, 210, 196, 120), width=7)
    draw.ellipse((240, 196, 272, 228), fill=coral, outline=(255, 234, 230, 255), width=5)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    image.save(
        OUTPUT,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    image.save(PREVIEW, format="PNG")
    print(OUTPUT)


if __name__ == "__main__":
    main()
