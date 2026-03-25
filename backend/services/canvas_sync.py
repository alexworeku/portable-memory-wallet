"""
Canvas sync orchestration service.
Pulls content from Canvas LMS and stores it as documents + chunks in PostgreSQL.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any

from backend import createai_client, db
from backend.canvas_adapter import CanvasAdapter, CanvasError
from backend.services.chunker import chunk_text
from backend.services.document_processor import detect_file_type, extract_text
from backend.services.embeddings import get_embedding, get_embeddings_batch

logger = logging.getLogger(__name__)

_ASSESSMENT_SUMMARY_SYSTEM = """
You are a concise academic record summarizer. Given a graded assignment or quiz result,
write exactly 2-3 sentences covering: what was assessed, how the student performed,
and any notable instructor feedback. Be specific and factual. Output only the summary sentences.
"""


def sync_all(
    learner_id: str,
    adapter: CanvasAdapter,
    course_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Sync all Canvas courses for a learner."""
    saved = 0
    skipped = 0
    errors: list[str] = []

    try:
        courses = adapter.get_courses()
    except CanvasError as e:
        return {"saved": 0, "skipped": 0, "errors": [str(e)]}

    for course in courses:
        cid = str(course.get("id", ""))
        if course_ids and cid not in course_ids:
            continue
        try:
            result = sync_course(learner_id, adapter, course)
            saved += result["saved"]
            skipped += result["skipped"]
            errors.extend(result["errors"])
        except Exception as e:
            errors.append(f"Course {cid}: {e}")

    return {"saved": saved, "skipped": skipped, "errors": errors}


def sync_course(
    learner_id: str,
    adapter: CanvasAdapter,
    course: dict,
) -> dict[str, Any]:
    """Sync a single Canvas course."""
    saved = 0
    skipped = 0
    errors: list[str] = []

    course_id = str(course.get("id", ""))
    course_name = course.get("name", "")

    # Build module lookup map once for this course (page url slug → module name)
    module_map: dict[str, str] = {}
    try:
        modules = adapter.get_modules(course_id)
        for mod in modules:
            mod_name = mod.get("name", "")
            for item in mod.get("items", []):
                page_url = item.get("page_url") or item.get("url") or ""
                if page_url:
                    module_map[page_url] = mod_name
    except Exception:
        pass  # Module map is best-effort

    # --- Syllabus ---
    try:
        syllabus = adapter.get_syllabus(course_id)
        body = syllabus.get("syllabus_body") or ""
        if body:
            text = _html_to_markdown(body)
            r = _upsert_document(
                learner_id=learner_id,
                course_id=course_id,
                course_name=course_name,
                content_type="syllabus",
                title=f"{course_name} — Syllabus",
                text=text,
                canvas_url=f"/courses/{course_id}/assignments/syllabus",
            )
            saved += r["saved"]
            skipped += r["skipped"]
    except Exception as e:
        errors.append(f"Syllabus {course_id}: {e}")

    # --- Pages ---
    try:
        pages = adapter.get_pages(course_id)
        for page in pages:
            try:
                full = adapter.get_page_body(course_id, page.get("url", ""))
                body = full.get("body") or ""
                if not body:
                    continue
                text = _html_to_markdown(body)
                page_url_slug = page.get("url", "")
                module_name = module_map.get(page_url_slug)
                r = _upsert_document(
                    learner_id=learner_id,
                    course_id=course_id,
                    course_name=course_name,
                    content_type="page",
                    title=page.get("title", "Page"),
                    text=text,
                    canvas_url=f"/courses/{course_id}/pages/{page_url_slug}",
                    module_name=module_name,
                )
                saved += r["saved"]
                skipped += r["skipped"]
            except Exception as e:
                errors.append(f"Page {page.get('url')}: {e}")
    except Exception as e:
        errors.append(f"Pages {course_id}: {e}")

    # --- Files ---
    r = _sync_files(learner_id, adapter, course_id, course_name)
    saved += r["saved"]
    skipped += r["skipped"]
    errors.extend(r["errors"])

    # --- Announcements ---
    try:
        announcements = adapter.get_announcements(course_id)
        for ann in announcements:
            try:
                body = ann.get("message") or ""
                text = _html_to_markdown(body)
                if not text:
                    continue
                r = _upsert_document(
                    learner_id=learner_id,
                    course_id=course_id,
                    course_name=course_name,
                    content_type="announcement",
                    title=ann.get("title", "Announcement"),
                    text=text,
                    canvas_url=ann.get("html_url"),
                )
                saved += r["saved"]
                skipped += r["skipped"]
            except Exception as e:
                errors.append(f"Announcement {ann.get('id')}: {e}")
    except Exception as e:
        errors.append(f"Announcements {course_id}: {e}")

    # --- Assignments (descriptions + embedded submission data) ---
    try:
        assignments = adapter.get_assignments(course_id)
        for asgn in assignments:
            try:
                desc = _html_to_markdown(asgn.get("description") or "")
                if desc:
                    r = _upsert_document(
                        learner_id=learner_id,
                        course_id=course_id,
                        course_name=course_name,
                        content_type="assignment",
                        title=asgn.get("name", "Assignment"),
                        text=desc,
                        canvas_url=asgn.get("html_url"),
                    )
                    saved += r["saved"]
                    skipped += r["skipped"]

                # Inline submission data (basic score from assignments endpoint)
                sub = asgn.get("submission") or {}
                if sub and sub.get("score") is not None:
                    _upsert_assessment(
                        learner_id=learner_id,
                        course_id=course_id,
                        course_name=course_name,
                        assignment_id=str(asgn["id"]),
                        assignment_title=asgn.get("name", ""),
                        assessment_type="assignment",
                        score=sub.get("score"),
                        points_possible=asgn.get("points_possible"),
                        is_late=sub.get("late", False),
                        is_missing=sub.get("missing", False),
                        submitted_at=sub.get("submitted_at"),
                        graded_at=sub.get("graded_at"),
                        rubric_assessment=sub.get("rubric_assessment"),
                    )
            except Exception as e:
                errors.append(f"Assignment {asgn.get('id')}: {e}")
    except Exception as e:
        errors.append(f"Assignments {course_id}: {e}")

    # --- Full submissions with instructor comments and rubric ---
    r = _sync_submission_comments(learner_id, adapter, course_id, course_name)
    saved += r["saved"]
    skipped += r["skipped"]
    errors.extend(r["errors"])

    # --- Discussions ---
    r = _sync_discussions(learner_id, adapter, course_id, course_name)
    saved += r["saved"]
    skipped += r["skipped"]
    errors.extend(r["errors"])

    # --- Quizzes (descriptions + submissions + question-level detail) ---
    r = _sync_quizzes(learner_id, adapter, course_id, course_name)
    saved += r["saved"]
    skipped += r["skipped"]
    errors.extend(r["errors"])

    return {"saved": saved, "skipped": skipped, "errors": errors}


# ---------------------------------------------------------------------------
# New sync helpers
# ---------------------------------------------------------------------------

def _sync_files(
    learner_id: str,
    adapter: CanvasAdapter,
    course_id: str,
    course_name: str,
) -> dict[str, Any]:
    """Download and parse all course files into searchable documents."""
    saved = 0
    skipped = 0
    errors: list[str] = []
    try:
        files = adapter.get_files(course_id)
        for f in files:
            try:
                filename = f.get("filename") or f.get("display_name") or ""
                url = f.get("url") or f.get("download_url") or ""
                if not url:
                    continue
                file_type = detect_file_type(filename, f.get("content-type"))
                if file_type not in ("html", "pdf", "docx", "pptx", "txt", "md"):
                    continue  # Skip images, videos, etc.
                content = adapter.download_file(url)
                if not content:
                    continue
                text = extract_text(content, file_type)
                if not text or not text.strip():
                    continue
                r = _upsert_document(
                    learner_id=learner_id,
                    course_id=course_id,
                    course_name=course_name,
                    content_type="file",
                    file_type=file_type,
                    title=f.get("display_name") or filename,
                    text=text,
                    canvas_url=f.get("url"),
                )
                saved += r["saved"]
                skipped += r["skipped"]
            except Exception as e:
                errors.append(f"File {f.get('id')}: {e}")
    except Exception as e:
        errors.append(f"Files {course_id}: {e}")
    return {"saved": saved, "skipped": skipped, "errors": errors}


def _sync_discussions(
    learner_id: str,
    adapter: CanvasAdapter,
    course_id: str,
    course_name: str,
) -> dict[str, Any]:
    """Sync discussion topics and their entries as searchable documents."""
    saved = 0
    skipped = 0
    errors: list[str] = []
    try:
        topics = adapter.get_discussion_topics(course_id)
        for topic in topics:
            try:
                topic_id = topic.get("id")
                title = topic.get("title", "Discussion")
                parts: list[str] = []

                msg = _html_to_markdown(topic.get("message") or "")
                if msg:
                    parts.append(msg)

                try:
                    entries = adapter.get_discussion_entries(course_id, topic_id)
                    for entry in entries:
                        entry_text = _html_to_markdown(entry.get("message") or "")
                        if entry_text:
                            author = entry.get("user_name") or "Student"
                            parts.append(f"**{author}**: {entry_text}")
                        # Nested replies
                        for reply in (entry.get("recent_replies") or entry.get("replies") or []):
                            reply_text = _html_to_markdown(reply.get("message") or "")
                            if reply_text:
                                reply_author = reply.get("user_name") or "Student"
                                parts.append(f"  **{reply_author}**: {reply_text}")
                except Exception:
                    pass

                text = "\n\n".join(parts)
                if not text.strip():
                    continue

                r = _upsert_document(
                    learner_id=learner_id,
                    course_id=course_id,
                    course_name=course_name,
                    content_type="discussion",
                    title=title,
                    text=text,
                    canvas_url=topic.get("html_url"),
                )
                saved += r["saved"]
                skipped += r["skipped"]
            except Exception as e:
                errors.append(f"Discussion {topic.get('id')}: {e}")
    except Exception as e:
        errors.append(f"Discussions {course_id}: {e}")
    return {"saved": saved, "skipped": skipped, "errors": errors}


def _sync_quizzes(
    learner_id: str,
    adapter: CanvasAdapter,
    course_id: str,
    course_name: str,
) -> dict[str, Any]:
    """Sync quiz descriptions, submissions, and per-question results."""
    saved = 0
    skipped = 0
    errors: list[str] = []
    try:
        quizzes = adapter.get_quizzes(course_id)
        for quiz in quizzes:
            quiz_id = str(quiz.get("id", ""))
            try:
                # Quiz description as document
                desc = _html_to_markdown(quiz.get("description") or "")
                if desc:
                    r = _upsert_document(
                        learner_id=learner_id,
                        course_id=course_id,
                        course_name=course_name,
                        content_type="quiz",
                        title=quiz.get("title", "Quiz"),
                        text=desc,
                        canvas_url=quiz.get("html_url"),
                    )
                    saved += r["saved"]
                    skipped += r["skipped"]

                # Quiz submissions + per-question detail
                try:
                    submissions = adapter.get_quiz_submissions(course_id, quiz_id)
                    for sub in submissions:
                        score = sub.get("score")
                        if score is None:
                            continue

                        sub_id = sub.get("id")
                        attempt = sub.get("attempt", 1)
                        points_possible = sub.get("quiz_points_possible") or quiz.get("points_possible")

                        assessment_id = _upsert_assessment(
                            learner_id=learner_id,
                            course_id=course_id,
                            course_name=course_name,
                            assignment_id=f"quiz_{quiz_id}",
                            assignment_title=quiz.get("title", "Quiz"),
                            assessment_type="quiz",
                            score=score,
                            points_possible=points_possible,
                            is_late=False,
                            is_missing=False,
                            submitted_at=sub.get("started_at"),
                            graded_at=sub.get("end_at"),
                        )

                        # Per-question results with embeddings
                        try:
                            questions = adapter.get_quiz_submission_questions(sub_id, attempt)
                            for q in questions:
                                _upsert_quiz_question(
                                    learner_id=learner_id,
                                    assessment_id=assessment_id,
                                    course_id=course_id,
                                    quiz_id=quiz_id,
                                    question=q,
                                )
                        except Exception as qe:
                            errors.append(f"Quiz questions {quiz_id}/{sub_id}: {qe}")

                        # LLM summary for this quiz result
                        if assessment_id:
                            _maybe_generate_assessment_summary(
                                learner_id=learner_id,
                                course_id=course_id,
                                course_name=course_name,
                                assessment_id=assessment_id,
                                assignment_title=quiz.get("title", "Quiz"),
                                score=score,
                                points_possible=points_possible,
                                rubric_assessment=None,
                                instructor_feedback=None,
                            )
                except Exception as se:
                    errors.append(f"Quiz submissions {quiz_id}: {se}")

            except Exception as e:
                errors.append(f"Quiz {quiz_id}: {e}")
    except Exception as e:
        errors.append(f"Quizzes {course_id}: {e}")
    return {"saved": saved, "skipped": skipped, "errors": errors}


def _sync_submission_comments(
    learner_id: str,
    adapter: CanvasAdapter,
    course_id: str,
    course_name: str,
) -> dict[str, Any]:
    """Pull full submissions with instructor comments and rubric assessments."""
    saved = 0
    skipped = 0
    errors: list[str] = []
    try:
        submissions = adapter.get_submission_summary(course_id)
        for sub in submissions:
            try:
                assignment = sub.get("assignment") or {}
                assignment_id = str(sub.get("assignment_id") or assignment.get("id") or "")
                if not assignment_id:
                    continue

                # Concatenate instructor comments (exclude self-comments)
                comments = sub.get("submission_comments") or []
                feedback_parts = [
                    c.get("comment", "")
                    for c in comments
                    if c.get("comment") and c.get("author_id") != sub.get("user_id")
                ]
                instructor_feedback = "\n".join(feedback_parts) or None

                rubric = sub.get("rubric_assessment")
                score = sub.get("score")
                points_possible = assignment.get("points_possible")

                if score is not None or instructor_feedback:
                    assessment_id = _upsert_assessment(
                        learner_id=learner_id,
                        course_id=course_id,
                        course_name=course_name,
                        assignment_id=assignment_id,
                        assignment_title=assignment.get("name", "Assignment"),
                        assessment_type="assignment",
                        score=score,
                        points_possible=points_possible,
                        is_late=sub.get("late", False),
                        is_missing=sub.get("missing", False),
                        submitted_at=sub.get("submitted_at"),
                        graded_at=sub.get("graded_at"),
                        rubric_assessment=rubric,
                        instructor_feedback=instructor_feedback,
                    )
                    if assessment_id:
                        _maybe_generate_assessment_summary(
                            learner_id=learner_id,
                            course_id=course_id,
                            course_name=course_name,
                            assessment_id=assessment_id,
                            assignment_title=assignment.get("name", "Assignment"),
                            score=score,
                            points_possible=points_possible,
                            rubric_assessment=rubric,
                            instructor_feedback=instructor_feedback,
                        )
            except Exception as e:
                errors.append(f"Submission {sub.get('id')}: {e}")
    except Exception as e:
        errors.append(f"Submission comments {course_id}: {e}")
    return {"saved": saved, "skipped": skipped, "errors": errors}


# ---------------------------------------------------------------------------
# Core upsert helpers
# ---------------------------------------------------------------------------

def _upsert_document(
    *,
    learner_id: str,
    course_id: str,
    course_name: str,
    content_type: str,
    title: str,
    text: str,
    canvas_url: str | None = None,
    module_name: str | None = None,
    module_id: str | None = None,
    file_type: str | None = None,
) -> dict[str, int]:
    if not text or not text.strip():
        return {"saved": 0, "skipped": 0}

    content_hash = _hash(text)

    existing = db.query_one(
        "SELECT id FROM canvas_documents WHERE learner_id=%s AND course_id=%s AND title=%s AND content_hash=%s",
        (learner_id, course_id, title, content_hash),
    )
    if existing:
        return {"saved": 0, "skipped": 1}

    # Remove stale version (content changed)
    db.execute(
        "DELETE FROM canvas_documents WHERE learner_id=%s AND course_id=%s AND title=%s",
        (learner_id, course_id, title),
    )

    word_count = len(text.split())

    with db.get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO canvas_documents
                    (learner_id, course_id, course_name, module_id, module_name,
                     content_type, file_type, title, canvas_url, content_hash, extracted_text, word_count)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING id
                """,
                (
                    learner_id, course_id, course_name, module_id, module_name,
                    content_type, file_type, title, canvas_url, content_hash, text, word_count,
                ),
            )
            doc_id = cur.fetchone()[0]

    # Chunk + embed
    chunks = chunk_text(text)
    if chunks:
        chunk_texts = [c["text"] for c in chunks]
        embeddings = get_embeddings_batch(chunk_texts)

        with db.get_conn() as conn:
            with conn.cursor() as cur:
                for chunk, emb in zip(chunks, embeddings):
                    emb_val = emb if emb else None
                    cur.execute(
                        """
                        INSERT INTO canvas_chunks
                            (document_id, learner_id, course_id, course_name, module_name,
                             content_type, chunk_text, heading, chunk_index, embedding, fts_index)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector,
                                to_tsvector('english', %s))
                        """,
                        (
                            doc_id, learner_id, course_id, course_name, module_name,
                            content_type, chunk["text"], chunk.get("heading"),
                            chunk["chunk_index"], emb_val, chunk["text"],
                        ),
                    )

    return {"saved": 1, "skipped": 0}


def _upsert_assessment(
    *,
    learner_id: str,
    course_id: str,
    course_name: str,
    assignment_id: str,
    assignment_title: str,
    assessment_type: str = "assignment",
    score: float | None,
    points_possible: float | None,
    is_late: bool = False,
    is_missing: bool = False,
    submitted_at: str | None = None,
    graded_at: str | None = None,
    rubric_assessment: dict | None = None,
    instructor_feedback: str | None = None,
) -> str | None:
    """Upsert an assessment record. Returns the record UUID string."""
    percentage = None
    if score is not None and points_possible and points_possible > 0:
        percentage = round((score / points_possible) * 100, 1)

    with db.get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO canvas_assessments
                    (learner_id, course_id, course_name, assignment_id, assignment_title,
                     assessment_type, score, points_possible, percentage,
                     is_late, is_missing, submitted_at, graded_at, rubric_assessment, instructor_feedback)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (learner_id, course_id, assignment_id) DO UPDATE SET
                    score=EXCLUDED.score,
                    percentage=EXCLUDED.percentage,
                    is_late=EXCLUDED.is_late,
                    is_missing=EXCLUDED.is_missing,
                    graded_at=EXCLUDED.graded_at,
                    rubric_assessment=COALESCE(EXCLUDED.rubric_assessment, canvas_assessments.rubric_assessment),
                    instructor_feedback=COALESCE(EXCLUDED.instructor_feedback, canvas_assessments.instructor_feedback)
                RETURNING id
                """,
                (
                    learner_id, course_id, course_name, assignment_id, assignment_title,
                    assessment_type, score, points_possible, percentage,
                    is_late, is_missing, submitted_at, graded_at,
                    json.dumps(rubric_assessment) if rubric_assessment else None,
                    instructor_feedback,
                ),
            )
            row = cur.fetchone()
            return str(row[0]) if row else None


def _upsert_quiz_question(
    *,
    learner_id: str,
    assessment_id: str | None,
    course_id: str,
    quiz_id: str,
    question: dict,
) -> None:
    """Store one quiz question result with an embedding built from Q+A+feedback."""
    question_id = str(
        question.get("id") or question.get("quiz_question_id") or ""
    )
    question_text = question.get("question_text") or question.get("question_name") or ""
    student_answer = _extract_student_answer(question)
    correct_answer = _extract_correct_answer(question)
    is_correct = question.get("correct")
    if isinstance(is_correct, str):
        is_correct = is_correct.lower() == "true"
    points_earned = float(question.get("points") or 0)
    points_possible = float(question.get("points_possible") or 1)
    feedback = question.get("comment") or question.get("feedback") or ""

    # Skip if this question already exists for this assessment
    if question_id and assessment_id:
        existing = db.query_one(
            "SELECT id FROM canvas_quiz_questions WHERE learner_id=%s AND assessment_id=%s::uuid AND question_id=%s",
            (learner_id, assessment_id, question_id),
        )
        if existing:
            return

    # Build embedding from combined question + answer + feedback text
    embedding_parts = []
    if question_text:
        embedding_parts.append(f"Question: {question_text}")
    if student_answer:
        embedding_parts.append(f"Student answered: {student_answer}")
    if correct_answer:
        embedding_parts.append(f"Correct answer: {correct_answer}")
    if feedback:
        embedding_parts.append(f"Feedback: {feedback}")
    embedding_text = "\n".join(embedding_parts)

    embedding = get_embedding(embedding_text) if embedding_text else None

    if embedding:
        db.execute(
            """
            INSERT INTO canvas_quiz_questions
                (learner_id, assessment_id, course_id, quiz_id, question_id,
                 question_text, student_answer, correct_answer, is_correct,
                 points_earned, points_possible, feedback, embedding)
            VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
            """,
            (
                learner_id, assessment_id, course_id, quiz_id, question_id,
                question_text, student_answer, correct_answer, is_correct,
                points_earned, points_possible, feedback, embedding,
            ),
        )
    else:
        db.execute(
            """
            INSERT INTO canvas_quiz_questions
                (learner_id, assessment_id, course_id, quiz_id, question_id,
                 question_text, student_answer, correct_answer, is_correct,
                 points_earned, points_possible, feedback)
            VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                learner_id, assessment_id, course_id, quiz_id, question_id,
                question_text, student_answer, correct_answer, is_correct,
                points_earned, points_possible, feedback,
            ),
        )


def _maybe_generate_assessment_summary(
    *,
    learner_id: str,
    course_id: str,
    course_name: str,
    assessment_id: str,
    assignment_title: str,
    score: float | None,
    points_possible: float | None,
    rubric_assessment: dict | None,
    instructor_feedback: str | None,
) -> None:
    """
    Generate a 2-3 sentence LLM summary of a graded assessment and store it as
    a searchable document (chunked + embedded). This is the primary search surface
    for student performance questions.
    """
    summary_title = f"Assessment Summary: {assignment_title}"

    # Skip if already stored and unchanged
    existing = db.query_one(
        """
        SELECT id FROM canvas_documents
        WHERE learner_id=%s AND course_id=%s AND title=%s AND content_type='assessment_summary'
        """,
        (learner_id, course_id, summary_title),
    )
    if existing:
        return

    # Only summarize graded assessments
    if score is None:
        return

    pct = None
    if points_possible and points_possible > 0:
        pct = round((score / points_possible) * 100, 1)

    prompt_parts = [f"Assignment: {assignment_title}"]
    if pct is not None:
        prompt_parts.append(f"Score: {score}/{points_possible} ({pct}%)")
    else:
        prompt_parts.append(f"Score: {score}")
    if instructor_feedback:
        prompt_parts.append(f"Instructor feedback: {instructor_feedback[:600]}")
    if rubric_assessment:
        prompt_parts.append(f"Rubric assessment: {json.dumps(rubric_assessment)[:400]}")

    prompt = "\n".join(prompt_parts)

    try:
        result = createai_client.chat_query(
            message=prompt,
            system_prompt=_ASSESSMENT_SUMMARY_SYSTEM,
        )
        summary = (
            result.get("response")
            or result.get("text")
            or result.get("answer")
            or result.get("message")
            or ""
        ).strip()
    except Exception as exc:
        logger.warning("Assessment summary LLM call failed for %r: %s", assignment_title, exc)
        return

    if not summary:
        return

    _upsert_document(
        learner_id=learner_id,
        course_id=course_id,
        course_name=course_name,
        content_type="assessment_summary",
        title=summary_title,
        text=summary,
    )


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def _html_to_markdown(html: str) -> str:
    """Convert Canvas HTML to clean Markdown using BeautifulSoup + markdownify."""
    if not html:
        return ""
    try:
        return extract_text(html.encode("utf-8"), "html")
    except Exception:
        # Fallback: strip tags
        text = re.sub(r"<[^>]+>", " ", html)
        return re.sub(r"\s+", " ", text).strip()


def _extract_student_answer(q: dict) -> str:
    """Extract student answer from various Canvas question formats."""
    answer = q.get("answer") or q.get("selected_answer") or ""
    if isinstance(answer, list):
        return ", ".join(str(a) for a in answer)
    return str(answer) if answer else ""


def _extract_correct_answer(q: dict) -> str:
    """Extract correct answer text when available (not a bool flag)."""
    answer = q.get("correct_answer") or ""
    if isinstance(answer, bool):
        return ""
    if isinstance(answer, list):
        return ", ".join(str(a) for a in answer)
    return str(answer) if answer else ""


def _hash(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()
