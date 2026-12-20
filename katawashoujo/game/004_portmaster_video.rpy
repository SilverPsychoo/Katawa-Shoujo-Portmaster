# Route cutscenes through a visible Movie displayable. The PortMaster ARM
# runtime can play the audio while its legacy fullscreen path remains black.
init 998 python:
    import os as _pm_video_os
    import time as _pm_video_time
    import renpy.audio.audio as _pm_audio_module
    import renpy.display.video as _pm_video_module

    config.mipmap_movies = False

    try:
        _pm_video_fps = int(_pm_video_os.environ.get("PM_VIDEO_FPS", "12"))
    except (TypeError, ValueError):
        _pm_video_fps = 12
    _pm_video_fps = max(10, min(30, _pm_video_fps))

    def _pm_video_log(message):
        _pm_message = "[KS PortMaster] Video: %s" % message
        print(_pm_message, flush=True)
        try:
            renpy.log(_pm_message)
        except Exception:
            pass

    # Video uses audio as its clock. Dropping frames that are already late is
    # essential on the RK3326; otherwise Ren'Py tries to display the backlog
    # and the picture falls farther behind while the soundtrack stays normal.
    def _pm_movie_ensure_channel(self, name):
        if name is None or renpy.audio.music.channel_defined(name):
            return

        renpy.audio.music.register_channel(
            name,
            renpy.config.movie_mixer,
            loop=True,
            stop_on_mute=False,
            movie=True,
            framedrop=True,
            force=True,
        )

    Movie.ensure_channel = _pm_movie_ensure_channel

    # The legacy cutscene path uses the pre-registered movie channel, so force
    # that channel to use the same real-time frame-dropping policy as well.
    renpy.audio.music.register_channel(
        "movie",
        renpy.config.movie_mixer,
        loop=False,
        stop_on_mute=False,
        movie=True,
        framedrop=True,
        force=True,
    )

    # Movie images declared by the game (the five ending-credit movies) may
    # have already created automatic channels before this late compatibility
    # block runs. Upgrade those existing channels too.
    for _pm_channel_name in tuple(_pm_audio_module.channels):
        if not isinstance(_pm_channel_name, str):
            continue
        if not _pm_channel_name.startswith("_movie_"):
            continue
        renpy.audio.music.register_channel(
            _pm_channel_name,
            renpy.config.movie_mixer,
            loop=True,
            stop_on_mute=False,
            movie=True,
            framedrop=True,
            force=True,
        )

    # Force a redraw while a Movie is visible. The decoder normally requests
    # this itself, but that notification is unreliable with this ARM build.
    _pm_original_movie_render = Movie.render

    def _pm_movie_render(self, width, height, st, at):
        _pm_render = _pm_original_movie_render(self, width, height, st, at)
        renpy.display.render.redraw(self, 1.0 / float(_pm_video_fps))
        return _pm_render

    Movie.render = _pm_movie_render

    # Record whether Ren'Py is actually receiving decoded surfaces. This is
    # intentionally rate-limited so a failed movie cannot flood log.txt.
    _pm_original_get_movie_texture = _pm_video_module.get_movie_texture
    _pm_video_probe = {}

    def _pm_get_movie_texture(channel, mask_channel=None, side_mask=False, mipmap=None):
        _pm_texture, _pm_new = _pm_original_get_movie_texture(
            channel, mask_channel, side_mask, mipmap)

        try:
            _pm_filename = renpy.audio.music.get_playing(channel)
        except Exception:
            _pm_filename = None

        if _pm_filename:
            _pm_key = (channel, str(_pm_filename))
            _pm_state = _pm_video_probe.setdefault(_pm_key, {
                "polls": 0,
                "frame_logged": False,
                "empty_logged": False,
                "new_frames": 0,
                "last_new_time": None,
                "stall_logged": False,
            })
            _pm_state["polls"] += 1

            if _pm_new and _pm_texture is not None:
                _pm_state["new_frames"] += 1
                _pm_state["last_new_time"] = _pm_video_time.monotonic()

            if _pm_new and _pm_texture is not None and not _pm_state["frame_logged"]:
                try:
                    _pm_size = _pm_texture.get_size()
                except Exception:
                    _pm_size = ("unknown", "unknown")
                _pm_video_log("decoded frame %sx%s from %s" % (
                    _pm_size[0], _pm_size[1], _pm_filename))
                _pm_state["frame_logged"] = True
            elif (
                _pm_texture is None
                and _pm_state["polls"] >= _pm_video_fps
                and not _pm_state["empty_logged"]
            ):
                _pm_video_log("no decoded frame after %s redraws from %s" % (
                    _pm_video_fps, _pm_filename))
                _pm_state["empty_logged"] = True

            _pm_last_new = _pm_state["last_new_time"]
            if (
                _pm_state["frame_logged"]
                and _pm_last_new is not None
                and not _pm_new
                and not _pm_state["stall_logged"]
                and (_pm_video_time.monotonic() - _pm_last_new) >= 2.0
            ):
                _pm_video_log(
                    "decoder stopped delivering frames after %s surfaces from %s" % (
                        _pm_state["new_frames"], _pm_filename))
                _pm_state["stall_logged"] = True

        return _pm_texture, _pm_new

    _pm_video_module.get_movie_texture = _pm_get_movie_texture

    # The original cutscene function still owns timing, skip controls, loops
    # and music. Showing a Movie for the same channel makes Ren'Py use the
    # displayable rendering path, which is the path proven to produce images
    # on this ARM runtime.
    _pm_original_movie_cutscene = renpy.movie_cutscene

    def _pm_movie_cutscene(filename, delay=None, loops=0, stop_music=True):
        _pm_video_module.texture.pop("movie", None)
        for _pm_probe_key in list(_pm_video_probe):
            if _pm_probe_key[0] == "movie":
                del _pm_video_probe[_pm_probe_key]

        # Use the game's virtual size here. Ren'Py scales that scene to the
        # 640x480 drawable selected by the launcher.
        _pm_width = int(renpy.config.screen_width)
        _pm_height = int(renpy.config.screen_height)
        _pm_movie = Movie(
            channel="movie",
            size=(_pm_width, _pm_height),
            loop=False,
        )
        _pm_canvas = Composite(
            (_pm_width, _pm_height),
            (0, 0), Solid("#000"),
            (0, 0), _pm_movie,
        )

        renpy.show(
            "_pm_cutscene",
            what=_pm_canvas,
            zorder=100000,
            transient=True,
        )
        _pm_video_log("starting displayable cutscene %s" % filename)

        try:
            return _pm_original_movie_cutscene(
                filename,
                delay=delay,
                loops=loops,
                stop_music=stop_music,
            )
        finally:
            renpy.hide("_pm_cutscene")
            _pm_video_log("finished displayable cutscene %s" % filename)

    renpy.movie_cutscene = _pm_movie_cutscene
    _pm_video_log("displayable compatibility enabled (%s FPS redraw, frame dropping)" % (
        _pm_video_fps,))
