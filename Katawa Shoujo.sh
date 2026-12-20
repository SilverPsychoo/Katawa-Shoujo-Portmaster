#!/bin/bash

XDG_DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}

if [ -d "/opt/system/Tools/PortMaster/" ]; then
  controlfolder="/opt/system/Tools/PortMaster"
elif [ -d "/opt/tools/PortMaster/" ]; then
  controlfolder="/opt/tools/PortMaster"
elif [ -d "$XDG_DATA_HOME/PortMaster/" ]; then
  controlfolder="$XDG_DATA_HOME/PortMaster"
else
  controlfolder="/roms/ports/PortMaster"
fi

source $controlfolder/control.txt
[ -f "${controlfolder}/mod_${CFW_NAME}.txt" ] && source "${controlfolder}/mod_${CFW_NAME}.txt"
get_controls
export PM_PLAYER_LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}"
export PM_PLAYER_LD_PRELOAD="${LD_PRELOAD:-}"
export PM_VIDEO_BACKEND="${PM_VIDEO_BACKEND:-auto}"
export PM_AUTO_PREPARE_VIDEOS="${PM_AUTO_PREPARE_VIDEOS:-1}"

# Variables
PORTEXEC="renpy/startRENPY"
GAMEDIR="/$directory/ports/katawashoujo"

cd "$GAMEDIR" || exit 1
export PM_PORT_DIR="$GAMEDIR"
export PYTHONUNBUFFERED=1
export PYTHONFAULTHANDLER=1

runtime="renpy_8.3.4"
if [ ! -f "$controlfolder/libs/${runtime}.squashfs" ]; then
  # Check for runtime if not downloaded via PM
  if [ ! -f "$controlfolder/harbourmaster" ]; then
    pm_message "This port requires the latest PortMaster to run, please go to https://portmaster.games/ for more info."
    sleep 5
    exit 1
  fi

  $ESUDO $controlfolder/harbourmaster --quiet --no-check runtime_check "${runtime}.squashfs"
fi



renpydir="$GAMEDIR/renpy"
gamefiles="$GAMEDIR/game"
renpy_runtime="$controlfolder/libs/${runtime}.squashfs"
$ESUDO mkdir -p "$renpydir"

$ESUDO umount "$renpydir/game" || true
$ESUDO umount "$renpydir" || true
$ESUDO mount "$renpy_runtime" "$renpydir" || exit 1
sleep 2
cleanup() {
  if [[ "${PM_CAN_MOUNT:-Y}" != "N" ]]; then
    $ESUDO umount "$renpydir/game" 2>/dev/null || true
    $ESUDO umount "$renpydir" 2>/dev/null || true
  fi
  pm_finish
}
trap cleanup EXIT
$ESUDO mount --bind "$gamefiles" "$renpydir/game" || exit 1

# Exports
export SDL_GAMECONTROLLERCONFIG="$sdl_controllerconfig"
export LD_LIBRARY_PATH="$GAMEDIR/libs:$LD_LIBRARY_PATH"
export PYTHONHOME=$GAMEDIR/renpy/lib/py3-linux-aarch64/../../
export PYTHONPATH="$gamefiles/portmaster-packages:$gamefiles/python-packages:$gamefiles${PYTHONPATH:+:$PYTHONPATH}"
export RENPY_DISABLE_JOYSTICK=1
export RENPY_LESS_MEMORY=1




# If using gl4es
if [ -f "${controlfolder}/libgl_${CFW_NAME}.txt" ]; then 
  source "${controlfolder}/libgl_${CFW_NAME}.txt"
else
  source "${controlfolder}/libgl_default.txt"
fi

if [[ "$LIBGL_FB" != "" ]]; then
  export SDL_VIDEO_GL_DRIVER="$GAMEDIR/gl4es/libGL.so.1"
  export SDL_VIDEO_EGL_DRIVER="$GAMEDIR/gl4es/libEGL.so.1"
fi

> "$GAMEDIR/log.txt" && exec > >(tee "$GAMEDIR/log.txt") 2>&1

pm_platform_helper "$GAMEDIR/renpy/lib/py3-linux-aarch64/startRENPY"
$GPTOKEYB "startRENPY" -c "$GAMEDIR/katawashoujo.gptk"  &
if bash "./$PORTEXEC"; then
  game_status=0
else
  game_status=$?
fi
echo "[KS Video] Ren'Py exit status: $game_status"
exit "$game_status"
