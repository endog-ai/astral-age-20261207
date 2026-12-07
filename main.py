#!/usr/bin/env python3
"""Astral Age — entrypoint (make.fun program/v1).

The video (video.mp4) and its 8-still sheet (keyframes.jpg) are made before
entry by generate_video.py on the entrant's own machine. The sandbox has no
video tools, so this program only hands in the sheet: it copies
keyframes.jpg to /output/entry.png (or $MAKEFUN_OUTPUT_DIR/entry.png) and
prints that path. Standard library only.
"""

import os
import shutil


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, "entry.png")
    shutil.copyfile(os.path.join(here, "keyframes.jpg"), out)
    print(out)


if __name__ == "__main__":
    main()
