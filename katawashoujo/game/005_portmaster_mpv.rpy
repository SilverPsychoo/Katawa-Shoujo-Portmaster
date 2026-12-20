# MPV is an alternative for standalone cutscenes; Movie sprites/credits keep
# the existing Ren'Py route. All device operations run on the main thread.
# Independent styles avoid KSRE's menu-button images, positions and translations.
style pm_setup_text is default:
    font "DejaVuSans.ttf"
    color "#e8edf8"
    outlines []
    text_align 0.5
    layout "subtitle"
    xmaximum int(config.screen_width * 0.82)
style pm_setup_button is default:
    background Solid("#263449")
    hover_background Solid("#3a5475")
    padding (20, 12)
    xalign 0.5
style pm_setup_button_text is pm_setup_text:
    hover_color "#ffffff"
style pm_setup_bar is default:
    left_bar Solid("#64c4b1")
    right_bar Solid("#263449")
    thumb None
    thumb_shadow None
    left_gutter 0
    right_gutter 0

screen _pm_video_preparation(job):
    modal True
    zorder 100000
    add Solid("#101722")
    vbox:
        align (0.5, 0.5)
        xsize int(config.screen_width * 0.82)
        spacing int(config.screen_height * 0.035)
        text "Preparing videos":
            style "pm_setup_text"
            substitute False
            size int(config.screen_height * 0.065)
            xalign 0.5
        text ("%d%%  |  %d of %d ready" % (job.percent, job.completed, job.total)):
            style "pm_setup_text"
            substitute False
            size int(config.screen_height * 0.044)
            xalign 0.5
        bar:
            style "pm_setup_bar"
            value StaticValue(job.percent, 100)
            xfill True
            ysize int(config.screen_height * 0.025)
        text job.current:
            style "pm_setup_text"
            substitute False
            size int(config.screen_height * 0.032)
            xalign 0.5
        text job.message:
            style "pm_setup_text"
            substitute False
            size int(config.screen_height * 0.036)
            xalign 0.5
        text "One-time setup. Completed videos are saved on the SD card.":
            style "pm_setup_text"
            substitute False
            size int(config.screen_height * 0.032)
            xalign 0.5
        textbutton ("Continue" if job.done.is_set() else "Continue with existing videos"):
            style "pm_setup_button"
            text_style "pm_setup_button_text"
            text_size int(config.screen_height * 0.036)
            action (Return(True) if job.done.is_set() else Function(job.cancelled.set))
    key "game_menu" action Function(job.cancelled.set)
    key "rollback" action NullAction()
    timer 0.2 repeat True action If(job.done.is_set() and not job.error, Return(True), Function(renpy.restart_interaction))

init 999 python:
    import os as _pm_mpv_os
    import time as _pm_mpv_time
    import traceback as _pm_mpv_traceback
    import pygame_sdl2 as _pm_mpv_pygame
    import pm_video as _pm_mpv
    import pm_prepare as _pm_prepare_module

    _pm_builtin_cutscene = renpy.movie_cutscene
    _pm_mpv_mode = _pm_mpv_os.environ.get("PM_VIDEO_BACKEND", "auto")
    _pm_mpv_player = _pm_mpv.find_player(_pm_mpv_os.environ)
    _pm_mpv_env = _pm_mpv.player_environment(_pm_mpv_os.environ)
    _pm_mpv_outputs = None
    _pm_auto_preparer = _pm_prepare_module.AutoPreparer(
        config.gamedir, _pm_mpv_os.environ.get("PM_PORT_DIR", config.basedir), _pm_mpv_env)
    _pm_log_path = _pm_mpv_os.path.join(
        _pm_mpv_os.environ.get("PM_PORT_DIR", config.basedir), "mpv-video.log")

    def _pm_mpv_log(message):
        _pm_video_log(message)
        # Include the parent process in the same file as MPV. Closing each
        # write preserves the last completed stage if SDL/GL crashes natively.
        try:
            with open(_pm_log_path, "a", encoding="utf-8") as _pm_log:
                _pm_log.write("[Ren'Py %s] %s\n" % (_pm_mpv_time.strftime("%H:%M:%S"), message))
        except OSError:
            pass

    def _pm_prepare_startup():
        # Called by _start_store before the splash screen/menu, once per process.
        # Replays/new games never add a second preparation screen.
        if (renpy.session.get("pm_video_setup_started") or not _pm_mpv_player
                or _pm_mpv_mode == "renpy"
                or _pm_mpv_os.environ.get("PM_AUTO_PREPARE_VIDEOS", "1") == "0"):
            return
        renpy.session["pm_video_setup_started"] = True
        _pm_width = int(_pm_mpv_os.environ.get("PM_SCREEN_WIDTH", config.physical_width or 640))
        _pm_height = int(_pm_mpv_os.environ.get("PM_SCREEN_HEIGHT", config.physical_height or 480))
        _pm_job = _pm_auto_preparer.begin_all((_pm_width, _pm_height))
        # Inventory reads only file metadata/RPA indexes. Cached starts do not
        # open a screen, even if the worker takes longer than a UI frame.
        _pm_job.planned.wait()
        if _pm_job.needs_work or _pm_job.error:
            _pm_mpv_log("startup video setup: %s pending" % (_pm_job.total - _pm_job.completed))
            if not renpy.display.interface.started:
                renpy.display.interface.start()
            try:
                renpy.call_screen("_pm_video_preparation", job=_pm_job)
            finally:
                if not _pm_job.done.is_set():
                    _pm_job.cancelled.set()
                    _pm_job.thread.join(timeout=3)
        if _pm_job.error:
            _pm_mpv_log("startup video setup: " + _pm_job.error)
        for _pm_error in _pm_job.errors:
            _pm_mpv_log("startup video setup detail: " + _pm_error)
        _pm_mpv_log("startup video setup: %d/%d ready" % (_pm_job.completed, _pm_job.total))

    config.start_callbacks.append(_pm_prepare_startup)

    def _pm_mpv_cutscene(filename, delay=None, loops=0, stop_music=True):
        global _pm_mpv_outputs
        _pm_path = _pm_mpv.find_movie(config.gamedir, filename)
        # KSRE's cinema calls stop_music=False after fading the music channel
        # to zero. It is safe to suspend that silent track during the handoff.
        _pm_music_silent = (_pm_audio_module.get_channel("music").context.secondary_volume <= 0)
        # Preserve calls that require audible simultaneous music or custom timing.
        if (_pm_mpv_mode == "renpy" or not _pm_mpv_player or not isinstance(filename, str)
                or delay is not None or loops != 0 or (not stop_music and not _pm_music_silent)):
            _pm_video_log("Ren'Py fallback for %s (MPV unavailable or unsupported call)" % filename)
            return _pm_builtin_cutscene(filename, delay, loops, stop_music)

        try:
            _pm_mpv_log("adapter 1.5.0 starting %s -> %s" % (filename, _pm_path))
            if _pm_mpv_outputs is None:
                _pm_mpv_outputs = _pm_mpv.output_modes(_pm_mpv_player, _pm_mpv_env, _pm_mpv_log)
            if not _pm_mpv_outputs:
                raise RuntimeError("MPV has no supported DRM video output")
        except Exception as _pm_exc:
            _pm_mpv_log("MPV preflight failed: %s" % _pm_exc)
            return _pm_builtin_cutscene(filename, delay, loops, stop_music)

        # KSRE's splash movie can precede the first interaction because the
        # port disables the startup performance test. Complete Interface.start
        # before any handoff: set_mode alone leaves started=False, so opening
        # the menu later calls set_mode again with an existing draw object and
        # Ren'Py 8.3.4 raises "cannot unpack non-iterable SWDraw object".
        _pm_interface = renpy.display.interface
        if not _pm_interface.started:
            _pm_mpv_log("handoff: completing initial Ren'Py interface startup")
            _pm_interface.start()

        if not _pm_path:
            _pm_mpv_log("no loose movie available; using Ren'Py archive playback")
            return _pm_builtin_cutscene(filename, delay, loops, stop_music)

        # Keep SDL joystick initialized while releasing the video subsystem.
        # GPTOKEYB still watches the live Ren'Py PID. Read physical buttons here
        # because MPV's DRM output has no window to receive keyboard events.
        _pm_joysticks = []
        _pm_background_input = _pm_mpv_os.environ.get("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS")
        _pm_mpv_os.environ["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = "1"
        _pm_joystick_was_init = _pm_mpv_pygame.joystick.get_init()
        try:
            _pm_mpv_pygame.joystick.init()
            for _pm_index in range(_pm_mpv_pygame.joystick.get_count()):
                _pm_joy = _pm_mpv_pygame.joystick.Joystick(_pm_index)
                _pm_joy.init()
                _pm_joysticks.append(_pm_joy)
        except Exception as _pm_exc:
            _pm_mpv_log("MPV controller setup: %s" % _pm_exc)

        _pm_input = {"released": False, "start": _pm_mpv_time.monotonic()}
        def _pm_poll_skip():
            _pm_mpv_pygame.event.get()
            _pm_pressed = any(
                joy.get_button(button)
                for joy in _pm_joysticks for button in range(joy.get_numbuttons()))
            if not _pm_pressed:
                _pm_input["released"] = True
            return (_pm_pressed and _pm_input["released"]
                    and _pm_mpv_time.monotonic() - _pm_input["start"] > 0.75)

        _pm_volume = 100.0
        for _pm_mixer in set(("main", config.movie_mixer)):
            if preferences.mute.get(_pm_mixer, False):
                _pm_volume = 0.0
            else:
                _pm_volume *= preferences.volumes.get(_pm_mixer, 1.0)

        _pm_result = None
        _pm_audio_closed = False
        _pm_display_closed = False
        _pm_audio_saved = []
        try:
            _pm_mpv_log("handoff: stopping Ren'Py audio")
            # Stop the audio worker before releasing the ALSA device. Save
            # looping tracks so normal gameplay music resumes afterward.
            _pm_audio_module.pause_all()
            for _pm_channel in _pm_audio_module.all_channels:
                _pm_audio_saved.append((_pm_channel, list(_pm_channel.loop),
                                        _pm_channel.get_playing(), _pm_channel.get_pos()))
            _pm_audio_closed = True
            _pm_audio_module.quit()
            _pm_mpv_log("handoff: releasing renderer")
            _pm_interface.kill_textures()
            if renpy.display.draw is not None:
                renpy.display.draw.quit()
            renpy.display.draw = None
            _pm_display_closed = True
            _pm_mpv_log("handoff: closing SDL video")
            _pm_mpv_pygame.display.quit()
            _pm_mpv_log("handoff: starting MPV")
            _pm_result = _pm_mpv.play(
                _pm_mpv_player, _pm_path, _pm_mpv_outputs, _pm_mpv_env,
                _pm_volume, _pm_poll_skip, _pm_mpv_log, _pm_log_path)
        except Exception as _pm_exc:
            _pm_mpv_log("MPV failed: %s\n%s" % (_pm_exc, _pm_mpv_traceback.format_exc()))
        finally:
            # Restoration errors must surface instead of continuing with a
            # broken GL context. They will be recorded in Ren'Py's traceback.
            try:
                if _pm_display_closed:
                    _pm_mpv_log("restore: initializing SDL video")
                    _pm_mpv_pygame.display.init()
                    _pm_mpv_log("restore: recreating Ren'Py renderer")
                    _pm_interface.set_mode()
                    _pm_interface.display_reset = True
                    _pm_interface.force_redraw = True
                    _pm_interface.restart_interaction = True
                    _pm_mpv_log("restore: renderer ready")
            except Exception:
                _pm_mpv_log("restore: display failed\n" + _pm_mpv_traceback.format_exc())
                raise
            finally:
                if _pm_audio_closed:
                    _pm_mpv_log("restore: initializing Ren'Py audio")
                    _pm_audio_module.init()
                    for _pm_channel, _pm_loop, _pm_playing, _pm_pos in _pm_audio_saved:
                        _pm_channel.actual_volume = None
                        # The newly opened device lost channel fades and panning.
                        # Apply them before enqueueing, particularly cinema's mute.
                        _pm_channel.set_secondary_volume(_pm_channel.context.secondary_volume, 0)
                        _pm_channel.set_pan(_pm_channel.context.pan, 0)
                        if _pm_loop:
                            if _pm_playing and "<" not in _pm_playing and _pm_pos is not None and _pm_pos >= 0:
                                _pm_channel.enqueue(["<from %.3f>%s" % (_pm_pos, _pm_playing)], loop=False)
                            _pm_channel.enqueue(_pm_loop, loop=True)
                _pm_audio_module.unpause_all()
                _pm_mpv_pygame.event.clear()
                if not _pm_joystick_was_init:
                    _pm_mpv_pygame.joystick.quit()
                if _pm_background_input is None:
                    _pm_mpv_os.environ.pop("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", None)
                else:
                    _pm_mpv_os.environ["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = _pm_background_input
            _pm_mpv_log("returned to Ren'Py after MPV")

        if _pm_result is None:
            _pm_mpv_log("MPV failed; retrying cutscene with Ren'Py")
            return _pm_builtin_cutscene(filename, delay, loops, stop_music)
        return _pm_result

    renpy.movie_cutscene = _pm_mpv_cutscene
    _pm_video_log("backend=%s mpv=%s" % (_pm_mpv_mode, _pm_mpv_player or "not found"))
