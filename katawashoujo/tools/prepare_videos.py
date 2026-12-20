#!/usr/bin/env python3
"""Create R36S-friendly loose video overrides for KSRE.

The official game stores 1920x1080 VP9/Opus movies either as loose files or
inside an RPA archive. Ren'Py loads loose files before archives, so this tool
can keep the original game data untouched while providing lighter movies.
"""

from __future__ import annotations

import argparse
import codecs
import io
import json
import os
import pickle
import shutil
import subprocess
import sys
import tempfile
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional, Sequence, Tuple


PROFILE_VERSION = 5
MARKER_NAME = ".portmaster-video-profile-v5.json"
BACKUP_DIRECTORY = "video-original"
SUPPORTED_VIDEO_EXTENSIONS = {".mkv"}


class PreparationError(RuntimeError):
    pass


class RestrictedUnpickler(pickle.Unpickler):
    """Read Ren'Py's primitive-only archive index without loading classes."""

    def find_class(self, module: str, name: str) -> object:
        # Python 3 represents bytes this way when writing protocol-2 pickles,
        # which is the protocol used by Ren'Py's archive builder.
        if module == "_codecs" and name == "encode":
            return codecs.encode
        if module in ("builtins", "__builtin__") and name == "bytes":
            return bytes
        raise pickle.UnpicklingError(
            "global objects are not allowed in an RPA index"
        )


ArchivePart = Tuple[int, int, bytes]


@dataclass(frozen=True)
class ArchiveVideo:
    archive: Path
    name: str
    parts: Tuple[ArchivePart, ...]


@dataclass(frozen=True)
class VideoSource:
    name: str
    loose_path: Optional[Path] = None
    archived: Optional[ArchiveVideo] = None


def _decode_archive_name(value: object) -> str:
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return value.decode("latin-1")
    return str(value)


def _decode_archive_prefix(value: object) -> bytes:
    if value is None:
        return b""
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode("latin-1")
    raise PreparationError("unsupported data prefix in RPA index")


def _load_pickle(data: bytes) -> object:
    return RestrictedUnpickler(io.BytesIO(data), encoding="bytes").load()


def read_rpa_index(archive: Path) -> Dict[str, Tuple[ArchivePart, ...]]:
    """Read the RPA-2.0/RPA-3.0 index used by supported Ren'Py releases."""

    with archive.open("rb") as stream:
        header = stream.readline(128)
        fields = header.split()
        if not fields:
            raise PreparationError(f"{archive.name}: empty archive header")

        signature = fields[0]
        if signature == b"RPA-3.0" and len(fields) >= 3:
            index_offset = int(fields[1], 16)
            key = int(fields[2], 16)
        elif signature == b"RPA-2.0" and len(fields) >= 2:
            index_offset = int(fields[1], 16)
            key = 0
        else:
            raise PreparationError(
                f"{archive.name}: unsupported RPA header {signature!r}"
            )

        stream.seek(index_offset)
        try:
            raw_index = zlib.decompress(stream.read())
            loaded = _load_pickle(raw_index)
        except (OSError, ValueError, zlib.error, pickle.UnpicklingError) as exc:
            raise PreparationError(
                f"{archive.name}: could not read the RPA index: {exc}"
            ) from exc

    if not isinstance(loaded, dict):
        raise PreparationError(f"{archive.name}: invalid RPA index")

    result: Dict[str, Tuple[ArchivePart, ...]] = {}
    for raw_name, raw_parts in loaded.items():
        name = _decode_archive_name(raw_name).replace("\\", "/")
        if not isinstance(raw_parts, (list, tuple)):
            continue

        parts: List[ArchivePart] = []
        for raw_part in raw_parts:
            if not isinstance(raw_part, (list, tuple)) or len(raw_part) < 2:
                continue

            offset = int(raw_part[0])
            length = int(raw_part[1])
            prefix = _decode_archive_prefix(raw_part[2]) if len(raw_part) >= 3 else b""
            if signature == b"RPA-3.0":
                offset ^= key
                length ^= key
            parts.append((offset, length, prefix))

        if parts:
            result[name] = tuple(parts)

    return result


def _is_target_video(name: str, extensions=SUPPORTED_VIDEO_EXTENSIONS) -> bool:
    path = PurePosixPath(name)
    return (
        len(path.parts) >= 2
        and path.parts[0].lower() == "video"
        and path.suffix.lower() in extensions
        and ".." not in path.parts
        and not path.is_absolute()
    )


def resolve_game_directory(path: Path) -> Path:
    candidate = path.expanduser().resolve()
    nested = candidate / "game"
    if nested.is_dir() and not (candidate / "video").is_dir():
        candidate = nested
    if not candidate.is_dir():
        raise PreparationError(f"game directory does not exist: {candidate}")
    return candidate


def discover_sources(game_directory: Path, extensions=SUPPORTED_VIDEO_EXTENSIONS) -> Tuple[List[VideoSource], List[str]]:
    sources: Dict[str, VideoSource] = {}
    warnings: List[str] = []

    for archive in sorted(game_directory.glob("*.rpa")):
        try:
            index = read_rpa_index(archive)
        except PreparationError as exc:
            warnings.append(str(exc))
            continue

        for name, parts in index.items():
            if _is_target_video(name, extensions):
                normalized = str(PurePosixPath(name))
                sources[normalized.lower()] = VideoSource(
                    name=normalized,
                    archived=ArchiveVideo(archive, normalized, parts),
                )

    loose_root = game_directory / "video"
    if loose_root.is_dir():
        for path in sorted(loose_root.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in extensions:
                continue
            name = path.relative_to(game_directory).as_posix()
            archived = sources.get(name.lower())
            sources[name.lower()] = VideoSource(
                name=name,
                loose_path=path,
                archived=archived.archived if archived is not None else None,
            )

    return sorted(sources.values(), key=lambda item: item.name.lower()), warnings


def extract_archive_video(video: ArchiveVideo, destination: Path, cancel_check=lambda: None) -> None:
    with video.archive.open("rb") as source, destination.open("wb") as output:
        for offset, length, prefix in video.parts:
            if prefix:
                output.write(prefix)
            source.seek(offset)
            remaining = length
            while remaining:
                cancel_check()
                block = source.read(min(1024 * 1024, remaining))
                if not block:
                    raise PreparationError(
                        f"{video.archive.name}: unexpected end while extracting {video.name}"
                    )
                output.write(block)
                remaining -= len(block)


def find_ffmpeg(explicit: Optional[str]) -> Path:
    candidates: List[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    if os.environ.get("FFMPEG"):
        candidates.append(Path(os.environ["FFMPEG"]).expanduser())

    located = shutil.which("ffmpeg")
    if located:
        candidates.append(Path(located))

    tool_directory = Path(__file__).resolve().parent
    candidates.extend(
        (
            tool_directory / "ffmpeg.exe",
            tool_directory / "ffmpeg",
            tool_directory / "bin" / "ffmpeg.exe",
            tool_directory / "bin" / "ffmpeg",
        )
    )

    try:
        import imageio_ffmpeg  # type: ignore

        candidates.append(Path(imageio_ffmpeg.get_ffmpeg_exe()))
    except (ImportError, RuntimeError):
        pass

    for candidate in candidates:
        if candidate.is_file():
            try:
                check = subprocess.run(
                    [str(candidate), "-version"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            except OSError:
                continue
            if check.returncode == 0:
                return candidate.resolve()

    raise PreparationError(
        "FFmpeg was not found. Install FFmpeg and add it to PATH, or run "
        "'py -m pip install imageio-ffmpeg'. You can also pass --ffmpeg PATH."
    )


def _profile_marker_is_complete(marker: Path) -> bool:
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        files = data.get("files", [])
        return (
            data.get("profile_version") == PROFILE_VERSION
            and bool(files)
            and all((marker.parent.parent / PurePosixPath(name)).is_file() for name in files)
        )
    except (OSError, ValueError, TypeError):
        return False


def transcode_video(
    ffmpeg: Path,
    source: Path,
    destination: Path,
    width: int,
    height: int,
    fps: int,
    quality: int,
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.portmaster.tmp.mkv")
    temporary.unlink(missing_ok=True)

    video_filter = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:"
        "force_divisible_by=2,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,"
        f"setsar=1,fps={fps},format=yuv420p"
    )
    command = [
        str(ffmpeg),
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-vf",
        video_filter,
        "-c:v",
        "mpeg4",
        "-q:v",
        str(quality),
        "-g",
        str(fps),
        "-bf",
        "0",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "copy",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-f",
        "matroska",
        str(temporary),
    ]

    try:
        result = subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if result.returncode != 0:
            detail = result.stderr.strip() or f"FFmpeg exited with {result.returncode}"
            raise PreparationError(f"could not convert {source.name}: {detail}")
        if not temporary.is_file() or temporary.stat().st_size < 1024:
            raise PreparationError(f"FFmpeg produced an invalid file for {source.name}")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def prepare_videos(args: argparse.Namespace) -> int:
    game_directory = resolve_game_directory(args.game_directory)
    marker = game_directory / "video" / MARKER_NAME
    if marker.is_file() and not args.force and _profile_marker_is_complete(marker):
        print(f"Videos are already prepared: {marker}")
        print("Use --force to rebuild them.")
        return 0

    sources, warnings = discover_sources(game_directory)
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)
    if not sources:
        raise PreparationError(
            "no video/*.mkv files were found as loose files or inside an RPA archive"
        )

    ffmpeg = find_ffmpeg(args.ffmpeg)
    print(f"Game directory: {game_directory}")
    print(f"FFmpeg: {ffmpeg}")
    print(
        f"Profile: {args.width}x{args.height}, {args.fps} FPS, "
        f"MPEG-4 Part 2 quality {args.quality}, YUV420P"
    )
    print(f"Videos found: {len(sources)}")

    completed: List[str] = []
    with tempfile.TemporaryDirectory(prefix="ksre-portmaster-video-") as temp_name:
        temporary_directory = Path(temp_name)

        for number, source_info in enumerate(sources, start=1):
            destination = game_directory / PurePosixPath(source_info.name)
            backup = (
                game_directory
                / BACKUP_DIRECTORY
                / PurePosixPath(source_info.name).relative_to("video")
            )

            # Always rebuild from an untouched source. This also lets profile
            # a newer profile replace an older one without recompressing an
            # already reduced movie.
            if backup.is_file():
                input_path = backup
            elif source_info.archived is not None:
                input_path = temporary_directory / f"input-{number}{destination.suffix}"
                extract_archive_video(source_info.archived, input_path)
            elif source_info.loose_path is not None:
                input_path = source_info.loose_path
            else:
                raise PreparationError(f"no source available for {source_info.name}")

            print(f"[{number:02}/{len(sources):02}] {source_info.name}", flush=True)
            if source_info.loose_path is not None and input_path == source_info.loose_path:
                if not backup.exists():
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(input_path, backup)

            transcode_video(
                ffmpeg,
                input_path,
                destination,
                args.width,
                args.height,
                args.fps,
                args.quality,
            )
            completed.append(source_info.name)

    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        json.dumps(
            {
                "profile_version": PROFILE_VERSION,
                "profile": "r36s-safe-v5-mpeg4-yuv420p",
                "generated_utc": datetime.now(timezone.utc).isoformat(),
                "width": args.width,
                "height": args.height,
                "fps": args.fps,
                "quality": args.quality,
                "files": completed,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    print(f"Done. Prepared {len(completed)} videos.")
    print(f"Profile marker: {marker}")
    return 0


def parse_arguments(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prepare KSRE movies for software decoding on the R36S."
    )
    parser.add_argument(
        "game_directory",
        type=Path,
        help="KSRE game directory, or the parent ksre directory",
    )
    parser.add_argument("--ffmpeg", help="path to the FFmpeg executable")
    parser.add_argument("--width", type=int, default=224)
    parser.add_argument("--height", type=int, default=126)
    parser.add_argument("--fps", type=int, default=12)
    parser.add_argument("--quality", type=int, default=12, help="MPEG-4 qscale (1-31)")
    parser.add_argument("--force", action="store_true", help="rebuild existing output")
    args = parser.parse_args(argv)

    if args.width <= 0 or args.height <= 0 or args.width % 2 or args.height % 2:
        parser.error("width and height must be positive even numbers")
    if args.fps <= 0 or args.fps > 60:
        parser.error("fps must be between 1 and 60")
    if args.quality < 1 or args.quality > 31:
        parser.error("quality must be between 1 and 31")
    return args


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        return prepare_videos(parse_arguments(argv))
    except (OSError, PreparationError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
