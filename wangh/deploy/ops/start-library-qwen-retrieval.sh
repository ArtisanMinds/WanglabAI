#!/usr/bin/env bash
set -euo pipefail

runtime=/home/SATA/WanglabAI/library-development
cd /home/wanglab/member/WanglabAI
set -a
source "$runtime/.env"
set +a
export PYTHONPATH="$runtime/runtime-qwen-retrieval:$PWD/backend"
export HF_HOME="$runtime/cache/huggingface"
export CUDA_VISIBLE_DEVICES=0
export TOKENIZERS_PARALLELISM=false
export LIBRARY_SEMANTIC_MEMORY_MIB=13312
exec "$runtime/runtime/bin/python" -m open_webui.utils.library.semantic_runtime serve \
  --embed-profile qwen3-4b --models-root "$runtime/data/library/models" --host 172.17.0.1 --port 5178 \
  --rerank-url http://172.17.0.1:5176 --idle-seconds 60
