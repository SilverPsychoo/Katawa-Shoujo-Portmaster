# Optional MPV videos and handheld controls

Copy the `katawashoujo` directory into your installed Ports directory, merging
it with the user-supplied game. Copy the game launcher to your firmware's Ports
launcher directory (or ports_scripts). The root katawashoujo.gptk is also
provided for the original package layout; the launcher explicitly loads
ports/katawashoujo/katawashoujo.gptk.

Controls match KSRE: A confirms/advances, B and Start open/back out of the game
menu, Select and L1 roll back, R1 advances history, X holds Ctrl to skip, Y
hides/shows the UI. D-pad/left stick navigate with repeat; right stick moves
the mouse. L2/R2 send Home/End; L3/R3 send Space/Enter.

MPV must already be installed for external cutscenes. An installed FFmpeg
with libx264/AAC prepares all pending videos together before the splash/menu.
The English progress screen shows a percentage and allows continuing with
existing files. Cached launches and cutscenes do not open preparation dialogs.
The R36S profile uses a 640x480 canvas at 24 FPS, preserving source proportions.
16:9 content uses the full width with top/bottom bars. Original sources remain.

Optional PC batch: tools/prepare_videos_mpv.cmd (Python 3 plus FFmpeg).
Set PM_AUTO_PREPARE_VIDEOS=0 to disable preparation, PM_VIDEO_BACKEND=renpy
for the internal player, or PM_MPV_BIN / PM_FFMPEG_BIN for custom executables.
Logs: log.txt and mpv-video.log, plus Ren'Py's traceback.txt when present.

The MPV route was confirmed by the user in KSRE on R36S. The adapter and
mapping for normal KS still require controller/playthrough testing before
acceptance. Movie displayables/credits and custom-timed/looped calls retain
Ren'Py playback. See PORTING-LICENSE.txt for the new porting code's MIT license.
