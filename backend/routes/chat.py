from __future__ import annotations

import json
import threading
from . import RequestContext, Router
from backend import createai_client

router = Router()


def _register(r: Router) -> None:
    r.add("POST", "/api/chat", handle_chat)


MCP_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_learner_context",
            "description": "Get the learner's memory context for a specific domain",
            "parameters": {
                "type": "object",
                "properties": {
                    "domain": {
                        "type": "string",
                        "enum": ["academic", "career", "profile", "goals", "interactions"],
                    },
                    "query": {
                        "type": "string",
                        "description": "Optional topic to search for",
                    },
                },
                "required": ["domain"],
            },
            "strict": True,
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_learner_memory",
            "description": "Save a new memory record",
            "parameters": {
                "type": "object",
                "properties": {
                    "domain": {
                        "type": "string",
                        "enum": ["academic", "career", "profile", "goals", "interactions"],
                    },
                    "schema_type": {"type": "string"},
                    "title":       {"type": "string"},
                    "summary":     {"type": "string"},
                    "structured":  {"type": "object"},
                },
                "required": ["domain", "schema_type", "title", "summary"],
            },
            "strict": False,
        },
    },
]


def _resolve_tool_calls(raw_result: dict) -> list[dict]:
    """
    Normalize tool calls from the LLM response.
    Returns a list of {name, args} dicts.
    """
    raw = (
        raw_result.get("tool_calls")
        or raw_result.get("toolCalls")
        or raw_result.get("function_call")
        or []
    )
    if isinstance(raw, dict):
        raw = [raw]
    calls = [tc for tc in raw if isinstance(tc, dict)]

    if not calls:
        response_raw = (raw_result.get("response") or raw_result.get("text") or "").strip()
        if response_raw.startswith(("[", "{")):
            try:
                parsed = json.loads(response_raw)
                if isinstance(parsed, dict):
                    parsed = [parsed]
                if (
                    isinstance(parsed, list)
                    and parsed
                    and isinstance(parsed[0], dict)
                    and ("function" in parsed[0] or "name" in parsed[0])
                ):
                    calls = parsed
            except (json.JSONDecodeError, KeyError, IndexError):
                pass

    result = []
    for tc in calls:
        fn_field = tc.get("function")
        if isinstance(fn_field, str):
            fn_name    = fn_field
            fn_args_raw = tc.get("arguments") or "{}"
        elif isinstance(fn_field, dict):
            fn_name    = fn_field.get("name", "")
            fn_args_raw = fn_field.get("arguments") or tc.get("arguments") or "{}"
        else:
            fn_name    = tc.get("name", "")
            fn_args_raw = tc.get("arguments") or "{}"
        fn_args = json.loads(fn_args_raw) if isinstance(fn_args_raw, str) else fn_args_raw
        result.append({"name": fn_name, "args": fn_args})
    return result


def _execute_tool(name: str, args: dict, ctx: RequestContext) -> dict:
    if name == "get_learner_context":
        domain = str(args.get("domain", "academic"))
        query  = str(args.get("query", "")).strip() or None
        try:
            if domain == "academic":
                result = ctx.context_service.get_study_context()
            elif domain == "career":
                result = ctx.context_service.get_career_context()
            elif domain == "profile":
                profile = ctx.memory_service.get_profile()
                result = {"profile": profile, "context_text": ""}
            elif domain == "goals":
                records = ctx.memory_service.list_records(domain="goals", limit=20)
                result = {"goals": records, "context_text": ""}
            elif domain == "interactions":
                records = ctx.memory_service.list_records(domain="interactions", limit=10)
                result = {"interactions": records, "context_text": ""}
            else:
                records = ctx.memory_service.list_records(domain=domain, limit=20)
                result = {"records": records, "context_text": ""}

            if query:
                search_results = ctx.memory_service.search(query=query, domain=domain, limit=10)
                result["search_results"] = search_results

            return result
        except Exception as exc:
            return {"error": str(exc)}

    if name == "save_learner_memory":
        domain      = str(args.get("domain", "interactions"))
        schema_type = str(args.get("schema_type", "agent_observation"))
        title       = str(args.get("title", ""))
        summary     = str(args.get("summary", ""))
        structured  = args.get("structured") or {}
        if not isinstance(structured, dict):
            structured = {}
        try:
            record = ctx.memory_service.create_record(
                domain=domain,
                schema_type=schema_type,
                source="ai-assistant",
                title=title,
                structured=structured,
                summary=summary,
            )
            return {"saved": True, "record_id": record.get("id", "")}
        except Exception as exc:
            return {"error": str(exc)}

    return {"error": f"Unknown tool: {name}"}


def _bg_infer(
    user_message: str,
    assistant_response: str,
    session_id: str | None,
    existing_context: str,
    memory_service,
) -> None:
    """Background thread: infer memory records from the completed chat exchange."""
    try:
        from backend.agents import InteractionAgent
        agent = InteractionAgent()
        records = agent.infer_from_chat(
            user_message=user_message,
            assistant_response=assistant_response,
            session_id=session_id,
            existing_context=existing_context,
        )
        for rec in records:
            try:
                memory_service.upsert_record(
                    domain=rec.domain,
                    schema_type=rec.schema_type,
                    source="chat",
                    source_id=rec.source_id,
                    title=rec.title,
                    structured=rec.structured,
                    summary=rec.summary,
                    tags=rec.tags,
                    confidence=rec.confidence,
                )
            except Exception:
                pass
    except Exception:
        pass


def handle_chat(ctx: RequestContext) -> None:
    body = ctx.read_body()
    message = str(body.get("message") or "").strip()
    if not message:
        ctx.send_json(400, {"error": "message is required"})
        return

    history_raw    = body.get("history") or []
    history        = [
        {"query": h["query"], "response": h["response"]}
        for h in history_raw
        if h.get("query") and h.get("response")
    ]
    use_memory     = bool(body.get("use_memory", True))
    model_provider = str(body.get("model_provider") or "aws")
    model_name     = str(body.get("model_name") or "claude3_5_sonnet")
    session_id     = str(body.get("session_id") or "").strip() or None

    ctx.sse_start()

    def sse(event: str, data) -> None:
        ctx.write_sse(event, data)

    try:
        # ── Memory context injection ─────────────────────────────
        memory_context = ""
        if use_memory and ctx.context_service is not None:
            sse("status", {"text": "Looking through your learning history\u2026"})
            try:
                memory_context = ctx.context_service.get_context_for_chat(query=message)
            except Exception:
                sse("status", {"text": "Memory context unavailable, continuing without it\u2026"})

        # ── System prompt ────────────────────────────────────────
        system_prompt = (
            "You are a personalized AI learning assistant. "
            "You help students understand course material, track their progress, and achieve their learning goals. "
            "Be encouraging, precise, and adapt your explanations to the learner's level and context.\n\n"
            "CRITICAL RULES ABOUT MEMORY:\n"
            "- The learner's memory context is injected into this prompt BEFORE you respond. "
            "You already have all the memory you are going to get — do NOT say you will 'check', "
            "'retrieve', 'look up', or 'fetch' any information.\n"
            "- If the memory context below contains relevant information, use it directly in your answer.\n"
            "- If the memory context does NOT contain the information needed to answer, tell the user plainly: "
            "'I don\u2019t have that information in your memory portfolio yet.' "
            "Then suggest they add it manually or sync Canvas if applicable.\n"
            "- Never pretend you can go retrieve data. You either have it or you don\u2019t."
        )
        if memory_context:
            system_prompt += (
                "\n\nLEARNER MEMORY CONTEXT (use this to personalize your response):\n"
                + memory_context
            )
        else:
            system_prompt += (
                "\n\nNo learner memory is currently stored. "
                "If the user asks about their progress, goals, or knowledge gaps, "
                "tell them you don\u2019t have that information yet."
            )

        # ── First LLM call ───────────────────────────────────────
        sse("status", {"text": "Thinking\u2026"})
        result = createai_client.chat_query(
            message=message,
            model_provider=model_provider,
            model_name=model_name,
            history=history or None,
            tools=MCP_TOOLS if use_memory else None,
            system_prompt=system_prompt,
            session_id=session_id,
        )

        # ── Tool call handling ───────────────────────────────────
        tool_calls = _resolve_tool_calls(result)
        if tool_calls:
            tool_lines = []
            for tc in tool_calls:
                sse("tool_call", {"name": tc["name"], "args": tc["args"]})
                try:
                    tool_result = _execute_tool(tc["name"], tc["args"], ctx)
                except Exception as te:
                    tool_result = {"error": str(te)}

                tool_lines.append(f"\n[{tc['name']} result]")
                context_text = tool_result.get("context_text", "")
                if context_text:
                    tool_lines.append(f"  {context_text[:1000]}")
                elif "records" in tool_result:
                    for r in (tool_result["records"] or [])[:5]:
                        summary = (r.get("summary") or "").strip()
                        domain  = r.get("domain", "")
                        if summary:
                            tool_lines.append(f"  [{domain}] {summary[:300]}")
                elif "saved" in tool_result:
                    tool_lines.append(f"  Saved record: {tool_result.get('record_id', '')}")
                else:
                    tool_lines.append(f"  {json.dumps(tool_result)[:300]}")

            augmented_prompt = (
                system_prompt
                + "\n\nADDITIONAL CONTEXT FROM MEMORY TOOLS:"
                + "\n".join(tool_lines)
            )
            sse("status", {"text": "Putting it all together for you\u2026"})
            result = createai_client.chat_query(
                message=message,
                model_provider=model_provider,
                model_name=model_name,
                history=history or None,
                system_prompt=augmented_prompt,
                session_id=session_id,
            )

        # ── Stream response ──────────────────────────────────────
        response_text = (
            result.get("response")
            or result.get("text")
            or result.get("answer")
            or result.get("message")
            or str(result)
        )
        sse("response", {
            "text":  response_text,
            "model": f"{model_provider}/{model_name}",
        })
        sse("done", {})

        # ── Background inference ─────────────────────────────────
        if use_memory and ctx.memory_service is not None:
            t = threading.Thread(
                target=_bg_infer,
                args=(
                    message,
                    response_text,
                    session_id,
                    memory_context,
                    ctx.memory_service,
                ),
                daemon=True,
            )
            t.start()

    except Exception as exc:
        sse("error", {"message": str(exc)})
