#!/bin/bash
# MCP stdio entry point for Claude Desktop.
# Uses absolute paths — Claude Desktop runs with a minimal PATH.

set -a
source /Users/alexababu/Documents/Projects/learner-link-memory-protocol/.env
set +a

export PYTHONPATH=/Users/alexababu/Documents/Projects/learner-link-memory-protocol

exec /Users/alexababu/Documents/Projects/learner-link-memory-protocol/.venv/bin/python3 \
  -m backend.mcp_server --stdio
