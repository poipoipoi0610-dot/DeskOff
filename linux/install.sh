#!/bin/sh
set -eu
src=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
bin="$HOME/.local/bin/deskoff"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$(dirname "$bin")" "$apps"
install -m 755 "$src/deskoff" "$bin"
# Desktop Entry Exec has its own quoting rules, including a literal %%.
python3 - "$bin" "$apps/deskoff.desktop" <<'PY'
import sys
from pathlib import Path
path = sys.argv[1].replace('%', '%%')
for ch in ('\\', '"', chr(36), chr(96)):
    path = path.replace(ch, '\\' + ch)
escaped = path.replace('\\', '\\\\')
Path(sys.argv[2]).write_text(
    '[Desktop Entry]\nType=Application\nName=DeskOff 下班关屏\n'
    f'Exec="{escaped}"\nIcon=video-display\nTerminal=true\nCategories=Utility;\n',
    encoding='utf-8')
PY
printf '%s\n' "已安装，可从应用菜单打开 DeskOff。命令行入口为 $bin"
