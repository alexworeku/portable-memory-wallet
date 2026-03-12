# Learner Link Memory Protocol

Minimal Python vertical slice that:

- syncs learner context from Canvas LMS
- normalizes it into a `LearnerContext.v0.1` snapshot
- stores snapshot + append-only events in OpenMemory
- filters memory by role/purpose before prompt injection
- demonstrates personalization impact with a CLI

## Setup

1. Create a Python 3.11+ environment.
2. Install dependencies:

```bash
pip install -e .
```

3. Set environment variables:

```bash
export CANVAS_BASE_URL="https://your-canvas-domain"
export CANVAS_ACCESS_TOKEN="..."
export LEARNER_ID="asu_demo_user_001"
export OPENMEMORY_API_URL="http://localhost:8765"
export AUDIT_LOG_PATH="./audit.log.jsonl"
```

Optional:

```bash
export TERM_FILTER="Spring 2026"
export COURSE_ID_ALLOWLIST="12345,67890"
export MEMORY_BUCKET_ROOT="./memory_buckets"
```

CreateAI chat UI env (you can also keep these in `.env`):

```bash
export CREATEAI_API_URL="https://api-main.aiml.asu.edu/query"
export CREATEAI_API_TOKEN="..."
export CREATEAI_SYSTEM_PROMPT="You are a helpful learning assistant."
export DEMO_AUTH_GRANT_DB_PATH="./demo_integration_grants.json"
```

## Commands

For local OpenMemory, start the official stack with the same learner ID:

```bash
export LEARNER_ID="asu_demo_user_001"
export OPENAI_API_KEY="..."
bash scripts/start_openmemory_local.sh
```

`LEARNER_ID` must match the `USER` value used when OpenMemory starts. The helper script does that automatically.

Run the app with:

```bash
python -m app <command>
```

Commands:

- `sync_canvas [--synthetic]`
- `sync_canvas_buckets [--synthetic] [--principal canvas_sync]`
- `show_snapshot [--role tutor|learner|advisor] [--purpose exam_prep|assignment_help|planning|general_qna]`
- `add_progress --course canvas:12345 --topic "hypothesis testing" --status struggled|mastered [--notes "..."]`
- `ask --role tutor --purpose exam_prep --question "..."`
- `ask --role tutor --purpose planning --question "What should I work on tonight?" --no-memory`
- `serve_chat_ui [--host 127.0.0.1] [--port 8088]`
- `serve_pmw_ui [--host 127.0.0.1] [--port 8090]`
- `export_course_material [--output my_course_material] [--synthetic]`
- `reset`

## Demo Script

```bash
python -m app reset
python -m app sync_canvas --synthetic
python -m app ask --role tutor --purpose planning --question "What should I work on tonight?" --no-memory
python -m app ask --role tutor --purpose planning --question "What should I work on tonight?"
python -m app add_progress --course canvas:12345 --topic "hypothesis testing" --status struggled --notes "Type I vs II confusion"
python -m app ask --role tutor --purpose exam_prep --question "Give me 25 minutes of practice for my quiz"
python -m app show_snapshot --role tutor --purpose exam_prep
```

Run the ChatGPT-style CreateAI frontend:

```bash
python -m app serve_chat_ui --port 8088
```

Then open `http://127.0.0.1:8088`.

Run the PMW wallet management UI:

```bash
python -m app serve_pmw_ui --port 8090
```

Then open `http://127.0.0.1:8090`.

Demo auth flow (mock Cognito + server-side session + integration grant DB):

1. In chat, run an MCP command like `/mcp resources.summary`.
2. The first attempt returns unauthorized with an auth URL.
3. The client redirects to a local mock Cognito sign-in + scope grant page.
4. Callback stores session server-side and upserts integration grant in `DEMO_AUTH_GRANT_DB_PATH`.
5. The UI auto-retries MCP and displays the tool result.

## Notes

- Canvas pagination follows `Link` headers until exhausted.
- Dates are normalized to ISO 8601 UTC strings.
- Canvas token values are never printed or stored.
- AWS auth service is demo-only: Cognito/OAuth is mocked locally for flow testing (`/mock-cognito/authorize` and `/auth/callback`).
- `sync_canvas_buckets` writes to an S3-style local object layout: `<MEMORY_BUCKET_ROOT>/<learner_id>/<bucket>/<key>.json`.
- Bucket names are `goals`, `progress`, `performance`, `preferences`, `constraints_context`, and `resources`.
- Bucket writes and reads are authorized by a Cedar-style policy layer (`canvas_sync`, `learner`, `tutor`, `advisor`, `admin` principals).
- Local OpenMemory defaults to `http://localhost:8765`; `OPENMEMORY_API_KEY` is not needed for the local stack.
- Canvas arrays (`courses`, `deadlines`, `announcements`) are overwritten on sync because Canvas is the source of truth.
- Progress updates append a `LearnerEvent.v0.1` record and also update the derived `weak_topics` snapshot.
- Memory reads and writes append JSONL entries to `AUDIT_LOG_PATH`.

## Testing

The included unit tests cover policy filtering, progress update logic, and prompt construction:

```bash
python -m unittest discover -s tests
```
