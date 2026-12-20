#!/usr/bin/env python3
"""Sample GIF/animated WebP frames into a contact sheet for resident vision."""
from __future__ import annotations
import argparse, json
from pathlib import Path

def contact_sheet(src: Path, out: Path, frames: int = 6, thumb: int = 320) -> dict:
    from PIL import Image, ImageSequence
    im = Image.open(src)
    total = getattr(im, "n_frames", 1)
    picks = sorted({0, total // 2, total - 1} | {round(i * (total - 1) / max(frames - 1, 1)) for i in range(frames)}) if total > 1 else [0]
    imgs = []
    for idx in picks:
        im.seek(idx)
        frame = im.convert("RGBA")
        frame.thumbnail((thumb, thumb))
        imgs.append(frame.copy())
    cols = min(3, len(imgs)); rows = (len(imgs) + cols - 1) // cols
    w = max(i.width for i in imgs); h = max(i.height for i in imgs)
    sheet = Image.new("RGBA", (cols * w, rows * h), (0, 0, 0, 255))
    for n, frame in enumerate(imgs):
        sheet.alpha_composite(frame, ((n % cols) * w, (n // cols) * h))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.convert("RGB").save(out)
    return {"source": str(src), "contact_sheet": str(out), "frames_total": total, "frames_sampled": picks, "duration_ms": im.info.get("duration"), "loop": im.info.get("loop")}

def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("src"); ap.add_argument("out"); ap.add_argument("--frames", type=int, default=6)
    a = ap.parse_args(); print(json.dumps(contact_sheet(Path(a.src), Path(a.out), a.frames), indent=2))
if __name__ == "__main__": main()
