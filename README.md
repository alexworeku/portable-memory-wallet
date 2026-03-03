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
- `show_snapshot [--role tutor|learner|advisor] [--purpose exam_prep|assignment_help|planning|general_qna]`
- `add_progress --course canvas:12345 --topic "hypothesis testing" --status struggled|mastered [--notes "..."]`
- `ask --role tutor --purpose exam_prep --question "..."`
- `ask --role tutor --purpose planning --question "What should I work on tonight?" --no-memory`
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

## Notes

- Canvas pagination follows `Link` headers until exhausted.
- Dates are normalized to ISO 8601 UTC strings.
- Canvas token values are never printed or stored.
- Local OpenMemory defaults to `http://localhost:8765`; `OPENMEMORY_API_KEY` is not needed for the local stack.
- Canvas arrays (`courses`, `deadlines`, `announcements`) are overwritten on sync because Canvas is the source of truth.
- Progress updates append a `LearnerEvent.v0.1` record and also update the derived `weak_topics` snapshot.
- Memory reads and writes append JSONL entries to `AUDIT_LOG_PATH`.

## Testing

The included unit tests cover policy filtering, progress update logic, and prompt construction:

```bash
python -m unittest discover -s tests
```
