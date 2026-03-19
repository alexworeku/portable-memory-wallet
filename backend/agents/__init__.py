"""
Agentic layer — LLM-backed agents that replace hard-coded logic with
reasoning-driven decisions.

Agents:
  CanvasAgent         — extracts & routes Canvas LMS data into memory buckets
  MemoryManagerAgent  — routes free-form text to the right bucket(s)
  ConsolidationAgent  — consolidates short-term memories into durable insights
  StudyCoachAgent     — generates prioritised study recommendations
"""
from backend.agents.canvas_agent import CanvasAgent
from backend.agents.memory_manager import MemoryManagerAgent
from backend.agents.consolidation_agent import ConsolidationAgent
from backend.agents.study_coach import StudyCoachAgent

__all__ = [
    "CanvasAgent",
    "MemoryManagerAgent",
    "ConsolidationAgent",
    "StudyCoachAgent",
]
