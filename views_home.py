"""Trang Tổng quan: bảng điều khiển cho giảng viên và sinh viên."""
from flask import render_template

import analytics as an
from core import app, current_course, current_user, login_required
from db import get_db, jload
from views_student import exam_state, recommendations


def teacher_home(c):
    db = get_db()
    one = lambda sql, *a: db.execute(sql, a).fetchone()[0]
    cid = c["id"]
    s = dict(
        chapters=one("SELECT COUNT(*) FROM chapters WHERE course_id = ?", cid),
        materials=one("SELECT COUNT(*) FROM materials WHERE course_id = ?", cid),
        kb=one("SELECT COUNT(*) FROM materials WHERE course_id = ? AND in_kb = 1", cid),
        lectures=one("SELECT COUNT(*) FROM lectures WHERE course_id = ?", cid),
        unreviewed=one("SELECT COUNT(*) FROM lectures WHERE course_id = ? AND reviewed = 0", cid),
        approved=one("SELECT COUNT(*) FROM questions WHERE course_id = ? AND status = 'approved'", cid),
        pending=one("SELECT COUNT(*) FROM questions WHERE course_id = ? AND status = 'pending'", cid),
        exams=one("SELECT COUNT(*) FROM exams WHERE course_id = ? AND published = 1", cid),
        students=one("SELECT COUNT(*) FROM enrollments WHERE course_id = ?", cid),
        attempts=one("SELECT COUNT(*) FROM attempts WHERE course_id = ? AND submitted_at IS NOT NULL", cid),
        avg=one("SELECT AVG(10.0 * score / total) FROM attempts WHERE course_id = ? AND submitted_at IS NOT NULL", cid),
    )
    steps = [
        ("Tạo chương và bài học", s["chapters"] > 0, "t_structure", "Cấu trúc học phần"),
        ("Tải tài liệu lên kho tri thức", s["kb"] > 0, "t_materials", "Tải tài liệu"),
        ("Tạo và duyệt câu hỏi", s["approved"] > 0, "t_questions", "Ngân hàng câu hỏi"),
        ("Tạo và công bố đề kiểm tra", s["exams"] > 0, "t_exam_new", "Tạo đề"),
        ("Mời sinh viên vào học phần", s["students"] > 0, None, "Sao chép link mời"),
    ]
    students = an.student_overview(cid)
    struggling = [x for x in students if x["avg"] is not None and x["avg"] < 5][:5]
    inactive = [x for x in students if not x["n"]]
    recent = db.execute("""SELECT a.title, a.score, a.total, a.submitted_at, u.full_name, a.student_id FROM attempts a JOIN users u ON u.id = a.student_id
                           WHERE a.course_id = ? AND a.submitted_at IS NOT NULL ORDER BY a.submitted_at DESC LIMIT 6""", (cid,)).fetchall()
    from core import LEVELS
    by_level = dict(db.execute("SELECT level, COUNT(*) FROM questions WHERE course_id = ? AND status = 'approved' GROUP BY level", (cid,)).fetchall())
    bins = [0] * 5
    for r in db.execute("SELECT 10.0 * score / total FROM attempts WHERE course_id = ? AND submitted_at IS NOT NULL AND total > 0", (cid,)):
        x = r[0]
        bins[0 if x < 4 else 1 if x < 5 else 2 if x < 7 else 3 if x < 8.5 else 4] += 1
    charts = [
        ("Câu hỏi đã duyệt theo mức độ", "câu", [(lv, by_level.get(lv, 0)) for lv in LEVELS], "t_questions", [1, 2, 3, 4]),
        ("Phân bố điểm các lượt làm bài", "lượt", list(zip(["Dưới 4", "4 – dưới 5", "5 – dưới 7", "7 – dưới 8,5", "8,5 – 10"], bins)), "t_results", [4, 4, 3, 1, 2]),
        ("Tình hình sinh viên", "SV", [
            ("Khá, giỏi (TB ≥ 7)", sum(1 for x in students if x["avg"] is not None and x["avg"] >= 7)),
            ("Trung bình (5 – dưới 7)", sum(1 for x in students if x["avg"] is not None and 5 <= x["avg"] < 7)),
            ("Cần hỗ trợ (TB < 5)", sum(1 for x in students if x["avg"] is not None and x["avg"] < 5)),
            ("Chưa làm bài", len(inactive)),
        ], "t_results", [2, 3, 4, 6]),
    ]
    from datetime import datetime
    h = datetime.now().hour
    greeting = "Chào buổi sáng" if h < 11 else "Chào buổi trưa" if h < 13 else "Chào buổi chiều" if h < 18 else "Chào buổi tối"
    return render_template("home_teacher.html", greeting=greeting, s=s, steps=steps, done_steps=sum(1 for st in steps if st[1]),
                           struggling=struggling, inactive=inactive, recent=recent, charts=charts)


def student_home(c, u):
    db = get_db()
    cid = c["id"]
    done_ids = {r["material_id"] for r in db.execute("SELECT material_id FROM progress WHERE student_id = ? AND course_id = ?", (u["id"], cid))}
    order = db.execute("""SELECT m.id, m.title, ch.title AS chapter, l.title AS lesson FROM materials m
                          LEFT JOIN chapters ch ON ch.id = m.chapter_id LEFT JOIN lessons l ON l.id = m.lesson_id
                          WHERE m.course_id = ? AND m.published = 1
                          ORDER BY ch.position IS NULL, ch.position, ch.id, l.position, l.id, m.title""", (cid,)).fetchall()
    nxt = next((m for m in order if m["id"] not in done_ids), None)
    exams = [(e, exam_state(e, u["id"]), len(jload(e["question_ids"])))
             for e in db.execute("SELECT * FROM exams WHERE course_id = ? AND published = 1 ORDER BY COALESCE(closes_at, 9e12)", (cid,))]
    open_exams = [x for x in exams if x[1]["status"] == "mở" and (x[1]["open_att"] or not x[1]["used"])]
    series = an.progress_series(cid, u["id"])
    bd = an.breakdown(cid, student_id=u["id"])
    return render_template("home_student.html", nxt=nxt, done=len(done_ids & {m["id"] for m in order}), total=len(order),
                           open_exams=open_exams, series=series, recs=recommendations(cid, u["id"], bd)[:3],
                           avg=(sum(v for _, v in series) / len(series)) if series else None)


@app.route("/", endpoint="home")
@login_required(course=False)
def home():
    c, u = current_course(), current_user()
    if not c:
        return render_template("home_empty.html")
    from core import student_preview
    return teacher_home(c) if u["role"] == "teacher" and not student_preview() else student_home(c, u)
