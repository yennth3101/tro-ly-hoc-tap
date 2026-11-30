"""Learning-analytics queries over submitted attempts."""
import json
from collections import defaultdict

from db import get_db

L = "ABCD"


def _answers(course_id, student_id=None, chapter_id=None, exam_id=None):
    sql = """SELECT aa.*, a.student_id, a.exam_id, a.submitted_at FROM attempt_answers aa JOIN attempts a ON a.id = aa.attempt_id
             WHERE a.course_id = ? AND a.submitted_at IS NOT NULL"""
    args = [course_id]
    for col, v in (("a.student_id", student_id), ("aa.chapter_id", chapter_id), ("a.exam_id", exam_id)):
        if v:
            sql += f" AND {col} = ?"
            args.append(v)
    return get_db().execute(sql, args).fetchall()


def _group(rows, key, extra=None):
    acc = defaultdict(lambda: {"total": 0, "wrong": 0, "students": set()})
    for r in rows:
        k = key(r) or "Chưa phân loại"
        a = acc[k]
        a["total"] += 1
        a["wrong"] += 0 if r["correct"] else 1
        a["students"].add(r["student_id"])
        if extra:
            a.update(extra(r))
    out = [dict(name=k, total=v["total"], wrong=v["wrong"], rate=v["wrong"] / v["total"], correct_rate=1 - v["wrong"] / v["total"],
                students=len(v["students"]), **{x: v[x] for x in v if x not in ("total", "wrong", "students")}) for k, v in acc.items()]
    return sorted(out, key=lambda o: (-o["rate"], -o["wrong"]))


def chapter_names(course_id):
    return {r["id"]: r["title"] for r in get_db().execute("SELECT id, title FROM chapters WHERE course_id = ?", (course_id,))}


def breakdown(course_id, student_id=None, chapter_id=None, exam_id=None, skill=None):
    rows = _answers(course_id, student_id, chapter_id, exam_id)
    if skill:
        rows = [r for r in rows if (r["skill_type"] or "Kiến thức") == skill]
    names = chapter_names(course_id)
    return dict(
        rows=rows,
        chapters=_group(rows, lambda r: names.get(r["chapter_id"])),
        topics=_group(rows, lambda r: r["topic"]),
        components=_group(rows, lambda r: r["component"] or r["topic"], lambda r: {"skill_type": r["skill_type"] or "Kiến thức"}),
        levels=sorted(_group(rows, lambda r: r["level"]), key=lambda o: ["Nhận biết", "Thông hiểu", "Vận dụng", "Vận dụng cao"].index(o["name"]) if o["name"] in ("Nhận biết", "Thông hiểu", "Vận dụng", "Vận dụng cao") else 9),
        skill_types=_group(rows, lambda r: r["skill_type"] or "Kiến thức"),
    )


def common_errors(rows, limit=30):
    """Misconceptions attached to chosen distractors, grouped."""
    acc = defaultdict(lambda: {"n": 0, "students": set(), "component": "", "examples": set()})
    for r in rows:
        if r["correct"]:
            continue
        if r["chosen"] is None:
            label = "Bỏ trống câu hỏi"
        else:
            errs = json.loads(r["errors"] or "[]")
            label = (errs[r["chosen"]] if r["chosen"] < len(errs) else "") or "Chọn sai (chưa gắn mô tả lỗi)"
        a = acc[(label, r["component"] or r["topic"] or "Chưa phân loại")]
        a["n"] += 1
        a["students"].add(r["student_id"])
        a["examples"].add(r["stem"][:120])
    out = [dict(error=k[0], component=k[1], n=v["n"], students=len(v["students"]), examples=sorted(v["examples"])[:3]) for k, v in acc.items()]
    return sorted(out, key=lambda o: (-o["students"], -o["n"]))[:limit]


def errors_by_component(errors):
    acc = defaultdict(list)
    for e in errors:
        acc[e["component"]].append(e)
    return sorted(acc.items(), key=lambda kv: -sum(e["n"] for e in kv[1]))


def hard_questions(rows, limit=15):
    acc = {}
    for r in rows:
        key = (r["question_id"], r["stem"])
        a = acc.setdefault(key, {"qid": r["question_id"], "chapter_id": r["chapter_id"], "stem": r["stem"], "topic": r["topic"], "component": r["component"], "level": r["level"], "n": 0, "wrong": 0,
                                 "picks": defaultdict(int), "opts": None, "errors": None, "answer_text": None})
        opts = json.loads(r["options"])
        errs = json.loads(r["errors"] or "[]")
        a["n"] += 1
        a["answer_text"] = opts[r["answer"]]
        if not r["correct"]:
            a["wrong"] += 1
            if r["chosen"] is None:
                a["picks"][("Bỏ trống", "")] += 1
            else:
                a["picks"][(opts[r["chosen"]], errs[r["chosen"]] if r["chosen"] < len(errs) else "")] += 1
    out = [dict(qid=v["qid"], chapter_id=v["chapter_id"], stem=v["stem"], topic=v["topic"], component=v["component"], level=v["level"], n=v["n"], wrong=v["wrong"],
                rate=v["wrong"] / v["n"], right=v["answer_text"],
                picks=sorted(((t, e, k) for (t, e), k in v["picks"].items()), key=lambda x: -x[2]))
           for v in acc.values() if v["wrong"]]
    return sorted(out, key=lambda o: (-o["rate"], -o["wrong"]))[:limit]


def completion(course_id, student_id):
    db = get_db()
    total = db.execute("SELECT COUNT(*) FROM materials WHERE course_id = ? AND published = 1", (course_id,)).fetchone()[0]
    done = db.execute("""SELECT COUNT(*) FROM progress p JOIN materials m ON m.id = p.material_id
                         WHERE p.course_id = ? AND p.student_id = ? AND m.published = 1""", (course_id, student_id)).fetchone()[0]
    return done, total


def lesson_completion(course_id, student_id):
    """[(chapter_title, lesson_title, done, total)] for lessons that have published materials."""
    return get_db().execute("""
        SELECT c.title AS chapter, l.title AS lesson, COUNT(m.id) AS total, COUNT(p.material_id) AS done
        FROM lessons l JOIN chapters c ON c.id = l.chapter_id
        JOIN materials m ON m.lesson_id = l.id AND m.published = 1
        LEFT JOIN progress p ON p.material_id = m.id AND p.student_id = ?
        WHERE l.course_id = ? GROUP BY l.id ORDER BY c.position, c.id, l.position, l.id""", (student_id, course_id)).fetchall()


def progress_series(course_id, student_id, exams_only=False):
    rows = get_db().execute(f"""SELECT title, score, total, submitted_at, exam_id FROM attempts
                                WHERE course_id = ? AND student_id = ? AND submitted_at IS NOT NULL {"AND exam_id IS NOT NULL" if exams_only else ""}
                                ORDER BY submitted_at""", (course_id, student_id)).fetchall()
    return [(r["title"], 10 * r["score"] / r["total"]) for r in rows]


def trend(series):
    """Difference between the mean of the last 3 and the first 3 scores."""
    if len(series) < 2:
        return None
    vals = [v for _, v in series]
    k = min(3, len(vals) // 2) or 1
    return sum(vals[-k:]) / k - sum(vals[:k]) / k


def student_overview(course_id):
    db = get_db()
    students = db.execute("""SELECT u.id, u.full_name, u.student_code, u.username, u.class_name FROM enrollments e JOIN users u ON u.id = e.student_id
                             WHERE e.course_id = ? ORDER BY u.full_name""", (course_id,)).fetchall()
    total_mat = db.execute("SELECT COUNT(*) FROM materials WHERE course_id = ? AND published = 1", (course_id,)).fetchone()[0]
    out = []
    for s in students:
        att = db.execute("""SELECT COUNT(*) AS n, SUM(exam_id IS NOT NULL) AS n_exam, AVG(10.0 * score / total) AS avg,
                            MAX(submitted_at) AS last FROM attempts WHERE course_id = ? AND student_id = ? AND submitted_at IS NOT NULL""",
                         (course_id, s["id"])).fetchone()
        done = db.execute("""SELECT COUNT(*) FROM progress p JOIN materials m ON m.id = p.material_id
                             WHERE p.course_id = ? AND p.student_id = ? AND m.published = 1""", (course_id, s["id"])).fetchone()[0]
        series = progress_series(course_id, s["id"])
        out.append(dict(id=s["id"], name=s["full_name"], code=s["student_code"], username=s["username"], class_name=s["class_name"] or "", n=att["n"], n_exam=att["n_exam"] or 0,
                        avg=att["avg"], last=att["last"], done=done, total_mat=total_mat,
                        completion=(done / total_mat) if total_mat else None, series=series, trend=trend(series)))
    return sorted(out, key=lambda s: (s["avg"] is None, s["avg"] or 0))


def exam_summary(course_id):
    db = get_db()
    n_students = db.execute("SELECT COUNT(*) FROM enrollments WHERE course_id = ?", (course_id,)).fetchone()[0]
    rows = db.execute("""SELECT e.id, e.title, e.published, COUNT(a.id) AS n, COUNT(DISTINCT a.student_id) AS takers,
                         AVG(10.0 * a.score / a.total) AS avg, MIN(10.0 * a.score / a.total) AS lo, MAX(10.0 * a.score / a.total) AS hi
                         FROM exams e LEFT JOIN attempts a ON a.exam_id = e.id AND a.submitted_at IS NOT NULL
                         WHERE e.course_id = ? GROUP BY e.id ORDER BY e.created_at""", (course_id,)).fetchall()
    return [dict(r) | {"n_students": n_students} for r in rows]


def score_distribution(exam_id):
    rows = get_db().execute("SELECT 10.0 * score / total AS s FROM attempts WHERE exam_id = ? AND submitted_at IS NOT NULL", (exam_id,)).fetchall()
    bins = [0] * 5  # 0-<4, 4-<5, 5-<7, 7-<8.5, 8.5-10
    for r in rows:
        s = r["s"]
        bins[0 if s < 4 else 1 if s < 5 else 2 if s < 7 else 3 if s < 8.5 else 4] += 1
    return list(zip(["Dưới 4", "4 – dưới 5", "5 – dưới 7", "7 – dưới 8,5", "8,5 – 10"], bins))
