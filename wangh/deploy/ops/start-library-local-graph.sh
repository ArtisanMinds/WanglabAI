#!/usr/bin/env bash
set -euo pipefail

repo_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)
runtime_dir=${LIBRARY_DEVELOPMENT_DIR:-/home/SATA/WanglabAI/library-development}
if [[ -z ${LIBRARY_SEMANTIC_TOKEN:-} ]]; then
  LIBRARY_SEMANTIC_TOKEN=$(source "$runtime_dir/.env" && printf '%s' "$LIBRARY_SEMANTIC_TOKEN")
fi
export LIBRARY_SEMANTIC_TOKEN
export PYTHONPATH="$runtime_dir/runtime-qwen-retrieval:$repo_dir/backend"
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=1

exec "$runtime_dir/runtime/bin/python" "$repo_dir/backend/open_webui/utils/library/local_graph_runtime.py" \
  --models-root "$runtime_dir/data/library/models" --host 172.17.0.1 --port 5179
