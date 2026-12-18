#!/usr/bin/env bash
# start the render API
set -e
export AMR_OUTPUT_DIR="${AMR_OUTPUT_DIR:-./renders}"
mkdir -p "$AMR_OUTPUT_DIR"
exec uvicorn amrender.api:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8000}"
