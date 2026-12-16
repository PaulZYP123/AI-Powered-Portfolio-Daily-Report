#!/bin/bash
set -euo pipefail
exec sudo -n docker exec -t -e 'JAVA_TOOL_OPTIONS=--enable-preview --enable-native-access=ALL-UNNAMED -Dorg.jline.terminal.dumb=true' equity-hive /opt/hive/bin/beeline -u jdbc:hive2://localhost:10000/equity -n hive --silent=true --showHeader=true --outputformat=tsv2 "$@"
