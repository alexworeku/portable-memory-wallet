import unittest

from app.policy import filter_memory_for_context


def sample_snapshot() -> dict:
    return {
        "schema_version": "LearnerContext.v0.1",
        "learner_id": "asu_demo_user_001",
        "updated_at": "2026-03-02T19:23:11Z",
        "profile": {
            "timezone": "America/Phoenix",
            "preferred_modality": ["practice_problems", "concise_explanations"],
            "study_block_minutes": 25,
            "accessibility_needs": [],
            "language": "en",
            "provenance": {},
        },
        "lms": {"canvas": {"base_url": "https://canvas.example", "last_sync_at": "2026-03-02T19:20:00Z"}},
        "courses": [
            {
                "course_id": "canvas:12345",
                "name": "STAT 501",
                "code": "STAT501",
                "term": "Spring 2026",
                "instructors": ["Dr. Example"],
                "provenance": {"source": "canvas", "captured_at": "2026-03-02T19:20:00Z"},
            }
        ],
        "deadlines": [
            {
                "deadline_id": "canvas:12345:assignment:111",
                "course_id": "canvas:12345",
                "type": "assignment",
                "title": "Homework 3",
                "due_at": "2026-03-05T06:59:00Z",
                "points_possible": 20,
                "url": "https://example/assignments/111",
                "provenance": {"source": "canvas", "captured_at": "2026-03-02T19:20:00Z"},
            },
            {
                "deadline_id": "canvas:12345:quiz:222",
                "course_id": "canvas:12345",
                "type": "quiz",
                "title": "Quiz 2",
                "due_at": "2026-03-06T06:59:00Z",
                "time_limit_minutes": 30,
                "url": "https://example/quizzes/222",
                "provenance": {"source": "canvas", "captured_at": "2026-03-02T19:20:00Z"},
            },
        ],
        "announcements": [
            {
                "announcement_id": "canvas:12345:announcement:555",
                "course_id": "canvas:12345",
                "title": "Exam review session",
                "posted_at": "2026-03-01T18:00:00Z",
                "url": "https://example/announcements/555",
                "provenance": {"source": "canvas", "captured_at": "2026-03-02T19:20:00Z"},
            }
        ],
        "learning_state": {
            "active_goals": [
                {
                    "goal_id": "goal:1",
                    "text": "Prepare for Quiz 2",
                    "course_id": "canvas:12345",
                    "target_date": "2026-03-06T06:59:00Z",
                    "provenance": {"source": "user", "captured_at": "2026-03-02T19:05:00Z"},
                }
            ],
            "weak_topics": [
                {
                    "topic": "p-values",
                    "course_id": "canvas:12345",
                    "confidence": 0.3,
                    "last_updated_at": "2026-03-02T19:10:00Z",
                    "notes": "Needs practice",
                    "provenance": {"source": "user", "captured_at": "2026-03-02T19:10:00Z"},
                }
            ],
        },
    }


class PolicyTests(unittest.TestCase):
    def test_tutor_exam_prep_filters_context(self) -> None:
        filtered = filter_memory_for_context(sample_snapshot(), "tutor", "exam_prep")
        self.assertIn("profile", filtered)
        self.assertEqual(len(filtered["deadlines"]), 1)
        self.assertEqual(filtered["deadlines"][0]["type"], "quiz")
        self.assertIn("weak_topics", filtered["learning_state"])
        self.assertNotIn("lms", filtered)

    def test_general_qna_minimizes_fields(self) -> None:
        filtered = filter_memory_for_context(sample_snapshot(), "tutor", "general_qna")
        self.assertEqual(filtered["deadlines"], [])
        self.assertEqual(filtered["learning_state"], {})

    def test_advisor_gets_titles_only_for_announcements(self) -> None:
        filtered = filter_memory_for_context(sample_snapshot(), "advisor", "planning")
        self.assertIn("announcements", filtered)
        self.assertNotIn("url", filtered["announcements"][0])


if __name__ == "__main__":
    unittest.main()
