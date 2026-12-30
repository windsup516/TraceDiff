#!/bin/sh
# Double-click on macOS. A free loopback port avoids collisions with other local tools.
set -eu
cd "$(dirname "$0")"
for python in /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
  if "$python" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    exec "$python" -m tracediff demo --port 0
  fi
done
echo 'TraceDiff needs Python 3.10+ / 请先安装 Python 3.10 或以上版本。'
exit 2
