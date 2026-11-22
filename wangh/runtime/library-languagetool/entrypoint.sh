#!/bin/bash
set -euo pipefail

java -Xms64m -Xmx1536m -XX:ActiveProcessorCount=4 \
    -cp /opt/languagetool/languagetool-server.jar org.languagetool.server.HTTPServer \
    --port 8081 --config /opt/library-languagetool/languagetool.properties &
language_tool=$!
python3 /opt/library-languagetool/server.py &
wrapper=$!

stop_children() {
    kill "$language_tool" "$wrapper" 2>/dev/null || true
    wait "$language_tool" "$wrapper" 2>/dev/null || true
}
trap stop_children EXIT
trap 'exit 0' TERM INT

# Restart the service as a unit if either of its processes exits.
wait -n "$language_tool" "$wrapper"
exit 1
