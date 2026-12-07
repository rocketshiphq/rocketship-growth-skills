"""Compose one App Store page from a JSON specification."""
import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


# Framing functions from RocketShip HQ's MIT-licensed appstore-screenshot-composer,
# revision 61ae7e57c2a1e2598943472e97d7bbafad675d66.
def create_rounded_rectangle_mask(size, radius):
    """Create a mask for rounded corners."""
    mask = Image.new('L', size, 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle([(0, 0), size], radius=radius, fill=255)
    return mask


def add_phone_frame(screenshot, corner_radius=80):
    """Add rounded corners to simulate phone screen."""
    mask = create_rounded_rectangle_mask(screenshot.size, corner_radius)
    output = Image.new('RGBA', screenshot.size, (0, 0, 0, 0))
    output.paste(screenshot, mask=mask)
    return output


def add_device_border(screenshot, border_width=8, corner_radius=60, border_color=(255, 255, 255, 255)):
    """Add a border around the device screenshot."""
    border_img = Image.new('RGBA',
        (screenshot.width + border_width * 2, screenshot.height + border_width * 2),
        (0, 0, 0, 0))

    draw = ImageDraw.Draw(border_img)
    draw.rounded_rectangle(
        [(0, 0), (border_img.width - 1, border_img.height - 1)],
        radius=corner_radius + border_width,
        fill=border_color
    )

    border_img.paste(screenshot, (border_width, border_width), screenshot)
    return border_img


def render(spec_path, output):
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    width, height = spec["canvas"]
    frames = spec["frames"]
    if len(frames) != 5:
        raise ValueError("Supply all five frames for this gallery.")
    scale = height / 2778
    font = ImageFont.truetype(str(spec_path.parent / spec["font"]), round(140 * scale))
    gap = round(12 * scale)
    padding = round(70 * scale)
    headlines = {}
    for frame in frames:
        lines = frame["headline"].split("\n")
        if len(lines) != 2 or not all(line.strip() for line in lines):
            raise ValueError(f"Use two nonempty headline lines: {lines}")
        boxes = [font.getbbox(line) for line in lines]
        if any(right - left > width - 2 * padding for left, _, right, _ in boxes):
            raise ValueError(f"Shorten this headline: {lines}")
        headlines[frame["headline"]] = (lines, boxes, sum(b[3] - b[1] for b in boxes) + gap)
    text_gap = round(40 * scale)
    top = round(115 * scale) + max(item[2] for item in headlines.values()) + text_gap
    border = max(1, round(6 * scale))
    radius = round(65 * scale)
    screen_height = height - top - round(120 * scale) - 2 * border
    inputs = []
    for frame in frames:
        path = spec_path.parent / frame["source"]
        with Image.open(path) as source:
            screen_width = round(source.width * screen_height / source.height)
            source.verify()
        if screen_width + 2 * border > width - 2 * padding:
            raise ValueError(f"Capture is too wide for this canvas: {path}")
        inputs.append((path, screen_width))

    output.mkdir(parents=True, exist_ok=False)
    thumbs = []
    for index, (frame, (path, screen_width)) in enumerate(zip(frames, inputs), 1):
        canvas = Image.new("RGB", (width, height), frame["background"])
        draw = ImageDraw.Draw(canvas)
        lines, boxes, text_height = headlines[frame["headline"]]
        y = top - text_gap - text_height
        for line, (left, upper, right, lower) in zip(lines, boxes):
            x = (width - (right - left)) // 2 - left
            draw.text((x, y - upper), line, font=font, fill=frame["text_color"])
            y += lower - upper + gap
        with Image.open(path) as source:
            screen = source.convert("RGBA").resize((screen_width, screen_height), Image.Resampling.LANCZOS)
        device = add_device_border(add_phone_frame(screen, radius), border, radius)
        canvas.paste(device, ((width - device.width) // 2, top), device)
        canvas.save(output / f"{index:02}.png")
        canvas.thumbnail((250, 500))
        thumbs.append(canvas)
    strip = Image.new("RGB", (sum(image.width for image in thumbs), thumbs[0].height))
    x = 0
    for image in thumbs:
        strip.paste(image, (x, 0))
        x += image.width
    strip.save(output / "review-strip.png")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("output", type=Path, help="New directory for the rendered set")
    args = parser.parse_args()
    render(args.spec, args.output)
