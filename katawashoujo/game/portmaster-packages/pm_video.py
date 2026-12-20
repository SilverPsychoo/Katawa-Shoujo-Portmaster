"""External MPV cutscenes. No Ren'Py imports: process/IPC code is testable on PC."""
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path


def player_environment(environ):
    env = dict(environ)
    # startRENPY adds its own Python/SDL/GL libraries. A system MPV must use
    # the environment captured by the launcher BEFORE mounting the runtime.
    for name in ("PYTHONHOME", "PYTHONPATH", "LD_LIBRARY_PATH", "LD_PRELOAD"):
        env.pop(name, None)
    for name in ("LD_LIBRARY_PATH", "LD_PRELOAD"):
        original = environ.get("PM_PLAYER_" + name)
        if original:
            env[name] = original
    return env


def find_player(environ):
    explicit = environ.get("PM_MPV_BIN")
    if explicit:
        return explicit if os.path.isfile(explicit) and os.access(explicit, os.X_OK) else None
    for candidate in ("/usr/bin/mpv", "/usr/local/bin/mpv", shutil.which("mpv")):
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def find_movie(game_directory, filename):
    """Use separate MPV assets first, then existing loose MKVs. No URLs/tags."""
    if not isinstance(filename, str) or "\\" in filename or "<" in filename:
        return None
    relative = Path(filename)
    if relative.is_absolute() or ".." in relative.parts or len(relative.parts) < 2 or relative.parts[0] != "video":
        return None
    root = Path(game_directory).resolve()
    options = [root / "video-mpv" / Path(*relative.parts[1:]).with_suffix(".mp4"), root / relative]
    for path in options:
        resolved = path.resolve()
        if root in resolved.parents and resolved.is_file():
            return str(resolved)
    return None


def output_modes(player, env, log=lambda message: None):
    def choices(option):
        try:
            result = subprocess.run([player, "--no-config", option + "=help"], env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    timeout=5, universal_newlines=True)
            names = set(re.findall(r"^\s+([a-zA-Z0-9_-]+)(?:\s|$)", result.stdout, re.M))
            log("MPV %s choices: %s" % (option, ", ".join(sorted(names)) or "none"))
            return names
        except (OSError, subprocess.TimeoutExpired) as exc:
            log("MPV %s probe failed: %s" % (option, exc))
            return set()

    available = choices("--vo")
    if env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
        return [[]]
    modes = []
    # A build can include vo=gpu without the DRM/EGL context (seen on R36S).
    # Query the compiled contexts before passing a value MPV will reject.
    if "gpu" in available and "drm" in choices("--gpu-context"):
        modes.append(["--vo=gpu", "--gpu-context=drm", "--gpu-api=opengl"])
    if "opengl" in available and "drm" in choices("--opengl-backend"):
        modes.append(["--vo=opengl", "--opengl-backend=drm"])
    if "drm" in available:
        modes.append(["--vo=drm"])
    return modes


def command(player, movie, ipc_path, mode, volume):
    # stdout/stderr go to a file. terminal=no would silence the diagnostic log.
    return [player, "--no-config", "--terminal=yes", "--quiet", "--msg-color=no", "--fullscreen",
            "--keepaspect=yes", "--monitorpixelaspect=1", "--video-unscaled=no", "--panscan=0",
            "--video-zoom=0", "--video-pan-x=0", "--video-pan-y=0",
            "--no-osc", "--osd-level=0", "--input-default-bindings=no",
            "--input-terminal=no", "--keep-open=no", "--idle=no",
            "--audio-display=no", "--pause=yes", "--hwdec=no", "--framedrop=vo",
            "--video-sync=audio", "--volume=%s" % max(0, min(100, volume)),
            "--input-ipc-server=" + ipc_path] + mode + ["--", movie]


class PlaybackState:
    def __init__(self):
        self.video = False
        self.position = None
        self.end_reason = None
        self.error = None
        self.parameters = None
        self.display = None

    def accept(self, message):
        if message.get("event") == "property-change":
            if message.get("name") == "video-out-params" and message.get("data"):
                self.video = True
                self.parameters = message["data"]
            if message.get("name") == "osd-dimensions" and message.get("data"):
                self.display = message["data"]
            if message.get("name") == "time-pos" and isinstance(message.get("data"), (int, float)):
                self.position = message["data"]
        if message.get("event") == "end-file":
            self.end_reason = message.get("reason")
            self.error = message.get("file_error") or message.get("error")

    def outcome(self, returncode, skipped):
        if skipped:
            return True
        if returncode == 0 and self.video and self.end_reason == "eof":
            return False
        return None


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


def play(player, movie, modes, env, volume, poll_skip, log, log_file):
    """Return False=EOF, True=user skipped, None=failed (use Ren'Py fallback).

    MPV owns the audio clock; Python only supervises exit, input and failures.
    A zero exit code alone is insufficient: require video and end-file EOF.
    """
    with tempfile.TemporaryDirectory(prefix="ksre-mpv-") as temp_dir:
        for attempt, mode in enumerate(modes):
            ipc_path = os.path.join(temp_dir, "ipc%d" % attempt)
            state = PlaybackState()
            connection = None
            skipped = False
            buffer = b""
            started = time.monotonic()
            last_progress = started
            last_position = None
            next_report = 0.0
            geometry_logged = False
            log("MPV opening %s using %s" % (movie, " ".join(mode) or "desktop auto"))
            with open(log_file, "ab", buffering=0) as output:
                output.write(("\nMPV attempt: %s\n" % mode).encode("utf-8"))
                process = subprocess.Popen(command(player, movie, ipc_path, mode, volume),
                                           env=env, stdin=subprocess.DEVNULL,
                                           stdout=output, stderr=subprocess.STDOUT)
                try:
                    while True:
                        now = time.monotonic()
                        if connection is None:
                            candidate = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                            candidate.settimeout(0.05)
                            try:
                                candidate.connect(ipc_path)
                                for index, prop in enumerate(("time-pos", "video-out-params", "osd-dimensions")):
                                    candidate.sendall((json.dumps({"command": ["observe_property", index, prop]}) + "\n").encode())
                                # Start paused so even short movies cannot finish
                                # before we subscribe to the EOF event.
                                candidate.sendall((json.dumps({"command": ["set_property", "pause", False]}) + "\n").encode())
                                candidate.setblocking(False)
                                connection = candidate
                                log("MPV IPC connected; playback unpaused")
                            except (OSError, socket.timeout):
                                candidate.close()
                        if connection is not None:
                            try:
                                chunk = connection.recv(65536)
                                buffer += chunk
                                while b"\n" in buffer:
                                    line, buffer = buffer.split(b"\n", 1)
                                    state.accept(json.loads(line.decode("utf-8")))
                                if len(buffer) > 1024 * 1024:
                                    raise ValueError("MPV IPC message too large")
                            except (BlockingIOError, socket.timeout):
                                pass
                        if state.position is not None and state.position != last_position:
                            last_position = state.position
                            last_progress = now
                            if state.video and state.position >= next_report:
                                log("MPV video active at %.1fs" % state.position)
                                next_report = state.position + 15.0
                        if not geometry_logged and state.parameters and state.display:
                            log("MPV geometry: video=%s screen=%s" % (state.parameters, state.display))
                            geometry_logged = True
                        if process.poll() is not None:
                            break
                        if poll_skip():
                            skipped = True
                            if connection is not None:
                                try:
                                    connection.sendall(b'{"command":["quit",0]}\n')
                                except OSError:
                                    pass
                            stop_process(process)
                            break
                        if not state.video and now - started > 15:
                            log("MPV did not initialize video within 15s")
                            break
                        if now - last_progress > 30:
                            log("MPV playback clock stalled for 30s")
                            break
                        time.sleep(0.02)
                except Exception as exc:
                    log("MPV supervision failed: %s: %s" % (type(exc).__name__, exc))
                    raise
                finally:
                    stop_process(process)
                    log("MPV process stopped: exit=%s" % process.returncode)
                    if connection is not None:
                        connection.close()
                outcome = state.outcome(process.returncode, skipped)
                log("MPV result: exit=%s reason=%s video=%s skipped=%s error=%s" % (
                    process.returncode, state.end_reason, state.video, skipped, state.error))
                if outcome is not None:
                    return outcome
                # Don't replay the beginning through every VO after a mid-movie failure.
                if state.video and state.position is not None and state.position > 2:
                    break
    return None
