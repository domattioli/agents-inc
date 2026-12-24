#!/bin/bash
# usage: winpy.sh <args to python.exe>; runs Windows CPython 3.11.9 under wine, in the current folder
S=/tmp/claude-0/s/879253029156/scratchpad/a8
exec env -i PATH=/usr/bin:/bin HOME=$S/whome WINEPREFIX=$S/wpfx WINEDEBUG=-all WINEDLLOVERRIDES="mscoree,mshtml=" LANG=C.UTF-8 WINEPATH="Z:${S//\//\\}\\mingit\\cmd" PYTHONPATH="${WPP:-.}" /usr/lib/wine/wine64 $S/winpy/python/python.exe "$@"
