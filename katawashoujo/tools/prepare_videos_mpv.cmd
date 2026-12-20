@echo off
setlocal
set "GAME_DIR=%~1"
set "PAUSE_AT_END=0"
if not defined GAME_DIR (
    set "GAME_DIR=%~dp0..\game"
    set "PAUSE_AT_END=1"
)
where py >nul 2>nul
if not errorlevel 1 (
    py -3 "%~dp0prepare_videos_mpv.py" "%GAME_DIR%"
) else (
    python "%~dp0prepare_videos_mpv.py" "%GAME_DIR%"
)
set "RESULT=%ERRORLEVEL%"
if "%PAUSE_AT_END%"=="1" pause
exit /b %RESULT%
