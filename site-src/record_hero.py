#!/usr/bin/env python3
"""Record the animated hero: docs/assets/shots/hero.gif, hero.mp4, hero-poster.png.

    python3 site-src/record_hero.py [--master DIR] [--dark]

Builds the stage (hero_stage.py) from the raw captures, steps it frame by frame in
Chromium (record_hero.cjs; needs node and Playwright, PLAYWRIGHT=/path/to/playwright
if it is not installed where node finds it) and encodes with ffmpeg:

  hero.gif         up to 960 px wide and 12 fps (see GIF_LADDER: the first that fits
                   under 9 MB), one palette for the loop, loops forever
  hero.mp4         1600x900 H.264, yuv420p, tv range, faststart (the site hero)
  hero-poster.png  the "same answer, two views" frame, the video's poster
  --master DIR     also writes DIR/hero-1080.mp4 (1920x1080) for the video edit;
                   it is large and stays out of the repo
  --dark           also writes hero-dark.gif from the dark stage

Re-run it whenever any raw/*.txt or raw/*.html capture changes (see capture.md).
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(os.path.dirname(HERE), "docs", "assets", "shots")
sys.path.insert(0, HERE)

import hero_stage  # noqa: E402

FPS = 30
POSTER_AT = 5.0      # seconds: both verdicts ringed, "Same answer, two views."
MAX_GIF = 9 * 1024 * 1024   # our own target; README images in the repo are not proxied
MAX_PNG = 300 * 1024


def run(cmd):
    subprocess.run(cmd, check=True)


def frames(stage_html, out, scale=1, at=None):
    cmd = ["node", os.path.join(HERE, "record_hero.cjs"), stage_html, out, "--fps", str(FPS),
           "--scale", str(scale)]
    if at is not None:
        cmd += ["--at", str(at)]
    run(cmd)


def ffmpeg(*args):
    run(["ffmpeg", "-y", "-loglevel", "error"] + list(args))


def mp4(frames_dir, out, size):
    ffmpeg("-framerate", str(FPS), "-i", os.path.join(frames_dir, "f%04d.png"),
           "-vf", "scale=%s:flags=lanczos:in_range=full:out_range=tv,format=yuv420p" % size,
           "-c:v", "libx264", "-preset", "slow", "-crf", "20", "-color_range", "tv",
           "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
           "-movflags", "+faststart", out)


# Tried in order until the GIF fits under MAX_GIF: (frames per second, width px).
# Sharpness first (width), then smoothness (fps).
GIF_LADDER = ((12, 960), (10, 960), (10, 880))


def gif(frames_dir, out):
    """Encode the GIF at the first rung of GIF_LADDER that fits; returns (fps, width)."""
    for fps, width in GIF_LADDER:
        graph = ("fps=%d,scale=%d:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128:"
                 "stats_mode=full[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle"
                 % (fps, width))
        ffmpeg("-framerate", str(FPS), "-i", os.path.join(frames_dir, "f%04d.png"),
               "-filter_complex", graph, "-loop", "0", out)
        if os.path.getsize(out) <= MAX_GIF:
            print("%s: %d fps, %d px wide" % (os.path.basename(out), fps, width))
            return fps, width
    raise SystemExit("%s is %d bytes even at the last rung, over the 9 MB limit"
                     % (out, os.path.getsize(out)))


def poster(stage_html, work, out):
    d = os.path.join(work, "poster")
    os.makedirs(d)
    frames(stage_html, d, at=POSTER_AT)
    (still,) = os.listdir(d)
    # Lossless: straight from the browser frame, never a palettized (dithered) one.
    run(["magick", os.path.join(d, still), "-strip", "-define", "png:compression-level=9",
         "-define", "png:exclude-chunks=date,time", out])
    if os.path.getsize(out) > MAX_PNG:
        raise SystemExit("%s is %d bytes, over 300 KB" % (out, os.path.getsize(out)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--master", help="folder for the 1920x1080 hero-1080.mp4 (not committed)")
    ap.add_argument("--dark", action="store_true", help="also record hero-dark.gif")
    ap.add_argument("--keep", help="keep the stage and frames in this folder")
    a = ap.parse_args(argv)
    for tool in ("node", "ffmpeg", "magick"):
        if not shutil.which(tool):
            raise SystemExit("needs %s on PATH" % tool)
    work = a.keep or tempfile.mkdtemp(prefix="hero-")
    os.makedirs(work, exist_ok=True)
    try:
        themes = ["light"] + (["dark"] if a.dark else [])
        for theme in themes:
            stage = os.path.join(work, "stage-%s.html" % theme)
            with open(stage, "w", encoding="utf-8", newline="\n") as f:
                f.write(hero_stage.build_stage(theme))
            fdir = os.path.join(work, "frames-%s" % theme)
            os.makedirs(fdir, exist_ok=True)
            frames(stage, fdir)
            suffix = "" if theme == "light" else "-dark"
            gif(fdir, os.path.join(SHOTS, "hero%s.gif" % suffix))
            if theme == "light":
                mp4(fdir, os.path.join(SHOTS, "hero.mp4"), "1600:900")
                poster(stage, work, os.path.join(SHOTS, "hero-poster.png"))
                if a.master:
                    mdir = os.path.join(work, "frames-1080")
                    os.makedirs(mdir, exist_ok=True)
                    frames(stage, mdir, scale=1.2)
                    os.makedirs(a.master, exist_ok=True)
                    mp4(mdir, os.path.join(a.master, "hero-1080.mp4"), "1920:1080")
    finally:
        if not a.keep:
            shutil.rmtree(work, ignore_errors=True)
    for name in sorted(os.listdir(SHOTS)):
        if name.startswith("hero"):
            print("%-18s %8d bytes" % (name, os.path.getsize(os.path.join(SHOTS, name))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
