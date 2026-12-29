"""Makes the store's screenshots: puts the plain ones in screens/ on the empty tablets and phones in
backgrounds/.

    python packaging/play/art/screenshots.py     # needs Pillow

The headlines are typed again in the app's font, as the backgrounds are smaller than the result.
"""
import os

from PIL import Image, ImageDraw, ImageFont

ART = os.path.dirname(os.path.abspath(__file__))
FONT = os.path.join(ART, "../../../android/app/src/main/assets/fonts/SpaceGrotesk.ttf")
OUTPUT = os.path.join(ART, "../../../fastlane/metadata/android/en-US/images")
OVERSAMPLE = 2  # smooth edges

# Each kind: the result's size, the headline's font size, and the radius of the screen's corners in
# the background.
KINDS = {
    "tablet": ("tenInchScreenshots", (2560, 1440), 132, 7.3),
    "phone": ("phoneScreenshots", (1080, 1920), 112, 28),
}
# A screen is its corners in the background: top left, top right, bottom right, bottom left.
# A phone's camera, (x, y, radius) in the background, stays on top of the picture.
IMAGES = [
    # kind, result (and background), the part of it used (left, top, width), the old headline's box,
    # headline, its middle in the result, [(screenshot, corners)], camera
    ("tablet", "1-second-monitor", (82, 40, 1180), (290, 68, 1055, 150), "A real second monitor", 128,
     [("stream", [(357, 275.3), (987, 275.3), (987, 662.6), (357, 662.6)])], None),
    ("tablet", "2-systems", (82, 44, 1180), (255, 86, 1090, 172), "Windows, Mac and Linux", 128,
     [("desktop2", [(357.2, 251), (987, 251), (987.4, 652.6), (356.2, 652.6)])], None),
    ("tablet", "3-connect", (82, 38, 1180), (258, 76, 1088, 162), "Connect by USB or Wi-Fi", 128,
     [("connect", [(348.7, 240.4), (994.8, 240.4), (997.2, 650.5), (346.2, 650.5)])], None),
    ("tablet", "4-settings", (82, 44, 1180), (335, 82, 1010, 172), "Set it up your way", 128,
     [("settings", [(352.9, 251.2), (990.7, 251.2), (998.5, 653), (345.2, 653)])], None),
    ("tablet", "5-themes", (82, 92, 1180), (382, 128, 962, 240), "Dark or light", 168,
     [("connect", [(173.6, 347.3), (632, 347.3), (632, 637.5), (167.6, 637.5)]),
      ("light", [(712, 347.3), (1169.7, 347.3), (1175.8, 637.5), (712, 637.5)])], None),
    ("phone", "1-second-monitor", (28, 99, 700), (150, 180, 606, 390), "A second\nmonitor", 470,
     [("phone_stream", [(69, 681.6), (681.3, 681.6), (681.3, 970.6), (69, 970.6)])], (85, 826, 9.5)),
    ("phone", "2-connect", (48, 85, 660), (140, 140, 616, 322), "Connect by\nUSB or Wi-Fi", 245,
     [("phone_connect", [(215.4, 442), (540.5, 442), (540.5, 1160.7), (215.4, 1160.7)])], (377.5, 461.5, 10.5)),
    ("phone", "3-settings", (48, 85, 660), (170, 122, 586, 325), "Set it up\nyour way", 230,
     [("phone_settings", [(204.6, 425.8), (551.5, 425.8), (551.5, 1180), (204.6, 1180)])], (378, 443.5, 10.5)),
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
    """The picture on the screen with these corners (and this radius), on an empty layer of this size."""
    w, h = picture.size
    across = corners[1][0] - corners[0][0]
    radius *= w / across
    mask = Image.new("L", picture.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius, fill=255)
    picture = picture.convert("RGBA")
    picture.putalpha(mask)
    # Shrink first: the transform itself doesn't average pixels.
    scale = across / w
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
    for kind, name, (left, top, width), box, headline, middle, screens, camera in IMAGES:
        folder, size, font_size, radius = KINDS[kind]
        zoom = size[0] / width
        big = (size[0] * OVERSAMPLE, size[1] * OVERSAMPLE)

        def place(points, left=left, top=top, scale=zoom * OVERSAMPLE):
            return [((x - left) * scale, (y - top) * scale) for x, y in points]

        image = Image.open(os.path.join(ART, "backgrounds", f"{kind}-{name}.webp")).convert("RGB")
        without_headline(image, box)
        image = image.resize(size, Image.LANCZOS, box=(left, top, left + width, top + width * size[1] / size[0]))
        empty = image.copy()
        if (kind, name) == ("tablet", "1-second-monitor"):
            wall = Image.open(os.path.join(ART, "desktop2.png")).crop((0, 0, 2560, 1408))
            wall = Image.blend(wall, Image.new("RGB", wall.size), 0.3)  # further back, so darker
            layer = on_screen(wall, place(MONITOR), big, 2)
            (x0, y0), (x1, y1) = place([TABLET[:2], TABLET[2:]])
            ImageDraw.Draw(layer).rounded_rectangle((x0, y0, x1, y1), 27 * zoom * OVERSAMPLE, fill=(0, 0, 0, 0))
            layer = layer.resize(size, Image.BOX)
            image.paste(layer, (0, 0), layer)
        for shot, corners in screens:
            picture = Image.open(os.path.join(ART, "" if shot == "desktop2" else "screens", shot + ".png"))
            layer = on_screen(picture.convert("RGB"), place(corners), big, radius * zoom * OVERSAMPLE)
            layer = layer.resize(size, Image.BOX)
            image.paste(layer, (0, 0), layer)
        if camera:
            [(x, y)], r = place([camera[:2]]), camera[2] * zoom * OVERSAMPLE
            mask = Image.new("L", big, 0)
            ImageDraw.Draw(mask).ellipse((x - r, y - r, x + r, y + r), fill=255)
            image.paste(empty, (0, 0), mask.resize(size, Image.BOX))
        font = ImageFont.truetype(FONT, font_size)
        font.set_variation_by_axes([700])
        ImageDraw.Draw(image).text((size[0] / 2, middle), headline, "#F4F4F5", font, anchor="mm", align="center")
        path = os.path.join(OUTPUT, folder, name.replace("-", "_") + ".png")
        image.save(path, optimize=True)
        print(os.path.relpath(path, OUTPUT))


if __name__ == "__main__":
    main()
