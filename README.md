# Learner Link — Portable Learner Memory

A personalized AI learning assistant backed by a **portable memory store**. The system learns from every conversation and Canvas LMS interaction, building a structured profile of the student's knowledge, goals, and preferences — accessible from both the web app and directly through Claude Desktop via MCP.

---

## What it does

**Learner Link** gives students an AI assistant that actually remembers them. Instead of starting fresh every conversation, it maintains a structured memory of:

- What topics the student has mastered or is struggling with
- Their learning goals and preferences
- Facts about their background and course context

This memory is stored in a portable format and exposed via the **Model Context Protocol (MCP)** — meaning Claude Desktop, Claude Code, or any MCP-compatible AI can read and write to the same memory store.

---

## Architecture

```
┌─────────────────────────────────────────────────────┐
│                  Frontend (SPA)                      │
│   Ask Anything · My Memory · Connected Apps          │
└──────────────────────┬──────────────────────────────┘
                       │ HTTP
┌──────────────────────▼──────────────────────────────┐
│              FastAPI Backend (port 8090)              │
│                                                      │
│  /api/chat ──► context fetch ──► CreateAI LLM        │
│                    │                    │            │
│             MCP tool fns         background thread   │
│                    │                    │            │
│              PostgreSQL ◄─── ExtractionAgent         │
│              + pgvector ◄─── MemoryCuratorAgent      │
└──────────────────────┬──────────────────────────────┘
                       │ MCP (stdio / HTTP)
┌──────────────────────▼──────────────────────────────┐
│           Claude Desktop / Claude Code               │
│   search_all_memory · store_observation · etc.       │
└─────────────────────────────────────────────────────┘
```

---

## Memory model

Each memory record is a **signal** — a discrete, structured fact about the learner.

| Signal type | Meaning | Example |
|---|---|---|
| `gap` | Known knowledge gap | "Struggles with integration by parts" |
| `mastery` | Confirmed area of strength | "Strong grasp of linear algebra" |
| `preference` | Learning style or preference | "Prefers worked examples over theory" |
| `fact` | Stable personal fact | "CS major, second year" |
| `goal` | Explicit learning goal | "Wants to pass the calculus final" |

Each signal has: **confidence** (0–1), **durability** (how long it stays relevant), **evidence** (the quote that supports it), and **source**.

---

## Chat and memory extraction

When a user sends a message:

1. **Context fetch** — hybrid search (vector + full-text via RRF) pulls relevant memory signals and course content from the DB
2. **System prompt** — context is bundled into the LLM system prompt; the AI responds with awareness of what it already knows about the user
3. **LLM call** — sent to CreateAI API (ASU's gateway), defaulting to GPT-4o with automatic fallback
4. **Background extraction** — after response, `ExtractionAgent` uses an LLM to extract any new signals from the exchange, then `MemoryCuratorAgent` decides whether to insert, merge, supersede, or discard each one

**Extraction is selective.** Only saves signals with confidence ≥ 0.6, max 4 per exchange. Greetings, generic questions, and AI responses are ignored.

---

## MCP integration

The MCP server exposes the memory store to any MCP-compatible client:

| Tool | Description |
|---|---|
| `search_all_memory` | Hybrid search across memory + course content |
| `get_learner_signals` | Fetch active signals filtered by type or topic |
| `get_weak_areas` | Gap signals + low-scoring assessments |
| `store_observation` | Write a new observation to memory |
| `get_upcoming_deadlines` | Canvas assignments due soon |
| `search_canvas` | Search course content only |

### Connect Claude Desktop

The MCP server is pre-configured for Claude Desktop. Quit and reopen Claude Desktop — it will auto-start the MCP server and connect. You can then ask Claude Desktop things like:

- *"What do you know about me?"*
- *"What topics am I struggling with?"*
- *"Remember that I'm preparing for a machine learning exam"*

Memory written by Claude Desktop is instantly visible in the web app's **My Memory** tab.

---

## Running locally

### Requirements
- Python 3.11+
- PostgreSQL with pgvector extension
- CreateAI API token (ASU)

### Setup
```bash
git clone https://github.com/alexworeku/portable-memory-wallet.git
cd portable-memory-wallet

python -m venv .venv
source .venv/bin/activate
pip install -e .

cp .env.example .env
# Fill in CREATEAI_TOKEN, PMW_POSTGRES_DSN, LEARNER_ID
```

### Start
```bash
# Web app + API (port 8090)
python -m backend --port 8090

# MCP server (port 8091, for HTTP clients)
python -m backend.mcp_server
```

Open http://127.0.0.1:8090

---

## Project structure

```
backend/
├── routes/
│   ├── chat.py          # Chat endpoint — context fetch + LLM call
│   ├── memory.py        # Memory CRUD + search
│   ├── canvas.py        # Canvas sync trigger
│   └── wallet.py        # Connected app grants
├── agents/
│   ├── extraction_agent.py   # LLM signal extraction from chat/canvas
│   └── curator_agent.py      # Insert / merge / supersede / discard logic
├── services/
│   ├── search.py         # Hybrid RRF search
│   ├── embeddings.py     # pgvector embeddings via CreateAI
│   ├── canvas_sync.py    # Canvas LMS full sync
│   └── chunker.py        # Recursive text chunking
├── mcp_server.py         # FastMCP HTTP + raw MCP stdio server
├── createai_client.py    # CreateAI API client with model fallback
├── db.py                 # psycopg2 connection pool
└── runtime.py            # App bootstrap

frontend/
├── index.html            # Single-page app shell
├── app.js                # All frontend logic (vanilla JS)
└── styles.css            # Dark theme design system
```

---

## Design decisions

- **No framework on the frontend** — vanilla JS keeps the demo self-contained and fast
- **pgvector for semantic search** — combined with full-text search via Reciprocal Rank Fusion
- **Agents don't write directly** — extraction goes through `signal_queue` → curator, never straight to `memory_records`
- **Hard deletes** — no soft-delete in the UI; the user controls their own memory completely
- **Memory is invisible to the user** — the UI says "How can I help?", not "Your memory has N signals"
- **Portable by design** — same memory store works from the web app, Claude Desktop, Claude Code, or any MCP client
