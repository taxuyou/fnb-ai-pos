"""Assemble Playwright interaction screenshots into docs/media/pos-demo.gif.

Requires Pillow, which is not a dependency of the application. The capture
script installs it inside the throwaway container that runs this file.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image

PRIMARY_WIDTH = 1280
FALLBACK_WIDTH = 1200
MAX_BYTES = 4 * 1024 * 1024
FRAME_MS = 1600
COUNTDOWN_FRAME_MS = 1250
LAST_FRAME_MS = 2000
COLOURS = 224


def load_frame(path: Path, width: int) -> Image.Image:
    image = Image.open(path).convert("RGB")
    if image.width == width:
        return image
    height = round(image.height * width / image.width)
    return image.resize((width, height), Image.Resampling.LANCZOS)


def shared_palette(frames: list[Image.Image]) -> Image.Image:
    """Build one shared palette from all frames so status colors never wash out."""

    width = frames[0].width
    strip = Image.new("RGB", (width, sum(frame.height for frame in frames)))
    offset = 0
    for frame in frames:
        strip.paste(frame, (0, offset))
        offset += frame.height
    return strip.quantize(colors=COLOURS, method=Image.Quantize.MAXCOVERAGE)


def duration_for(path: Path, is_last: bool) -> int:
    if is_last:
        return LAST_FRAME_MS
    if "duplicate-" in path.stem:
        return COUNTDOWN_FRAME_MS
    return FRAME_MS


def write_gif(paths: list[Path], target: Path, width: int) -> int:
    frames = [load_frame(path, width) for path in paths]
    palette = shared_palette(frames)
    indexed = [frame.quantize(palette=palette, dither=Image.Dither.NONE) for frame in frames]
    durations = [duration_for(p, idx == len(paths) - 1) for idx, p in enumerate(paths)]
    indexed[0].save(
        target,
        save_all=True,
        append_images=indexed[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )
    size = target.stat().st_size
    print(
        f"{target.name}: {frames[0].width}x{frames[0].height}, "
        f"{len(indexed)} frames, {size / 1024:.1f} KB"
    )
    return size


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--frames", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    frame_paths = sorted(args.frames.glob("*.png"))
    if not frame_paths:
        raise SystemExit(f"no frames in {args.frames}")

    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / "pos-demo.gif"
    size = write_gif(frame_paths, target, PRIMARY_WIDTH)
    if size > MAX_BYTES:
        print(f"{target.name} exceeded 4MB at {PRIMARY_WIDTH}px; retrying at {FALLBACK_WIDTH}px")
        size = write_gif(frame_paths, target, FALLBACK_WIDTH)
    if size > MAX_BYTES:
        raise SystemExit(f"{target.name} still exceeds 4MB ({size} bytes)")


if __name__ == "__main__":
    main()
