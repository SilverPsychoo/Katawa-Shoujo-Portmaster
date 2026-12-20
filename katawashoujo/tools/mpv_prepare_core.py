"""Shared PC/handheld conversion cache; preserve source aspect without padding."""
import json
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tempfile
import time

from prepare_videos import (BACKUP_DIRECTORY, PreparationError, discover_sources as _discover_sources,
                            extract_archive_video)


class PreparationCancelled(PreparationError):
    pass


def discover_sources(game):
    return _discover_sources(game, extensions={".mkv", ".mp4", ".webm", ".ogv", ".avi"})


def profile_for_screen(width=640, height=480):
    width, height = int(width), int(height)
    if not 160 <= width <= 4096 or not 120 <= height <= 4096:
        raise PreparationError("Invalid screen dimensions")
    factor = min(1.0, 640.0 / width, 480.0 / height)
    return {"version": 3, "screen": [width, height],
            "width": int(width * factor) // 2 * 2,
            "height": int(height * factor) // 2 * 2, "fps": 24,
            "codec": "h264-baseline", "crf": 23, "audio": "aac-44100-stereo",
            "aspect": "screen-canvas-source-fit"}


def output_path(game, name):
    relative = PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts or len(relative.parts) < 2 or relative.parts[0] != "video":
        raise PreparationError("Invalid movie path")
    root = (game / "video-mpv").resolve()
    target = (root / relative.relative_to("video").with_suffix(".mp4")).resolve()
    if root not in target.parents:
        raise PreparationError("Movie path outside video-mpv")
    return target


def source_identity(game, source):
    backup = game / BACKUP_DIRECTORY / PurePosixPath(source.name).relative_to("video")
    path = backup if backup.is_file() else (source.archived.archive if source.archived else source.loose_path)
    if path is None:
        raise PreparationError("No source for " + source.name)
    stat = path.stat()
    # Relative paths keep a PC-prepared cache valid after copying it to the SD.
    return {"path": path.relative_to(game).as_posix(), "size": stat.st_size,
            "mtime": int(stat.st_mtime) // 2 * 2}


def prepared_movie(game, source, profile):
    target = output_path(game, source.name)
    try:
        record = json.loads(target.with_suffix(".mp4.json").read_text(encoding="utf-8"))
        if (record.get("profile") == profile and record.get("source") == source_identity(game, source)
                and target.stat().st_size > 1024 and record.get("size") == target.stat().st_size):
            return target
    except (OSError, ValueError, TypeError):
        pass
    return None


def find_encoder(explicit=None, env=None):
    env = dict(os.environ if env is None else env)
    tool_dir = Path(__file__).resolve().parent
    candidates = [explicit, env.get("PM_FFMPEG_BIN"), env.get("FFMPEG"),
                  shutil.which("ffmpeg", path=env.get("PATH")),
                  "/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg",
                  tool_dir / "ffmpeg", tool_dir / "ffmpeg.exe",
                  tool_dir / "bin/ffmpeg", tool_dir / "bin/ffmpeg.exe"]
    if os.name == "nt":
        try:
            import imageio_ffmpeg
            candidates.append(imageio_ffmpeg.get_ffmpeg_exe())
        except (ImportError, RuntimeError):
            pass
    for candidate in candidates:
        if not candidate or not Path(candidate).is_file():
            continue
        try:
            result = subprocess.run([str(candidate), "-hide_banner", "-encoders"], env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    timeout=5, text=True, errors="replace")
            if result.returncode == 0 and "libx264" in result.stdout and " aac " in result.stdout:
                return str(Path(candidate).resolve())
        except (OSError, subprocess.TimeoutExpired):
            pass
    raise PreparationError("FFmpeg with libx264/AAC was not found; existing videos will be retained.")


def conversion_arguments(ffmpeg, original, temporary, profile, progress):
    w, h = profile["width"], profile["height"]
    # Fit the source in a canvas matching the physical screen, not a fixed 16:9
    # canvas. Direct DRM builds that ignore fullscreen scaling get native pixels.
    filters = ("scale=w='max(2,trunc(min(%d,%d*dar)/2)*2)':"
               "h='max(2,trunc(min(%d,%d/dar)/2)*2)':flags=fast_bilinear,"
               "setsar=1,pad=%d:%d:(ow-iw)/2:(oh-ih)/2:black,fps=24,format=yuv420p" % (w, h, h, w, w, h))
    return [str(ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(original), "-map", "0:v:0", "-map", "0:a:0?", "-vf", filters,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-profile:v", "baseline", "-level:v", "3.0", "-bf", "0", "-g", "48",
            "-threads", "2", "-c:a", "aac", "-b:a", "96k", "-ar", "44100", "-ac", "2",
            "-af", "aresample=async=1:first_pts=0", "-sn", "-dn", "-map_metadata", "-1",
            "-movflags", "+faststart", "-progress", str(progress), "-nostats", str(temporary)]


def media_duration(ffmpeg, source, env):
    result = subprocess.run([str(ffmpeg), "-hide_banner", "-i", str(source)], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            timeout=10, text=True, errors="replace")
    match = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", result.stdout)
    return sum(float(n) * factor for n, factor in zip(match.groups(), (3600, 60, 1))) if match else None


def prepare_one(game, source, ffmpeg, profile, force=False, env=None,
                cancelled=lambda: False, report=lambda message: None,
                progress_callback=lambda fraction: None):
    def check_cancelled():
        if cancelled():
            raise PreparationCancelled("Preparation cancelled")
    ready = prepared_movie(game, source, profile)
    if ready and not force:
        return ready
    if cancelled():
        raise PreparationCancelled("Preparation cancelled")
    identity = source_identity(game, source)
    target = output_path(game, source.name)
    target.parent.mkdir(parents=True, exist_ok=True)
    backup = game / BACKUP_DIRECTORY / PurePosixPath(source.name).relative_to("video")
    extract = not backup.is_file() and source.archived is not None
    reserve = 64 * 1024 * 1024
    if extract:
        reserve += sum(length + len(prefix) for _, length, prefix in source.archived.parts)
    if shutil.disk_usage(target.parent).free < reserve:
        raise PreparationError("Not enough free space to prepare " + source.name)
    # Use the SD, not /tmp (which can be a small RAM disk on handheld firmware).
    with tempfile.TemporaryDirectory(prefix=".prepare-", dir=target.parent) as directory:
        scratch = Path(directory)
        if backup.is_file():
            original = backup
        elif extract:
            report("Extracting original video...")
            original = scratch / "original.mkv"
            extract_archive_video(source.archived, original, cancel_check=check_cancelled)
        else:
            original = source.loose_path
            if any((game / "video").glob(".portmaster-video-profile-*.json")):
                report("Original unavailable. Using the existing video.")
        if cancelled():
            raise PreparationCancelled("Preparation cancelled")
        temporary = scratch / "converted.mp4"
        progress = scratch / "progress.txt"
        error_log = scratch / "ffmpeg.log"
        report("Converting video...")
        duration = media_duration(ffmpeg, original, env)
        with error_log.open("wb") as errors:
            process = subprocess.Popen(conversion_arguments(ffmpeg, original, temporary, profile, progress),
                                       env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors)
            try:
                last_second = -1
                while process.poll() is None:
                    if cancelled():
                        raise PreparationCancelled("Preparation cancelled")
                    try:
                        with progress.open("rb") as stream:
                            stream.seek(max(0, progress.stat().st_size - 4096))
                            lines = stream.read().decode("utf-8", errors="replace").splitlines()
                        for line in reversed(lines):
                            if line.startswith("out_time_ms="):
                                second = max(0, int(line.split("=", 1)[1]) // 1000000)
                                if second != last_second:
                                    report("Processed: %02d:%02d" % divmod(second, 60))
                                    last_second = second
                                if duration and duration > 0:
                                    progress_callback(second / duration)
                                break
                    except (OSError, ValueError):
                        pass
                    time.sleep(0.2)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=2)
        if cancelled():
            raise PreparationCancelled("Preparation cancelled")
        if process.returncode or not temporary.is_file() or temporary.stat().st_size < 1024:
            raise PreparationError("Conversion failed: " + error_log.read_text(encoding="utf-8", errors="replace")[-4000:])
        record = {"profile": profile, "source": identity, "size": temporary.stat().st_size}
        marker = scratch / "metadata.json"
        marker.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, target)
        os.replace(marker, target.with_suffix(".mp4.json"))
    progress_callback(1.0)
    report("Video ready.")
    return target


def prepare(game, ffmpeg, force=False, screen=(640, 480)):
    sources, warnings = discover_sources(game)
    for warning in warnings:
        print("Warning: " + warning, file=sys.stderr)
    if not sources:
        raise PreparationError("No movies found in game/video or an RPA archive")
    profile = profile_for_screen(*screen)
    for source in sources:
        print("MPV / %s: %s" % (profile["aspect"], source.name), flush=True)
        prepare_one(game, source, ffmpeg, profile, force=force, report=lambda m: print(m, flush=True))
    print("Done. Prepared videos are cached individually in game/video-mpv.")
