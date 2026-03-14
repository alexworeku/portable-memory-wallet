from __future__ import annotations
import json
from . import RequestContext, Router
from backend import createai_client

router = Router()


def _register(r: Router) -> None:
    r.add("POST", "/api/chat", handle_chat)


MCP_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_learner_memories",
            "description": "Retrieve the learner's stored memories from a specific bucket in their Portable Memory Wallet.",
            "parameters": {
                "type": "object",
                "properties": {
                    "bucket": {
                        "type": "string",
                        "description": "Memory bucket name",
                        "enum": ["profile", "goals", "progress", "performance", "knowledge_gaps", "mastery", "preferences", "schedule"],
                    },
                    "limit": {"type": "integer", "description": "Max memories to return (default 5)"},
                },
                "required": ["bucket"],
            },
            "strict": True,
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_learner_memory",
            "description": "Save a new memory in the learner's Portable Memory Wallet.",
            "parameters": {
                "type": "object",
                "properties": {
                    "bucket": {
                        "type": "string",
                        "description": "Memory bucket name",
                        "enum": ["profile", "goals", "progress", "performance", "knowledge_gaps", "mastery", "preferences", "schedule"],
                    },
                    "text": {"type": "string", "description": "The memory text to save"},
                    "title": {"type": "string", "description": "Short label (optional)"},
                },
                "required": ["bucket", "text"],
            },
            "strict": True,
        },
    },
]


def _resolve_tool_calls(raw_result: dict) -> list[dict]:
    """
    CreateAI may return tool calls in the `response` text field as a JSON array,
    or in a dedicated `tool_calls` / `toolCalls` field.
    Returns a normalized list of {fn_name, fn_args} dicts.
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
            fn_name = fn_field
            fn_args_raw = tc.get("arguments") or "{}"
        elif isinstance(fn_field, dict):
            fn_name = fn_field.get("name", "")
            fn_args_raw = fn_field.get("arguments") or tc.get("arguments") or "{}"
        else:
            fn_name = tc.get("name", "")
            fn_args_raw = tc.get("arguments") or "{}"
        fn_args = json.loads(fn_args_raw) if isinstance(fn_args_raw, str) else fn_args_raw
        result.append({"name": fn_name, "args": fn_args})
    return result


def _execute_tool(name: str, args: dict, wallet_service) -> dict:
    if name == "get_learner_memories":
        bucket = args.get("bucket", "")
        limit = min(int(args.get("limit") or 5), 20)
        rows = wallet_service.list_latest_memory(bucket=bucket, limit=limit)
        wallet_service.log_access(
            app_id="ai-assistant",
            action="read",
            bucket_slug=bucket,
            details=f"count:{len(rows)}",
        )
        return {"memories": rows}
    if name == "save_learner_memory":
        bucket = args.get("bucket", "")
        text = args.get("text", "")
        title = args.get("title") or None
        obj = wallet_service.put_text_object(bucket=bucket, text=text, title=title, source="ai-assistant")
        wallet_service.log_access(
            app_id="ai-assistant",
            action="write",
            bucket_slug=bucket,
            memory_key=str(obj.get("key") or ""),
        )
        return {"saved": True, "object": obj}
    return {"error": f"Unknown tool: {name}"}


def handle_chat(ctx: RequestContext) -> None:
    body = ctx.read_body()
    message = str(body.get("message") or "").strip()
    if not message:
        ctx.send_json(400, {"error": "message is required"})
        return

    history_raw = body.get("history") or []
    history = [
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
        memory_used: list[dict] = []
        if use_memory:
            sse("status", {"text": "Looking through your learning history\u2026"})
            try:
                fetched = ctx.wallet_service.fetch_context(query=message, limit=8)
                snapshot = fetched.get("snapshot") or {}
                relevant = fetched.get("relevant_memories") or []
                all_mems: list[dict] = list(relevant)
                for v in snapshot.values():
                    if v and isinstance(v, dict):
                        all_mems.append(v)
                lines = []
                for m in all_mems[:12]:
                    text = (m.get("plain_text") or m.get("short_summary") or "").strip()
                    bucket = m.get("memory_type", "")
                    if text:
                        lines.append(f"[{bucket}] {text[:400]}")
                        memory_used.append({"bucket": bucket, "text": text[:200]})
                if lines:
                    memory_context = (
                        "LEARNER MEMORY CONTEXT (use this to personalize your response):\n"
                        + "\n".join(lines)
                    )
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
            "- If the memory context does NOT contain the information needed to answer (e.g. no knowledge gaps, "
            "no progress data, no goals recorded), tell the user plainly: "
            "'I don't have that information in your memory portfolio yet.' "
            "Then suggest they add it manually or sync Canvas if applicable.\n"
            "- Never pretend you can go retrieve data. You either have it or you don't."
        )
        if memory_context:
            system_prompt += f"\n\n{memory_context}"
        else:
            system_prompt += "\n\nNo learner memory is currently stored. If the user asks about their progress, goals, or knowledge gaps, tell them you don't have that information yet."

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
                    tool_result = _execute_tool(tc["name"], tc["args"], ctx.wallet_service)
                except Exception as te:
                    tool_result = {"error": str(te)}

                tool_lines.append(f"\n[{tc['name']} result]")
                if "memories" in tool_result:
                    for m in (tool_result["memories"] or []):
                        txt = (m.get("plain_text") or m.get("short_summary") or "").strip()
                        bkt = m.get("memory_type", "")
                        if txt:
                            tool_lines.append(f"  [{bkt}] {txt[:400]}")
                elif "saved" in tool_result:
                    tool_lines.append(f"  Saved: {tool_result.get('object', {}).get('key', '')}")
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
            "text": response_text,
            "memory_used": memory_used,
            "model": f"{model_provider}/{model_name}",
        })
        sse("done", {})

    except Exception as exc:
        sse("error", {"message": str(exc)})
