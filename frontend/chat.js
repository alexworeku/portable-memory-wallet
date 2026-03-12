/* ── Chat UI ─────────────────────────────────────────────────────────── */

// Generate a stable session ID for this page load (persist across refreshes)
const SESSION_KEY = "pmw_chat_session_id";
const HISTORY_KEY = "pmw_chat_history";

let SESSION_ID = sessionStorage.getItem(SESSION_KEY);
if (!SESSION_ID) {
  SESSION_ID = crypto.randomUUID ? crypto.randomUUID() : (Math.random().toString(36).slice(2) + Date.now().toString(36));
  sessionStorage.setItem(SESSION_KEY, SESSION_ID);
}

// ── State ──────────────────────────────────────────────────────────────
let conversation = []; // [{query, response}, ...]
let isStreaming = false;

try {
  const saved = sessionStorage.getItem(HISTORY_KEY);
  if (saved) conversation = JSON.parse(saved) || [];
} catch (_) {
  conversation = [];
}

// ── DOM refs ───────────────────────────────────────────────────────────
const chatMessages   = document.getElementById("chatMessages");
const chatInput      = document.getElementById("chatInput");
const sendBtn        = document.getElementById("sendBtn");
const memoryToggle   = document.getElementById("memoryToggle");
const modelSelect    = document.getElementById("modelSelect");
const clearChatBtn   = document.getElementById("clearChatBtn");
const welcomeScreen  = document.getElementById("welcomeScreen");
const memoryIndicator = document.getElementById("memoryIndicator");
const modelLabel     = document.getElementById("modelLabel");
const welcomePrompts = document.getElementById("welcomePrompts");

// ── Helpers ────────────────────────────────────────────────────────────
function getModelProvider() {
  const val = modelSelect.value || "aws|claude3_5_sonnet";
  return val.split("|")[0];
}

function getModelName() {
  const val = modelSelect.value || "aws|claude3_5_sonnet";
  return val.split("|")[1] || "claude3_5_sonnet";
}

function getHistory() {
  // Send last 6 turns
  return conversation.slice(-6);
}

function saveHistory() {
  try {
    sessionStorage.setItem(HISTORY_KEY, JSON.stringify(conversation));
  } catch (_) {}
}

function scrollToBottom(smooth = true) {
  chatMessages.scrollTo({ top: chatMessages.scrollHeight, behavior: smooth ? "smooth" : "instant" });
}

// ── Input auto-resize ──────────────────────────────────────────────────
function resizeInput() {
  chatInput.style.height = "auto";
  const max = 200;
  chatInput.style.height = Math.min(chatInput.scrollHeight, max) + "px";
}

chatInput.addEventListener("input", () => {
  resizeInput();
  sendBtn.disabled = chatInput.value.trim().length === 0 || isStreaming;
});

chatInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    if (!sendBtn.disabled) triggerSend();
  }
});

sendBtn.addEventListener("click", triggerSend);

function triggerSend() {
  const text = chatInput.value.trim();
  if (!text || isStreaming) return;
  chatInput.value = "";
  resizeInput();
  sendBtn.disabled = true;
  sendMessage(text);
}

// ── Memory toggle ──────────────────────────────────────────────────────
function updateMemoryIndicator() {
  if (memoryToggle.checked) {
    memoryIndicator.classList.remove("off");
    memoryIndicator.innerHTML = `
      <svg width="11" height="11" viewBox="0 0 20 20" fill="none">
        <ellipse cx="10" cy="10" rx="9" ry="6" stroke="currentColor" stroke-width="1.8"/>
        <ellipse cx="10" cy="10" rx="5" ry="6" stroke="currentColor" stroke-width="1.4"/>
        <line x1="1" y1="10" x2="19" y2="10" stroke="currentColor" stroke-width="1.4"/>
      </svg>
      Memory context on`;
  } else {
    memoryIndicator.classList.add("off");
    memoryIndicator.innerHTML = `
      <svg width="11" height="11" viewBox="0 0 20 20" fill="none">
        <ellipse cx="10" cy="10" rx="9" ry="6" stroke="currentColor" stroke-width="1.8" opacity=".4"/>
        <ellipse cx="10" cy="10" rx="5" ry="6" stroke="currentColor" stroke-width="1.4" opacity=".4"/>
        <line x1="1" y1="10" x2="19" y2="10" stroke="currentColor" stroke-width="1.4" opacity=".4"/>
      </svg>
      Memory off`;
  }
}

memoryToggle.addEventListener("change", updateMemoryIndicator);
updateMemoryIndicator();

// ── Model label ────────────────────────────────────────────────────────
function updateModelLabel() {
  const opt = modelSelect.options[modelSelect.selectedIndex];
  modelLabel.textContent = opt ? opt.text : "Claude 3.5 Sonnet";
}

modelSelect.addEventListener("change", updateModelLabel);
updateModelLabel();

// ── Welcome prompts ────────────────────────────────────────────────────
welcomePrompts.querySelectorAll(".prompt-chip").forEach(btn => {
  btn.addEventListener("click", () => {
    const prompt = btn.dataset.prompt;
    if (prompt) {
      chatInput.value = prompt;
      resizeInput();
      sendBtn.disabled = false;
      triggerSend();
    }
  });
});

// ── Clear chat ─────────────────────────────────────────────────────────
clearChatBtn.addEventListener("click", () => {
  if (!confirm("Clear the conversation? This cannot be undone.")) return;
  conversation = [];
  saveHistory();
  // Remove all message rows
  Array.from(chatMessages.querySelectorAll(".msg-row")).forEach(el => el.remove());
  // Show welcome screen again
  welcomeScreen.style.display = "";
  chatInput.value = "";
  resizeInput();
  sendBtn.disabled = true;
});

// ── Markdown renderer ──────────────────────────────────────────────────
function renderMarkdown(text) {
  if (!text) return "";

  // Escape HTML first (except we need to handle code blocks specially)
  // Process code blocks first (``` ... ```)
  const codeBlocks = [];
  text = text.replace(/```(\w*)\n?([\s\S]*?)```/g, (_, lang, code) => {
    const idx = codeBlocks.length;
    codeBlocks.push(`<pre><code class="lang-${lang || 'text'}">${escapeHtml(code.trim())}</code></pre>`);
    return `\x00CODE_BLOCK_${idx}\x00`;
  });

  // Inline code
  const inlineCodes = [];
  text = text.replace(/`([^`\n]+)`/g, (_, code) => {
    const idx = inlineCodes.length;
    inlineCodes.push(`<code>${escapeHtml(code)}</code>`);
    return `\x00INLINE_CODE_${idx}\x00`;
  });

  // Escape remaining HTML
  text = escapeHtml(text);

  // Bold **text**
  text = text.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");

  // Italic *text* (not inside **)
  text = text.replace(/(?<!\*)\*(?!\*)([^*\n]+)\*(?!\*)/g, "<em>$1</em>");

  // Unordered lists: lines starting with - or *
  text = text.replace(/((?:^|\n)[*-] .+)+/g, (block) => {
    const items = block.trim().split(/\n[*-] /).map((item, i) => {
      const content = i === 0 ? item.replace(/^[*-] /, "") : item;
      return `<li>${content.trim()}</li>`;
    });
    return `<ul>${items.join("")}</ul>`;
  });

  // Ordered lists: lines starting with 1. 2. etc.
  text = text.replace(/((?:^|\n)\d+\. .+)+/g, (block) => {
    const items = block.trim().split(/\n\d+\. /).map((item, i) => {
      const content = i === 0 ? item.replace(/^\d+\. /, "") : item;
      return `<li>${content.trim()}</li>`;
    });
    return `<ol>${items.join("")}</ol>`;
  });

  // Paragraph breaks — double newlines
  text = text.replace(/\n{2,}/g, "</p><p>");
  text = text.replace(/\n/g, "<br/>");
  text = `<p>${text}</p>`;
  // Clean up empty paragraphs
  text = text.replace(/<p><\/p>/g, "");
  text = text.replace(/<p>(<ul|<ol|<pre)/g, "$1");
  text = text.replace(/(<\/ul>|<\/ol>|<\/pre>)<\/p>/g, "$1");

  // Restore inline codes and code blocks
  inlineCodes.forEach((code, idx) => {
    text = text.replace(`\x00INLINE_CODE_${idx}\x00`, code);
  });
  codeBlocks.forEach((block, idx) => {
    text = text.replace(`\x00CODE_BLOCK_${idx}\x00`, block);
  });

  return text;
}

function escapeHtml(str) {
  return str
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// ── Message DOM builders ───────────────────────────────────────────────
function addUserMessage(text) {
  // Hide welcome screen
  welcomeScreen.style.display = "none";

  const row = document.createElement("div");
  row.className = "msg-row user";
  row.innerHTML = `<div class="msg-bubble">${escapeHtml(text).replace(/\n/g, "<br/>")}</div>`;
  chatMessages.appendChild(row);
  scrollToBottom();
  return row;
}

function makeAiAvatar() {
  const av = document.createElement("div");
  av.className = "ai-avatar";
  av.innerHTML = `<svg width="16" height="16" viewBox="0 0 20 20" fill="none" aria-hidden="true">
    <path d="M10 2a1 1 0 011 1v1.07A6 6 0 0115.93 9H17a1 1 0 010 2h-1.07A6 6 0 0111 15.93V17a1 1 0 01-2 0v-1.07A6 6 0 014.07 11H3a1 1 0 010-2h1.07A6 6 0 019 4.07V3a1 1 0 011-1zm0 4a4 4 0 100 8 4 4 0 000-8zm0 2a2 2 0 110 4 2 2 0 010-4z" fill="currentColor"/>
  </svg>`;
  return av;
}

function addAssistantMessage() {
  const row = document.createElement("div");
  row.className = "msg-row assistant";

  row.appendChild(makeAiAvatar());

  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";

  // Thinking dots
  const thinking = document.createElement("div");
  thinking.className = "thinking-dots";
  thinking.innerHTML = "<span></span><span></span><span></span>";
  bubble.appendChild(thinking);

  row.appendChild(bubble);
  chatMessages.appendChild(row);
  scrollToBottom();

  return { row, bubble, thinking };
}

function addStatusText(bubble, text) {
  let statusEl = bubble.querySelector(".status-text");
  if (!statusEl) {
    statusEl = document.createElement("div");
    statusEl.className = "status-text";
    bubble.insertBefore(statusEl, bubble.querySelector(".thinking-dots") || null);
  }
  statusEl.textContent = text;
}

function addToolCallBadge(bubble, name, args) {
  const badge = document.createElement("div");
  badge.className = "tool-call-badge";
  const argSummary = args.bucket ? `bucket: ${args.bucket}` : (args.text ? `"${args.text.slice(0, 40)}…"` : "");
  badge.innerHTML = `
    <svg width="11" height="11" viewBox="0 0 20 20" fill="none">
      <path d="M4 7h12M4 13h12M7 4v12M13 4v12" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
    </svg>
    ${escapeHtml(name)}${argSummary ? ` &middot; ${escapeHtml(argSummary)}` : ""}`;
  // Insert before thinking dots
  const thinking = bubble.querySelector(".thinking-dots");
  if (thinking) bubble.insertBefore(badge, thinking);
  else bubble.appendChild(badge);
}

function finalizeAssistantMessage(bubble, thinking, text, memoryUsed) {
  // Remove thinking dots and status text
  if (thinking && thinking.parentNode) thinking.remove();
  const statusEl = bubble.querySelector(".status-text");
  if (statusEl) statusEl.remove();

  // Content area
  const contentEl = document.createElement("div");
  contentEl.className = "msg-content";
  bubble.appendChild(contentEl);

  // Animate typewriter effect
  typewriterAnimate(contentEl, text, () => {
    // Add memory sources section if any
    if (memoryUsed && memoryUsed.length > 0) {
      const sources = buildMemorySources(memoryUsed);
      bubble.appendChild(sources);
    }
    scrollToBottom();
  });
}

function typewriterAnimate(el, html, onDone) {
  // We render markdown first, then animate via character streaming
  // For HTML we actually just set innerHTML progressively on plain text
  // then do a final render. For better UX, we stream the raw text char by char
  // then swap to rendered HTML at the end.
  const rendered = renderMarkdown(html);

  // Stream plain text first, then swap to full HTML
  let i = 0;
  const chars = html.split("");
  const interval = 8; // ms per char batch
  const batchSize = 3; // chars per frame

  function tick() {
    if (i >= chars.length) {
      el.innerHTML = rendered;
      if (onDone) onDone();
      return;
    }
    i = Math.min(i + batchSize, chars.length);
    el.textContent = chars.slice(0, i).join("");
    scrollToBottom(false);
    setTimeout(tick, interval);
  }

  // Skip typewriter for long responses to avoid lag
  if (chars.length > 1200) {
    el.innerHTML = rendered;
    if (onDone) onDone();
    return;
  }

  tick();
}

function buildMemorySources(memoryUsed) {
  const container = document.createElement("div");
  container.className = "memory-sources";

  const toggle = document.createElement("button");
  toggle.className = "memory-sources-toggle";
  toggle.innerHTML = `
    <svg width="11" height="11" viewBox="0 0 20 20" fill="none">
      <ellipse cx="10" cy="10" rx="9" ry="6" stroke="currentColor" stroke-width="1.8"/>
      <ellipse cx="10" cy="10" rx="5" ry="6" stroke="currentColor" stroke-width="1.4"/>
      <line x1="1" y1="10" x2="19" y2="10" stroke="currentColor" stroke-width="1.4"/>
    </svg>
    ${memoryUsed.length} memory source${memoryUsed.length !== 1 ? "s" : ""}
    <svg width="11" height="11" viewBox="0 0 12 12" fill="none">
      <path d="M2 4l4 4 4-4" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
    </svg>`;

  const list = document.createElement("div");
  list.className = "memory-sources-list";
  list.style.display = "none";

  memoryUsed.forEach(m => {
    const item = document.createElement("div");
    item.className = "memory-source-item";
    const bucket = m.bucket || "default";
    item.innerHTML = `
      <span class="memory-source-dot" data-bucket="${escapeHtml(bucket)}"></span>
      <span><span class="memory-source-bucket-name">${escapeHtml(bucket.replace("_", " "))}:</span> ${escapeHtml((m.text || "").slice(0, 120))}${m.text && m.text.length > 120 ? "…" : ""}</span>`;
    list.appendChild(item);
  });

  toggle.addEventListener("click", () => {
    const open = list.style.display !== "none";
    list.style.display = open ? "none" : "flex";
    toggle.classList.toggle("open", !open);
  });

  container.appendChild(toggle);
  container.appendChild(list);
  return container;
}

function addErrorMessage(text) {
  const row = document.createElement("div");
  row.className = "msg-row assistant";
  row.appendChild(makeAiAvatar());
  const bubble = document.createElement("div");
  bubble.className = "msg-bubble error";
  bubble.innerHTML = `<strong>Something went wrong</strong><br/>${escapeHtml(text)}<p class="error-hint">Please try again or refresh the page.</p>`;
  row.appendChild(bubble);
  chatMessages.appendChild(row);
  scrollToBottom();
}

// ── SSE streaming ──────────────────────────────────────────────────────
async function sendMessage(message) {
  isStreaming = true;
  sendBtn.disabled = true;
  chatInput.disabled = true;

  addUserMessage(message);

  const { bubble, thinking } = addAssistantMessage();

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message,
        history: getHistory(),
        use_memory: memoryToggle.checked,
        model_provider: getModelProvider(),
        model_name: getModelName(),
        session_id: SESSION_ID,
      }),
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({ error: `HTTP ${response.status}` }));
      throw new Error(err.error || `HTTP ${response.status}`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let responseText = "";
    let memoryUsed = [];

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      // Parse SSE events — split on double newline
      const chunks = buffer.split("\n\n");
      buffer = chunks.pop() || "";

      for (const chunk of chunks) {
        if (!chunk.trim()) continue;
        const parsed = parseSSEChunk(chunk);
        if (!parsed) continue;
        const { event, data } = parsed;

        if (event === "status") {
          addStatusText(bubble, data.text || "");
        } else if (event === "tool_call") {
          addToolCallBadge(bubble, data.name || "tool", data.args || {});
        } else if (event === "response") {
          responseText = data.text || "";
          memoryUsed = data.memory_used || [];
        } else if (event === "error") {
          throw new Error(data.message || "Unknown error");
        } else if (event === "done") {
          // done
        }
      }
    }

    // Remove the assistant row we added (we'll rebuild it)
    const assistantRow = bubble.closest(".msg-row");
    if (assistantRow) assistantRow.remove();

    // Add final message
    const finalRow = document.createElement("div");
    finalRow.className = "msg-row assistant";
    finalRow.appendChild(makeAiAvatar());
    const finalBubble = document.createElement("div");
    finalBubble.className = "msg-bubble";
    finalRow.appendChild(finalBubble);
    chatMessages.appendChild(finalRow);

    finalizeAssistantMessage(finalBubble, null, responseText, memoryUsed);

    // Save to history
    conversation.push({ query: message, response: responseText });
    saveHistory();

  } catch (err) {
    // Remove thinking bubble
    const assistantRow = bubble.closest(".msg-row");
    if (assistantRow) assistantRow.remove();
    addErrorMessage(err.message || String(err));
  } finally {
    isStreaming = false;
    chatInput.disabled = false;
    chatInput.focus();
    const trimmed = chatInput.value.trim();
    sendBtn.disabled = trimmed.length === 0;
  }
}

function parseSSEChunk(chunk) {
  const lines = chunk.split("\n");
  let event = "message";
  let data = null;

  for (const line of lines) {
    if (line.startsWith("event: ")) {
      event = line.slice(7).trim();
    } else if (line.startsWith("data: ")) {
      try {
        data = JSON.parse(line.slice(6));
      } catch (_) {
        data = { text: line.slice(6) };
      }
    }
  }

  if (data === null) return null;
  return { event, data };
}

// ── Restore previous session messages (optional visual hint) ───────────
function restoreSessionSummary() {
  if (conversation.length === 0) return;
  welcomeScreen.style.display = "none";
  // Show a subtle divider indicating restored session
  const divider = document.createElement("div");
  divider.style.cssText = "text-align:center;font-size:11.5px;color:var(--muted-2);padding:4px 0 8px;";
  divider.textContent = `Restored ${conversation.length} message${conversation.length !== 1 ? "s" : ""} from this session`;
  chatMessages.appendChild(divider);

  conversation.forEach(turn => {
    // User message
    const userRow = document.createElement("div");
    userRow.className = "msg-row user";
    userRow.innerHTML = `<div class="msg-bubble">${escapeHtml(turn.query).replace(/\n/g, "<br/>")}</div>`;
    chatMessages.appendChild(userRow);

    // Assistant message
    const assistRow = document.createElement("div");
    assistRow.className = "msg-row assistant";
    assistRow.appendChild(makeAiAvatar());
    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";
    bubble.innerHTML = renderMarkdown(turn.response || "");
    assistRow.appendChild(bubble);
    chatMessages.appendChild(assistRow);
  });

  scrollToBottom(false);
}

// ── Init ───────────────────────────────────────────────────────────────
restoreSessionSummary();
chatInput.focus();
