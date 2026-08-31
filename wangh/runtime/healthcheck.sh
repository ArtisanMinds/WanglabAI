#!/bin/sh
set -eu

case "${WANGLAB_ROLE:-webui}" in
  terminals)
    exec curl --silent --fail http://127.0.0.1:3000/health >/dev/null
    ;;
  webui)
    exec curl --silent --fail http://127.0.0.1:8080/health >/dev/null
    ;;
  control-plane)
    curl --silent --fail http://127.0.0.1:3000/health >/dev/null
    exec curl --silent --fail http://127.0.0.1:8080/health >/dev/null
    ;;
  *)
    echo "unknown control-plane role: ${WANGLAB_ROLE:-}" >&2
    exit 1
    ;;
esac
