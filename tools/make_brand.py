"""Draws the pictures in custom_components/home_watch/brand. Needs Pillow."""

from pathlib import Path

from PIL import Image, ImageDraw

TARGET = Path(__file__).parent.parent / "custom_components" / "home_watch" / "brand"
GREEN = "#1c514a"
FINE = 4


def draw(size: int) -> Image.Image:
    """Draw a white house on a green tile."""
    side = size * FINE
    picture = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    pen = ImageDraw.Draw(picture)

    def at(*points: tuple[float, float]) -> list[tuple[float, float]]:
        return [(x * side, y * side) for x, y in points]

    pen.rounded_rectangle((0, 0, side - 1, side - 1), radius=side * 0.22, fill=GREEN)
    roof = at((0.5, 0.17), (0.86, 0.48), (0.14, 0.48))
    pen.polygon(roof, fill="white")
    pen.line([*roof, roof[0], roof[1]], fill="white", width=side // 32, joint="curve")
    pen.rounded_rectangle(
        at((0.23, 0.44), (0.77, 0.81)), radius=side * 0.03, fill="white"
    )
    pen.ellipse(at((0.41, 0.50), (0.59, 0.68)), fill=GREEN)
    pen.ellipse(at((0.465, 0.555), (0.535, 0.625)), fill="white")
    return picture.resize((size, size), Image.Resampling.LANCZOS)


if __name__ == "__main__":
    TARGET.mkdir(exist_ok=True)
    draw(256).save(TARGET / "icon.png", optimize=True)
    draw(512).save(TARGET / "icon@2x.png", optimize=True)
