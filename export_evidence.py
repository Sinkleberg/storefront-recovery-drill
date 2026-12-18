"""Turn exact native-run receipts into an offline storefront comparison."""

import argparse
import json
import math
from pathlib import Path
import shutil

from PIL import Image


ROOT = Path(__file__).resolve().parent
STAGES = ("before", "broken", "restored")
THEMES = ("stillform", "atelier")
VIEWPORTS = ("desktop", "mobile")


def export(source, destination):
    run = json.loads((source / "result.json").read_text(encoding="utf8"))
    frames = run["browser"]
    expected = {(stage, theme, viewport) for stage in STAGES for theme in THEMES for viewport in VIEWPORTS}
    actual = {(frame["stage"], frame["theme"], frame["viewport"]) for frame in frames}
    if len(frames) != len(expected) or actual != expected:
        raise ValueError("Run must provide the exact twelve checked browser views")
    if not run["containers_removed"] or not all(run["checks"].values()):
        raise ValueError("Run did not finish cleanup or pass native controls")

    destination.mkdir(exist_ok=True)
    storefront = destination / "storefront"
    crops = destination / "crops"
    storefront.mkdir(exist_ok=True)
    crops.mkdir(exist_ok=True)
    for frame in frames:
        expected_name = "-".join((frame["theme"], frame["stage"], frame["viewport"])) + ".png"
        if frame["filename"] != expected_name:
            raise ValueError("A frame filename is invalid")
        snapshot = source / expected_name
        with Image.open(snapshot) as image:
            box = frame["gallery"]
            left, top = (math.ceil(box[axis]) for axis in ("x", "y"))
            right, bottom = (math.floor(box[pos] + box[size]) for pos, size in zip(("x", "y"), ("width", "height")))
            if not (0 <= left < right <= image.width and 0 <= top < bottom <= image.height):
                raise ValueError("Browser gallery bounds are outside the actual screenshot")
            image.crop((left, top, right, bottom)).convert("RGB").save(crops / (snapshot.stem + ".jpg"), quality=94)
        shutil.copyfile(snapshot, storefront / expected_name)
    observed = json.dumps(run, indent=2, ensure_ascii=True)
    (destination / "results.json").write_text(observed + "\n", encoding="utf8", newline="\n")
    (destination / "run.js").write_text("window.STOREFRONT_DRILL = " + observed + ";\n", encoding="utf8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="A completed --browser scratch run")
    parser.add_argument("--output", type=Path, default=ROOT / "evidence")
    args = parser.parse_args()
    export(args.source, args.output)
