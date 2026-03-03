#!/bin/bash

set -euo pipefail

ROOT_DIR="/tmp/mem0ai-mem0/openmemory"
LEARNER_ID_VALUE="${LEARNER_ID:-asu_demo_user_001}"

if [ ! -d "$ROOT_DIR" ]; then
  echo "Missing OpenMemory checkout at $ROOT_DIR"
  echo "Clone https://github.com/mem0ai/mem0 to /tmp/mem0ai-mem0 first."
  exit 1
fi

if [ -z "${OPENAI_API_KEY:-}" ]; then
  echo "OPENAI_API_KEY is required to start local OpenMemory."
  exit 1
fi

cd "$ROOT_DIR"
USER="$LEARNER_ID_VALUE" bash run.sh
