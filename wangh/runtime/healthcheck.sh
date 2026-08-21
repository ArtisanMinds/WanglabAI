#!/bin/sh
set -eu

case "${WANGLAB_ROLE:-webui}" in
  terminals)
    exec curl --silent --fail http://127.0.0.1:3000/health >/dev/null
    ;;
  agent|executor|dsh-worker)
    exec curl --silent --fail http://127.0.0.1:8000/health >/dev/null
    ;;
  webui)
    exec curl --silent --fail http://127.0.0.1:8080/health >/dev/null
    ;;
  all)
    curl --silent --fail http://127.0.0.1:3000/health >/dev/null
    exec curl --silent --fail http://127.0.0.1:8080/health >/dev/null
    ;;
  *)
    echo "unknown WANGLAB_ROLE: ${WANGLAB_ROLE:-}" >&2
    exit 1
    ;;
esac
