# Learner Link — Claude Code Guide

## Project overview
Learner Link is a **portable learner memory** platform. A FastAPI backend stores a student's learning signals in PostgreSQL (with pgvector), exposes them via an MCP server, and serves a vanilla JS single-page app for chat and memory management.

## Running the app
```bash
# Start the web server (port 8090)
python -m backend --port 8090

# Start the MCP server for Claude Desktop (port 8091)
python -m backend.mcp_server

# Both together
python -m backend --port 8090 & python -m backend.mcp_server
```

Requires `.env` in the project root — see `.env.example` for required vars.

## Key architecture

```
frontend (vanilla JS SPA)
    ↓ HTTP
backend (FastAPI, port 8090)
    ├── routes/chat.py       — chat endpoint, context fetch, extraction trigger
    ├── routes/memory.py     — CRUD + search for memory_records
    ├── routes/wallet.py     — connected app grants
    ├── routes/canvas.py     — Canvas LMS sync trigger
    ├── agents/
    │   ├── extraction_agent.py   — LLM extracts signals from chat/canvas
    │   └── curator_agent.py      — decides insert/merge/supersede/discard
    ├── services/
    │   ├── search.py         — hybrid RRF search (vector + full-text)
    │   ├── embeddings.py     — text → pgvector embeddings via CreateAI
    │   └── canvas_sync.py    — Canvas LMS sync (pages, files, quizzes, discussions)
    └── mcp_server.py         — FastMCP HTTP server + raw MCP stdio for Claude Desktop
```

## Memory model
Signals stored in `memory_records`:

| Field | Values |
|---|---|
| `signal_type` | `gap`, `mastery`, `preference`, `fact`, `goal` |
| `subject` | `{topic, course_ref, domain}` JSONB |
| `confidence` | 0.0–1.0 |
| `durability` | `persistent`, `long`, `medium` |
| `source` | `chat_session`, `canvas_sync`, `manual`, etc. |
| `status` | `active` (others exist but chat only shows active) |

Chat extraction only saves signals with **confidence ≥ 0.6**, max **4 per exchange**. Low-value exchanges (greetings, generic questions) produce zero signals.

## Chat flow
1. User sends message → `POST /api/chat`
2. `_fetch_context()` calls MCP tool functions directly against DB (`search_all_memory`, optionally `get_weak_areas`, `get_upcoming_deadlines`)
3. Context bundled into system prompt → single call to CreateAI API
4. Response returned to frontend
5. Background thread: `ExtractionAgent.process_queue()` extracts signals → `MemoryCuratorAgent` curates → `memory_records`

## LLM provider
CreateAI (ASU's LLM gateway, `api-main.aiml.asu.edu/query`).
- Default model: `openai`/`gpt4o`, falls back to `aws`/`claude3_5_sonnet`, then `openai`/`gpt4o_mini`
- Token from `CREATEAI_TOKEN` env var

## MCP tools exposed
- `search_all_memory(query, limit)` — hybrid search over memory + canvas
- `get_learner_signals(signal_type, topic, limit)` — fetch active signals
- `get_weak_areas(limit)` — gap signals + low-scoring assessments
- `get_upcoming_deadlines(days)` — canvas assignments due soon
- `store_observation(content, signal_type, topic, confidence)` — write to memory
- `search_canvas(query, limit)` — canvas content only
- `get_course_outline(course_id)` — module structure
- `search_assessment_history(query, limit)` — quiz/exam results

## Claude Desktop integration
Config already written to `~/Library/Application Support/Claude/claude_desktop_config.json`.
MCP server entry: `.venv/bin/python3 -m backend.mcp_server --stdio`
All env vars passed inline — no shell script needed.

## Important conventions
- **Hard deletes only** — `DELETE /api/memory/records/{id}` and `DELETE /api/memory/records` are permanent, no soft delete
- **No memory mention in UI** — users see "How can I help?" not "memory" or "signals"
- **Signal filter chips**: gap · mastery · preference · fact · goal (always shown even if empty)
- **Tool chips hidden** — response meta only shows signal type chips when memory was actually used
- **Dark theme** — sidebar `#171717`, main `#212121`, cards `#2c2c2c`, input `#2f2f2f`
- Dashboard and Courses views are "Coming soon" placeholders
