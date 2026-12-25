import os
from PIL import Image, ImageDraw

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.ico")


def make_icon():
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Smooth diagonal blue -> cyan rounded square background
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((12, 12, size - 12, size - 12), radius=56, fill=255)
    grad = Image.new("RGBA", (size, size))
    gpx = grad.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2.0 * size)
            r = int(20 + (14 - 20) * t)
            g = int(88 + (165 - 88) * t)
            b = int(224 + (233 - 224) * t)
            gpx[x, y] = (r, g, b, 255)
    img.paste(grad, (0, 0), mask)

    # Concentric radar rings
    cx, cy = size // 2, size // 2
    draw.ellipse((cx - 78, cy - 78, cx + 78, cy + 78), outline=(255, 255, 255, 85), width=6)
    draw.ellipse((cx - 48, cy - 48, cx + 48, cy + 48), outline=(255, 255, 255, 130), width=6)

    # Sweep arc + bolt/check node dots
    draw.line((cx, cy, cx + 56, cy - 52), fill=(255, 255, 255, 240), width=8)
    for dx, dy, rad, col in [
        (0, 0, 14, (255, 255, 255, 255)),
        (56, -52, 12, (74, 222, 128, 255)),
        (-52, 22, 10, (255, 255, 255, 220)),
        (26, 56, 9, (186, 230, 253, 235)),
    ]:
        draw.ellipse((cx + dx - rad, cy + dy - rad, cx + dx + rad, cy + dy + rad), fill=col)

    img.save(OUT, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    print(f"Icon saved: {OUT}")


if __name__ == "__main__":
    make_icon()
