import unittest

from app.orchestrator import apply_progress_update, build_prompt_context, create_progress_event
from app.schema import LearnerContextSnapshot


def snapshot_model() -> LearnerContextSnapshot:
    return LearnerContextSnapshot.model_validate(
        {
            "schema_version": "LearnerContext.v0.1",
            "learner_id": "asu_demo_user_001",
            "updated_at": "2026-03-02T19:23:11Z",
            "profile": {
                "timezone": "America/Phoenix",
                "preferred_modality": ["practice_problems"],
                "study_block_minutes": 25,
                "accessibility_needs": [],
                "language": "en",
                "provenance": {},
            },
            "lms": {"canvas": {"base_url": "https://canvas.example", "last_sync_at": "2026-03-02T19:20:00Z"}},
            "courses": [],
            "deadlines": [],
            "announcements": [],
            "learning_state": {
                "active_goals": [],
                "weak_topics": [
                    {
                        "topic": "hypothesis testing",
                        "course_id": "canvas:12345",
                        "confidence": 0.5,
                        "last_updated_at": "2026-03-02T19:10:00Z",
                        "provenance": {"source": "user", "captured_at": "2026-03-02T19:10:00Z"},
                    }
                ],
            },
        }
    )


class UpdateTests(unittest.TestCase):
    def test_progress_update_decreases_confidence(self) -> None:
        updated = apply_progress_update(
            snapshot_model(),
            course_id="canvas:12345",
            topic="hypothesis testing",
            status="struggled",
            notes="Type I vs II confusion",
        )
        self.assertEqual(updated.learning_state.weak_topics[0].confidence, 0.3)
        self.assertEqual(updated.learning_state.weak_topics[0].notes, "Type I vs II confusion")

    def test_event_creation_uses_append_only_shape(self) -> None:
        event = create_progress_event(
            "asu_demo_user_001",
            course_id="canvas:12345",
            topic="hypothesis testing",
            status="mastered",
        )
        self.assertEqual(event.type, "progress_update")
        self.assertEqual(event.payload["status"], "mastered")

    def test_prompt_context_stays_bounded(self) -> None:
        context = build_prompt_context(
            {
                "profile": {"timezone": "America/Phoenix", "preferred_modality": ["practice_problems"]},
                "courses": [{"course_id": "canvas:12345", "name": "STAT 501", "code": "STAT501"}],
                "deadlines": [
                    {
                        "title": "Quiz 2",
                        "course_id": "canvas:12345",
                        "due_at": "2026-03-06T06:59:00Z",
                    }
                ],
                "learning_state": {
                    "weak_topics": [{"topic": "p-values", "confidence": 0.3}],
                    "active_goals": [{"text": "Prepare for quiz"}],
                },
            },
            "Give me 25 minutes of practice",
        )
        self.assertLessEqual(len(context), 1500)
        self.assertIn("Weak topics:", context)


if __name__ == "__main__":
    unittest.main()
