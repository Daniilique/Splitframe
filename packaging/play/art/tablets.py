"""Makes the store's tablet screenshots: puts the plain screenshots in screens/ (2560 x 1600) on the empty
tablets in tablets/.

    python packaging/play/art/tablets.py     # needs Pillow

The headlines are typed again in the app's font, as the backgrounds are smaller than the result.
"""
import os

from PIL import Image, ImageDraw, ImageFont

ART = os.path.dirname(os.path.abspath(__file__))
FONT = os.path.join(ART, "../../../android/app/src/main/assets/fonts/SpaceGrotesk.ttf")
OUTPUT = os.path.join(ART, "../../../fastlane/metadata/android/en-US/images/tenInchScreenshots")
SIZE = (2560, 1440)
CROP = (1180, 1180 * 9 / 16)  # the part of the background used
HEADLINE_Y = 128  # the middle of the headline, in the result (lower above the two small tablets)
OVERSAMPLE = 2  # smooth edges

# A screen is its corners in the background: top left, top right, bottom right, bottom left.
IMAGES = [
    # result, background, crop's left and top, the old headline's box, headline, [(screenshot, corners)]
    ("1_second_monitor", "1-second-monitor", (82, 40), (290, 68, 1055, 150), "A real second monitor",
     [("stream", [(357, 275.3), (987, 275.3), (987, 662.6), (357, 662.6)])]),
    ("2_systems", "2-systems", (82, 44), (255, 86, 1090, 172), "Windows, Mac and Linux",
     [("desktop2", [(357.2, 251), (987, 251), (987.4, 652.6), (356.2, 652.6)])]),
    ("3_connect", "3-connect", (82, 38), (258, 76, 1088, 162), "Connect by USB or Wi-Fi",
     [("connect", [(348.7, 240.4), (994.8, 240.4), (997.2, 650.5), (346.2, 650.5)])]),
    ("4_settings", "4-settings", (82, 44), (335, 82, 1010, 172), "Set it up your way",
     [("settings", [(352.9, 251.2), (990.7, 251.2), (998.5, 653), (345.2, 653)])]),
    ("5_themes", "5-themes", (82, 92), (382, 128, 962, 240), "Dark or light",
     [("connect", [(173.6, 347.3), (632, 347.3), (632, 637.5), (167.6, 637.5)]),
      ("light", [(712, 347.3), (1169.7, 347.3), (1175.8, 637.5), (712, 637.5)])]),
]
MONITOR = [(246, 202.5), (802, 202.5), (802, 508), (246, 508)]  # behind the tablet in the first one
TABLET = (333, 251, 1010, 687)  # that tablet's outline, which covers it


def solve(rows):
    """Gaussian elimination: the solution of n equations, each [a1..an, b]."""
    n = len(rows)
    for i in range(n):
        pivot = max(range(i, n), key=lambda r: abs(rows[r][i]))
        rows[i], rows[pivot] = rows[pivot], rows[i]
        rows[i] = [v / rows[i][i] for v in rows[i]]
        for r in range(n):
            if r != i:
                rows[r] = [a - rows[r][i] * b for a, b in zip(rows[r], rows[i])]
    return [row[-1] for row in rows]


def on_screen(picture, corners, size, radius):
    """The picture stretched onto the corners, on an empty layer of this size, with rounded corners."""
    w, h = picture.size
    mask = Image.new("L", picture.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius, fill=255)
    picture = picture.convert("RGBA")
    picture.putalpha(mask)
    # Shrink first: the transform itself doesn't average pixels.
    scale = max(corners[1][0] - corners[0][0], 1) / w
    if scale < 1:
        picture = picture.resize((round(w * scale), round(h * scale)), Image.LANCZOS)
        w, h = picture.size
    rows = []
    for (x, y), (u, v) in zip(corners, ((0, 0), (w, 0), (w, h), (0, h))):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y, u])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y, v])
    return picture.transform(size, Image.PERSPECTIVE, solve(rows), Image.BICUBIC)


def without_headline(image, box):
    """Paints over the old headline with the background above and below it."""
    left, top, right, bottom = box
    above = image.crop((left, top - 4, right, top)).resize((right - left, 1), Image.BOX)
    below = image.crop((left, bottom, right, bottom + 4)).resize((right - left, 1), Image.BOX)
    both = Image.new("RGB", (right - left, 2))
    both.paste(above, (0, 0))
    both.paste(below, (0, 1))
    height = bottom - top
    fill = both.transform((right - left, height), Image.AFFINE, (1, 0, 0, 0, 1 / height, 0.5), Image.BILINEAR)
    image.paste(fill, (left, top))


def main():
    for name, background, (left, top), box, headline, screens in IMAGES:
        image = Image.open(os.path.join(ART, "tablets", background + ".webp")).convert("RGB")
        without_headline(image, box)
        image = image.resize(SIZE, Image.LANCZOS, box=(left, top, left + CROP[0], top + CROP[1]))
        zoom = SIZE[0] / CROP[0]
        big = (SIZE[0] * OVERSAMPLE, SIZE[1] * OVERSAMPLE)

        def place(points, left=left, top=top, zoom=zoom):
            return [((x - left) * zoom * OVERSAMPLE, (y - top) * zoom * OVERSAMPLE) for x, y in points]

        if name.startswith("1_"):
            wall = Image.open(os.path.join(ART, "desktop2.png")).crop((0, 0, 2560, 1408))
            wall = Image.blend(wall, Image.new("RGB", wall.size), 0.3)  # further back, so darker
            layer = on_screen(wall, place(MONITOR), big, 4)
            (x0, y0), (x1, y1) = place([TABLET[:2], TABLET[2:]])
            ImageDraw.Draw(layer).rounded_rectangle((x0, y0, x1, y1), 27 * zoom * OVERSAMPLE, fill=(0, 0, 0, 0))
            layer = layer.resize(SIZE, Image.BOX)
            image.paste(layer, (0, 0), layer)
        for shot, corners in screens:
            folder = ART if shot == "desktop2" else os.path.join(ART, "screens")
            picture = Image.open(os.path.join(folder, shot + ".png")).convert("RGB")
            layer = on_screen(picture, place(corners), big, 34).resize(SIZE, Image.BOX)
            image.paste(layer, (0, 0), layer)
        font = ImageFont.truetype(FONT, 132)
        font.set_variation_by_axes([700])
        ImageDraw.Draw(image).text((SIZE[0] / 2, HEADLINE_Y + (40 if len(screens) > 1 else 0)), headline, "#F4F4F5", font, anchor="mm")
        image.save(os.path.join(OUTPUT, name + ".png"), optimize=True)
        print(name)


if __name__ == "__main__":
    main()
