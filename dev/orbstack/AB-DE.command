#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"
orbctl run -m ab-desktop -w / sh -ec '
    systemctl --user start ab-desktop.service
    for i in $(seq 1 80); do
        if test -S "$XDG_RUNTIME_DIR/ab-view/ws" && test -S "$XDG_RUNTIME_DIR/ab-view/rfb" && pgrep -u "$(id -u)" -x niri >/dev/null; then exit 0; fi
        sleep .15
    done
    echo "虚拟输出尚未启动，请检查 ab-desktop.service 日志。" >&2
    exit 1
'
if curl -fsS --noproxy '*' http://127.0.0.1:17843/ 2>/dev/null | grep -q '<title>AB DE · OrbStack</title>'; then
    exec open http://127.0.0.1:17843/
fi
cache=../../target/orbstack
if [ ! -f "$cache/core/rfb.js" ] || [ ! -d "$cache/vendor/pako" ]; then
    mkdir -p "$cache"
    orbctl run -m ab-desktop -w /usr/share/novnc tar cf - core vendor | tar xf - -C "$cache"
fi
exec python3 viewer.py --open
