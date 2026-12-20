#!/usr/bin/env python3
"""Optional PC batch preparation; the game also prepares each movie on demand."""
import argparse
from pathlib import Path
import sys

from mpv_prepare_core import PreparationError, find_encoder, prepare
from prepare_videos import resolve_game_directory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game_directory", type=Path)
    parser.add_argument("--ffmpeg")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--screen-width", type=int, default=640)
    parser.add_argument("--screen-height", type=int, default=480)
    args = parser.parse_args()
    try:
        prepare(resolve_game_directory(args.game_directory), find_encoder(args.ffmpeg), args.force,
                (args.screen_width, args.screen_height))
    except (OSError, PreparationError) as exc:
        print("Error: " + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
