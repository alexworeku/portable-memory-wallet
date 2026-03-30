"""
MemoryQuery — answers questions about the learner using hybrid search
(vector + full-text) combined with LLM synthesis.
"""
from __future__ import annotations

import logging
from typing import Any

from backend.pipeline.base import LLMBase
from backend.services.search import hybrid_search

logger = logging.getLogger(__name__)

_MAX_CONTEXT_CHARS = 3000

_INTENT_SYSTEM = """
You are a query classifier. Given a user question, output ONLY one of these
intent labels (no explanation, no punctuation):

  academic   — coursework, grades, assignments, quizzes, study topics
  career     — internships, jobs, professional goals, career planning
  profile    — personal preferences, learning style, background
  schedule   — deadlines, calendar, upcoming events, due dates

Output exactly one word.
"""

_ANSWER_SYSTEM = """
You are a helpful study assistant with access to a learner's memory and
course materials. Answer the question accurately and concisely based only on
the provided context. If the context does not contain enough information to
answer fully, say so — do not hallucinate details.

Keep your answer focused and easy to read. Use bullet points when listing
multiple items.
"""


class MemoryQuery(LLMBase):
    """
    Answers questions about the learner using hybrid search + LLM synthesis.
    """

    def answer(self, question: str) -> dict[str, Any]:
        """
        Answer a natural-language question about the learner.

        Steps:
        1. Classify question intent (academic, career, profile, schedule)
        2. Run hybrid_search to retrieve relevant memory/canvas content
        3. Assemble a context string (capped at _MAX_CONTEXT_CHARS)
        4. Call the LLM with a study-assistant prompt
        5. Return structured result

        Returns a dict with keys:
            answer      — LLM-synthesized answer string
            sources     — list of {source, title, course_name} from search hits
            used_memory — bool, True if any memory_records appeared in results
            intent      — classified intent label
        """
        intent = self._classify_intent(question)
        search_results = self._run_search(question)
        context, sources, used_memory = self._assemble_context(search_results)

        prompt = (
            f"Learner context:\n{context}\n\n"
            f"Question: {question}"
        )

        raw_answer = self._llm(prompt, system=_ANSWER_SYSTEM)
        if not raw_answer:
            raw_answer = (
                "I'm sorry, I wasn't able to generate an answer at this time. "
                "Please try again."
            )

        return {
            "answer": raw_answer,
            "sources": sources,
            "used_memory": used_memory,
            "intent": intent,
        }

    def recommend_study_topics(self) -> dict[str, Any]:
        """Generate prioritized study recommendations from gaps + deadlines."""
        question = (
            "What topics should I prioritize studying based on my knowledge gaps, "
            "upcoming deadlines, and recent performance? Give me 3-5 specific recommendations."
        )
        return self.answer(question)

    # ── Private helpers ──────────────────────────────────────────────────────

    def _classify_intent(self, question: str) -> str:
        """
        Ask the LLM to classify the question into one of four intent categories.
        Falls back to 'academic' if classification fails or returns an
        unrecognised label.
        """
        valid_intents = {"academic", "career", "profile", "schedule"}
        raw = self._llm(question[:500], system=_INTENT_SYSTEM)
        label = raw.strip().lower().rstrip(".,!?")
        return label if label in valid_intents else "academic"

    def _run_search(self, question: str) -> list[dict[str, Any]]:
        """
        Run hybrid_search and return up to 10 results.
        On failure, returns an empty list.
        """
        try:
            return hybrid_search(
                learner_id=self.learner_id,
                query=question,
                limit=10,
            )
        except Exception as exc:
            logger.error("MemoryQuery._run_search failed: %s", exc)
            return []

    def _assemble_context(
        self, results: list[dict[str, Any]]
    ) -> tuple[str, list[dict[str, Any]], bool]:
        """
        Build a context string from search results, capped at _MAX_CONTEXT_CHARS.

        Returns:
            context     — assembled text block for the LLM prompt
            sources     — list of {source, title, course_name} dicts
            used_memory — True if any result came from memory_records
        """
        context_parts: list[str] = []
        sources: list[dict[str, Any]] = []
        used_memory = False
        total_chars = 0

        for result in results:
            source_type = result.get("source", "")
            text = str(result.get("text") or "").strip()
            title = result.get("title") or ""
            course_name = result.get("course_name") or ""

            if not text:
                continue

            if source_type == "memory":
                used_memory = True
                signal_type = result.get("signal_type") or "memory"
                label = f"[Memory — {signal_type}] {title}".strip(" —")
            elif source_type == "canvas_chunk":
                label = f"[Course material: {course_name}] {title}".strip()
            elif source_type == "quiz_question":
                label = f"[Quiz — {course_name}] {title}".strip()
            else:
                label = f"[{source_type}] {title}".strip()

            entry = f"{label}\n{text}"
            remaining = _MAX_CONTEXT_CHARS - total_chars

            if remaining <= 0:
                break

            if len(entry) > remaining:
                entry = entry[:remaining]

            context_parts.append(entry)
            total_chars += len(entry)

            sources.append(
                {
                    "source": source_type,
                    "title": title,
                    "course_name": course_name,
                }
            )

        context = "\n\n".join(context_parts) if context_parts else "No relevant context found."
        return context, sources, used_memory
