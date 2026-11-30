"""Phân hệ Sinh viên (giảng viên cũng xem được để kiểm tra)."""
import json
import os
import random
import uuid

from flask import abort, flash, redirect, render_template, request, send_file, session, url_for

import ai
import analytics as an
from core import (LEVELS, fmt_dt, UPLOADS, ai_guard, app, course_structure, current_course, current_user, db_write, is_teacher, login_required,
                  owned, parse_placement, stream_response)
from db import get_db, jdump, jload, now, search_chunks

GRACE = 120  # seconds accepted after an exam deadline


def visible_material(mid):
    m = owned("materials", mid)
    if not m["published"] and not is_teacher():
        abort(404)
    return m


# ---------------- 1. đọc tài liệu ----------------

@app.route("/sv/hoc-lieu", endpoint="s_library")
@login_required()
def s_library():
    db, c, u = get_db(), current_course(), current_user()
    mats = db.execute("""SELECT id, title, kind, file_name, chapter_id, lesson_id, SUBSTR(content, 1, 200) AS preview FROM materials
                         WHERE course_id = ? AND published = 1 ORDER BY title""", (c["id"],)).fetchall()
    lecs = db.execute("SELECT id, title, chapter_id, lesson_id, minutes, updated_at FROM lectures WHERE course_id = ? AND published = 1 ORDER BY title",
                      (c["id"],)).fetchall()
    done = {r["material_id"] for r in db.execute("SELECT material_id FROM progress WHERE student_id = ? AND course_id = ?", (u["id"], c["id"]))}
    lec_done = {r["lecture_id"] for r in db.execute("SELECT lecture_id FROM lecture_progress WHERE student_id = ? AND course_id = ?", (u["id"], c["id"]))}
    ch = request.args.get("chuong", type=int)
    tree = [(chap, lessons) for chap, lessons in course_structure(c["id"]) if not ch or chap["id"] == ch]
    loose = [m for m in mats if not m["chapter_id"]]
    loose_lecs = [l for l in lecs if not l["chapter_id"]]
    return render_template("s_library.html", tree=tree, mats=mats, lecs=lecs, done=done, lec_done=lec_done, loose=loose, loose_lecs=loose_lecs,
                           sel_ch=ch, completion=an.completion(c["id"], u["id"]), tab=request.args.get("tab", "bai-giang"))


@app.route("/sv/doc/<int:mid>", endpoint="s_read")
@login_required()
def s_read(mid):
    db, c, u = get_db(), current_course(), current_user()
    m = visible_material(mid)
    siblings = db.execute("""SELECT id, title FROM materials WHERE course_id = ? AND published = 1 AND chapter_id IS ? AND lesson_id IS ?
                             ORDER BY title""", (c["id"], m["chapter_id"], m["lesson_id"])).fetchall()
    chap = db.execute("SELECT * FROM chapters WHERE id = ?", (m["chapter_id"],)).fetchone() if m["chapter_id"] else None
    les = db.execute("SELECT * FROM lessons WHERE id = ?", (m["lesson_id"],)).fetchone() if m["lesson_id"] else None
    done = db.execute("SELECT 1 FROM progress WHERE student_id = ? AND material_id = ?", (u["id"], mid)).fetchone() is not None
    lectures = db.execute("SELECT id, title FROM lectures WHERE published = 1 AND course_id = ? AND ((lesson_id IS NOT NULL AND lesson_id IS ?) OR (lesson_id IS NULL AND chapter_id IS ?))",
                          (c["id"], m["lesson_id"], m["chapter_id"])).fetchall() if m["chapter_id"] else []
    return render_template("s_read.html", m=m, siblings=siblings, chap=chap, les=les, done=done, lectures=lectures, nxt=next_material(m["id"]))


def material_order(course_id):
    return get_db().execute("""SELECT m.id, m.title FROM materials m LEFT JOIN chapters ch ON ch.id = m.chapter_id LEFT JOIN lessons l ON l.id = m.lesson_id
                               WHERE m.course_id = ? AND m.published = 1
                               ORDER BY ch.position IS NULL, ch.position, ch.id, l.position IS NULL, l.position, l.id, m.title""", (course_id,)).fetchall()


def next_material(mid):
    """The material after this one in the course order that the student has not finished yet (else None)."""
    db, c, u = get_db(), current_course(), current_user()
    order = material_order(c["id"])
    done = {r[0] for r in db.execute("SELECT material_id FROM progress WHERE student_id = ? AND course_id = ?", (u["id"], c["id"]))}
    ids = [m["id"] for m in order]
    start = ids.index(mid) + 1 if mid in ids else 0
    return next((m for m in order[start:] + order[:start] if m["id"] not in done and m["id"] != mid), None)


@app.route("/sv/doc/<int:mid>/xong", methods=["POST"], endpoint="s_read_done")
@login_required()
def s_read_done(mid):
    db, c, u = get_db(), current_course(), current_user()
    visible_material(mid)
    if db.execute("SELECT 1 FROM progress WHERE student_id = ? AND material_id = ?", (u["id"], mid)).fetchone():
        db.execute("DELETE FROM progress WHERE student_id = ? AND material_id = ?", (u["id"], mid))
    else:
        db.execute("INSERT INTO progress VALUES (?,?,?,?)", (u["id"], mid, c["id"], now()))
        db.commit()
        if request.form.get("then") == "next":
            nxt = next_material(mid)
            flash("Đã đánh dấu hoàn thành." + (" Chuyển sang tài liệu tiếp theo." if nxt else " Bạn đã học xong tất cả tài liệu."))
            return redirect(url_for("s_read", mid=nxt["id"]) if nxt else url_for("s_library", tab="tai-lieu"))
        flash("Đã đánh dấu hoàn thành tài liệu này.")
    db.commit()
    return redirect(url_for("s_read", mid=mid))


@app.route("/tep/<int:mid>", endpoint="material_file")
@login_required()
def material_file(mid):
    m = visible_material(mid)
    if not m["file_path"]:
        abort(404)
    path = os.path.join(UPLOADS, m["file_path"])
    if not os.path.exists(path):
        abort(404)
    return send_file(path, as_attachment=True, download_name=m["file_name"])


@app.route("/sv/bai-giang/<int:lid>", endpoint="s_lecture")
@login_required()
def s_lecture(lid):
    lec = owned("lectures", lid)
    if not lec["published"] and not is_teacher():
        abort(404)
    u = current_user()
    done = get_db().execute("SELECT 1 FROM lecture_progress WHERE student_id = ? AND lecture_id = ?", (u["id"], lid)).fetchone() is not None
    return render_template("s_lecture.html", lec=lec, sections=ai.SECTIONS, done=done)


@app.route("/sv/bai-giang/<int:lid>/xong", methods=["POST"], endpoint="s_lecture_done")
@login_required()
def s_lecture_done(lid):
    db, c, u = get_db(), current_course(), current_user()
    lec = owned("lectures", lid)
    if not lec["published"] and not is_teacher():
        abort(404)
    if db.execute("SELECT 1 FROM lecture_progress WHERE student_id = ? AND lecture_id = ?", (u["id"], lid)).fetchone():
        db.execute("DELETE FROM lecture_progress WHERE student_id = ? AND lecture_id = ?", (u["id"], lid))
    else:
        db.execute("INSERT INTO lecture_progress VALUES (?,?,?,?)", (u["id"], lid, c["id"], now()))
        flash("Đã đánh dấu đọc xong bài giảng.")
    db.commit()
    return redirect(url_for("s_lecture", lid=lid))


# ---------------- 2. học với trợ lý AI ----------------

def scope_filter(placement):
    """placement 'c:l' -> (chapter_id, material_ids or None, label)."""
    db, c = get_db(), current_course()
    cid, lid = parse_placement(placement)
    if lid:
        ids = [r["id"] for r in db.execute("SELECT id FROM materials WHERE lesson_id = ? AND published = 1 AND in_kb = 1", (lid,))]
        label = db.execute("SELECT title FROM lessons WHERE id = ?", (lid,)).fetchone()["title"]
        return None, ids or [-1], f"bài “{label}”"
    if cid:
        label = db.execute("SELECT title FROM chapters WHERE id = ?", (cid,)).fetchone()["title"]
        return cid, None, f"chương “{label}”"
    return None, None, "toàn bộ học phần"


@app.route("/sv/tro-ly", endpoint="s_chat")
@login_required()
def s_chat():
    db, c, u = get_db(), current_course(), current_user()
    key = f"thread_{c['id']}"
    if request.args.get("moi") or key not in session:
        session[key] = uuid.uuid4().hex[:12]
    msgs = db.execute("SELECT * FROM chat_messages WHERE course_id = ? AND student_id = ? AND thread = ? ORDER BY id",
                      (c["id"], u["id"], session[key])).fetchall()
    threads = db.execute("""SELECT thread, MIN(created_at) AS t, (SELECT content FROM chat_messages x WHERE x.thread = m.thread AND x.role = 'user' ORDER BY id LIMIT 1) AS first
                            FROM chat_messages m WHERE course_id = ? AND student_id = ? GROUP BY thread ORDER BY t DESC LIMIT 10""", (c["id"], u["id"])).fetchall()
    return render_template("s_chat.html", msgs=msgs, thread=session[key], modes=ai.MODES, mode=request.args.get("che_do", "ask"),
                           placement=request.args.get("pham_vi", ""), threads=threads)


@app.route("/sv/tro-ly/mo/<thread>", endpoint="s_chat_open")
@login_required()
def s_chat_open(thread):
    session[f"thread_{current_course()['id']}"] = thread[:20]
    return redirect(url_for("s_chat"))


@app.route("/api/chat", methods=["POST"], endpoint="api_chat")
@login_required()
def api_chat():
    db, c, u = get_db(), current_course(), current_user()
    mode = request.form.get("mode") if request.form.get("mode") in ai.MODES else "ask"
    thread = request.form["thread"][:20]
    text = request.form.get("message", "").strip()[:4000]
    if not text:
        return stream_response(iter(["[[ERROR]]Câu hỏi trống."]))
    chapter_id, mids, scope_label = scope_filter(request.form.get("placement"))
    hist = [dict(role=r["role"], content=r["content"]) for r in db.execute(
        "SELECT role, content FROM chat_messages WHERE course_id = ? AND student_id = ? AND thread = ? ORDER BY id DESC LIMIT 20",
        (c["id"], u["id"], thread))][::-1]
    while hist and hist[0]["role"] == "assistant":
        hist = hist[1:]
    query = " ".join([m["content"] for m in hist if m["role"] == "user"][-2:] + [text])
    chunks = [dict(r) for r in search_chunks(db, c["id"], query, mids, chapter_id, limit=8, published_only=not is_teacher())]
    sources = ", ".join(dict.fromkeys(ch["title"] for ch in chunks))
    db.execute("INSERT INTO chat_messages (course_id, student_id, mode, thread, role, content, created_at) VALUES (?,?,?,?,?,?,?)",
               (c["id"], u["id"], mode, thread, "user", text, now()))
    db.commit()
    cid, uid = c["id"], u["id"]

    def save(answer):
        db_write("INSERT INTO chat_messages (course_id, student_id, mode, thread, role, content, sources, created_at) VALUES (?,?,?,?,?,?,?,?)",
                 (cid, uid, mode, thread, "assistant", answer, sources, now()))

    def gen():
        if not chunks:
            msg = "Phạm vi này chưa có tài liệu nào trong kho tri thức để AI dựa vào. Hãy chọn phạm vi khác hoặc nhờ giảng viên bổ sung tài liệu."
            save(msg)
            yield msg
            return
        if not ai.available():
            msg = "*AI chưa được bật trên máy chủ. Đây là các đoạn tài liệu liên quan nhất:*\n\n" + "\n\n".join(
                f"**{ch['title']}**\n{ch['text'][:600]}" for ch in chunks[:3])
            save(msg)
            yield msg
            return
        system = ai.SYSTEM_TUTOR.format(course=f"{c['code']} – {c['name']}", scope=scope_label)
        messages = hist + [{"role": "user", "content": ai.tutor_turn(text, mode, chunks)}]
        parts = []
        try:
            for t in ai.stream_text(system, messages, effort="low", model=ai.STUDENT_MODEL):
                parts.append(t)
                yield t
        except Exception as e:
            yield "[[ERROR]]" + ai.friendly_error(e)
            return
        save("".join(parts))
    return stream_response(gen())


# ---------------- 3. trắc nghiệm ----------------

def exam_state(e, student_id):
    db = get_db()
    used = db.execute("SELECT COUNT(*) FROM attempts WHERE exam_id = ? AND student_id = ?", (e["id"], student_id)).fetchone()[0]
    best = db.execute("SELECT MAX(10.0 * score / total) FROM attempts WHERE exam_id = ? AND student_id = ? AND submitted_at IS NOT NULL",
                      (e["id"], student_id)).fetchone()[0]
    open_att = db.execute("SELECT id FROM attempts WHERE exam_id = ? AND student_id = ? AND submitted_at IS NULL", (e["id"], student_id)).fetchone()
    t = now()
    if e["opens_at"] and t < e["opens_at"]:
        status = "chưa mở"
    elif e["closes_at"] and t > e["closes_at"]:
        status = "đã đóng"
    elif e["max_attempts"] and used >= e["max_attempts"] and not open_att:
        status = "hết lượt"
    else:
        status = "mở"
    return dict(used=used, best=best, status=status, open_att=open_att["id"] if open_att else None)


@app.route("/sv/trac-nghiem", endpoint="s_quiz")
@login_required()
def s_quiz():
    db, c, u = get_db(), current_course(), current_user()
    exams = db.execute("SELECT * FROM exams WHERE course_id = ? AND published = 1 ORDER BY COALESCE(closes_at, 9e12), created_at DESC", (c["id"],)).fetchall()
    avail = {r["chapter_id"]: r["n"] for r in db.execute(
        "SELECT chapter_id, COUNT(*) AS n FROM questions WHERE course_id = ? AND status = 'approved' GROUP BY chapter_id", (c["id"],))}
    practice_open = db.execute("SELECT id, title FROM attempts WHERE course_id = ? AND student_id = ? AND submitted_at IS NULL AND exam_id IS NULL",
                               (c["id"], u["id"])).fetchone()
    rows = []
    for e in exams:
        spec = jload(e["spec"], {})
        n = sum(sum(v.values()) for v in spec.get("cmatrix", {}).values()) or len(jload(e["question_ids"]))
        rows.append((e, exam_state(e, u["id"]), n))
    open_rows = [x for x in rows if x[1]["status"] == "mở" or x[1]["open_att"]]
    other_rows = [x for x in rows if x not in open_rows]
    lavail = {r["lesson_id"]: r["n"] for r in db.execute(
        "SELECT lesson_id, COUNT(*) AS n FROM questions WHERE course_id = ? AND status = 'approved' AND lesson_id IS NOT NULL GROUP BY lesson_id", (c["id"],))}
    return render_template("s_quiz.html", exams=rows, open_rows=open_rows, other_rows=other_rows, avail=avail, lavail=lavail,
                           total=sum(avail.values()), practice_open=practice_open, now_ts=now())


def create_attempt(course_id, student_id, exam_id, title, questions, deadline, shuffle_opts=True):
    db = get_db()
    aid = db.execute("INSERT INTO attempts (course_id, student_id, exam_id, title, total, started_at, deadline_at) VALUES (?,?,?,?,?,?,?)",
                     (course_id, student_id, exam_id, title, len(questions), now(), deadline)).lastrowid
    for i, q in enumerate(questions):
        order = list(range(4))
        if shuffle_opts:
            random.shuffle(order)
        opts, errs = jload(q["options"]), jload(q["option_errors"], ["", "", "", ""]) + [""] * 4
        db.execute("""INSERT INTO attempt_answers (attempt_id, question_id, position, stem, options, answer, errors, chapter_id, topic, component,
                      skill_type, level) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (aid, q["id"], i, q["stem"], jdump([opts[k] for k in order]), order.index(q["answer"]), jdump([errs[k] for k in order]),
                    q["chapter_id"], q["topic"], q["component"], q["skill_type"], q["level"]))
    db.commit()
    return aid


@app.route("/sv/de/<int:eid>/lam", methods=["POST"], endpoint="s_exam_start")
@login_required()
def s_exam_start(eid):
    db, c, u = get_db(), current_course(), current_user()
    e = owned("exams", eid)
    if not e["published"] and not is_teacher():
        abort(404)
    st = exam_state(e, u["id"])
    if st["open_att"]:
        return redirect(url_for("s_attempt", aid=st["open_att"]))
    if st["status"] != "mở":
        flash(f"Không thể làm đề này: {st['status']}.")
        return redirect(url_for("s_quiz"))
    if e["randomize"]:
        # each student draws a fresh set from the approved bank, following the exam's chapter/topic/level matrix
        from views_teacher import pick_for_spec
        ids, _short = pick_for_spec(c["id"], jload(e["spec"], {}))
        if not ids:  # bank emptied since the exam was created: fall back to the sample set
            ids = jload(e["question_ids"])
    else:
        ids = jload(e["question_ids"])
    if not ids:
        flash("Đề này hiện không có câu hỏi nào. Hãy báo giảng viên.")
        return redirect(url_for("s_quiz"))
    rows = {r["id"]: r for r in db.execute(f"SELECT * FROM questions WHERE id IN ({','.join('?' * len(ids))})", ids)}
    qs = [rows[i] for i in ids if i in rows]
    if e["shuffle_q"]:
        random.shuffle(qs)
    deadline = now() + e["time_limit"] * 60 if e["time_limit"] else None
    if deadline and e["closes_at"]:
        deadline = min(deadline, e["closes_at"])
    return redirect(url_for("s_attempt", aid=create_attempt(c["id"], u["id"], eid, e["title"], qs, deadline, shuffle_opts=bool(e["shuffle_opts"]))))


@app.route("/sv/luyen-tap", methods=["POST"], endpoint="s_practice_start")
@login_required()
def s_practice_start():
    db, c, u = get_db(), current_course(), current_user()
    f = request.form
    if f.get("chuong") is not None:  # new form: separate chapter / lesson selects
        cid, lid = parse_placement(f"{f.get('chuong', '')}:{f.get('bai', '')}")
    else:
        cid, lid = parse_placement(f.get("placement"))
    n = max(1, min(40, f.get("n", 10, type=int)))
    levels = [lv for lv in f.getlist("levels") if lv in LEVELS] or ([f["level"]] if f.get("level") in LEVELS else [])
    sql, args = "SELECT * FROM questions WHERE course_id = ? AND status = 'approved'", [c["id"]]
    if lid:
        sql += " AND lesson_id = ?"
        args.append(lid)
    elif cid:
        sql += " AND chapter_id = ?"
        args.append(cid)
    if levels and len(levels) < len(LEVELS):
        sql += f" AND level IN ({','.join('?' * len(levels))})"
        args += levels
    qs = db.execute(sql + " ORDER BY RANDOM() LIMIT ?", (*args, n)).fetchall()
    if not qs:
        flash("Chưa có câu hỏi phù hợp cho lựa chọn này.")
        return redirect(url_for("s_quiz"))
    title = "Luyện tập: " + (db.execute("SELECT title FROM lessons WHERE id = ?", (lid,)).fetchone()["title"] if lid
                             else db.execute("SELECT title FROM chapters WHERE id = ?", (cid,)).fetchone()["title"] if cid else "toàn học phần")
    minutes = max(1, min(180, f.get("minutes", 30, type=int))) if f.get("timer") else 0
    return redirect(url_for("s_attempt", aid=create_attempt(c["id"], u["id"], None, title, qs, now() + minutes * 60 if minutes else None)))


def my_attempt(aid):
    a = get_db().execute("SELECT * FROM attempts WHERE id = ? AND course_id = ?", (aid, current_course()["id"])).fetchone()
    if not a or (a["student_id"] != current_user()["id"] and not is_teacher()):
        abort(404)
    return a


def relearn_suggestions(course_id, answers, chapter_names):
    """For each wrong answer, the materials most related to the question; plus a summary by component."""
    db = get_db()
    per, summary = {}, {}
    for r, opts in answers:
        if r["correct"]:
            continue
        hits = search_chunks(db, course_id, f"{r['stem']} {opts[r['answer']]} {r['component']}", chapter_id=r["chapter_id"], limit=4)
        mats = list({h["material_id"]: (h["material_id"], h["title"]) for h in hits}.values())[:2]
        per[r["id"]] = mats
        key = r["component"] or r["topic"] or "Nội dung khác"
        s = summary.setdefault(key, {"n": 0, "chapter": chapter_names.get(r["chapter_id"], ""), "mats": {}})
        s["n"] += 1
        for mid, title in mats:
            s["mats"][mid] = title
    return per, sorted(summary.items(), key=lambda kv: -kv[1]["n"])


@app.route("/sv/bai-lam/<int:aid>", methods=["GET", "POST"], endpoint="s_attempt")
@login_required()
def s_attempt(aid):
    db, c = get_db(), current_course()
    a = my_attempt(aid)
    rows = db.execute("SELECT * FROM attempt_answers WHERE attempt_id = ? ORDER BY position", (aid,)).fetchall()
    if request.method == "POST" and a["submitted_at"] is None and a["student_id"] == current_user()["id"]:
        late = a["deadline_at"] and now() > a["deadline_at"] + GRACE
        score = 0
        for r in rows:
            v = request.form.get(f"q{r['id']}")
            chosen = int(v) if (v or "").isdigit() and int(v) < 4 and not late else None
            ok = 1 if chosen == r["answer"] else 0
            score += ok
            db.execute("UPDATE attempt_answers SET chosen = ?, correct = ? WHERE id = ?", (chosen, ok, r["id"]))
        db.execute("UPDATE attempts SET score = ?, submitted_at = ? WHERE id = ?", (score, now(), aid))
        db.commit()
        if late:
            flash("Bài nộp sau khi hết giờ nên các câu trả lời không được ghi nhận.")
        return redirect(url_for("s_attempt", aid=aid))
    exam = db.execute("SELECT * FROM exams WHERE id = ?", (a["exam_id"],)).fetchone() if a["exam_id"] else None
    show = a["submitted_at"] is not None and (exam is None or exam["show_answers"] or is_teacher())
    answers = [(r, jload(r["options"])) for r in rows]
    expl, per, summary = {}, {}, []
    if a["submitted_at"]:
        for r, _ in answers:
            if r["question_id"]:
                q = db.execute("SELECT explanation FROM questions WHERE id = ?", (r["question_id"],)).fetchone()
                expl[r["id"]] = q["explanation"] if q else ""
        per, summary = relearn_suggestions(c["id"], answers, an.chapter_names(c["id"]))
    remaining = max(0, int(a["deadline_at"] - now())) if a["deadline_at"] and not a["submitted_at"] else None
    return render_template("s_attempt.html", a=a, answers=answers, expl=expl, show=show, per=per, summary=summary, remaining=remaining,
                           errs={r["id"]: jload(r["errors"]) for r, _ in answers})


@app.route("/api/ai/phan-hoi/<int:ans_id>", methods=["POST"], endpoint="api_feedback")
@login_required()
def api_feedback(ans_id):
    db = get_db()
    r = db.execute("SELECT * FROM attempt_answers WHERE id = ?", (ans_id,)).fetchone()
    if not r:
        abort(404)
    a = my_attempt(r["attempt_id"])
    if not a["submitted_at"] or r["correct"]:
        abort(400)
    if r["feedback"]:
        return stream_response(iter([r["feedback"]]))
    if (g_ := ai_guard()):
        return g_
    opts, errs = jload(r["options"]), jload(r["errors"])
    hint = errs[r["chosen"]] if r["chosen"] is not None and r["chosen"] < len(errs) else ""
    chunks = [dict(x) for x in search_chunks(db, a["course_id"], r["stem"] + " " + " ".join(opts), chapter_id=r["chapter_id"], limit=4)]
    prompt = ai.feedback_prompt(r["stem"], opts, r["chosen"], r["answer"], hint, chunks)

    def gen():
        parts = []
        try:
            for t in ai.stream_text(ai.SYSTEM_FEEDBACK, [{"role": "user", "content": prompt}], effort="low", max_tokens=4000, model=ai.STUDENT_MODEL):
                parts.append(t)
                yield t
        except Exception as e:
            yield "[[ERROR]]" + ai.friendly_error(e)
            return
        db_write("UPDATE attempt_answers SET feedback = ? WHERE id = ?", ("".join(parts), ans_id))
    return stream_response(gen())


# ---------------- 4. tiến trình học tập ----------------

def recommendations(course_id, student_id, bd):
    db = get_db()
    recs = []
    for t in [t for t in bd["topics"] if t["total"] >= 2 and t["correct_rate"] < 0.7][:3]:
        hits = search_chunks(db, course_id, t["name"], limit=4)
        mats = list({h["material_id"]: (h["material_id"], h["title"]) for h in hits}.values())[:2]
        recs.append(dict(kind="weak", text=f"Ôn lại chủ đề “{t['name']}”: bạn mới trả lời đúng {round(100 * t['correct_rate'])}% ({t['total'] - t['wrong']}/{t['total']} câu).",
                         mats=mats, practice=True))
    unfinished = [l for l in an.lesson_completion(course_id, student_id) if l["done"] < l["total"]]
    for l in unfinished[:3]:
        recs.append(dict(kind="lesson", text=f"Hoàn thành bài “{l['lesson']}” ({l['chapter']}): đã học {l['done']}/{l['total']} tài liệu.", mats=[], practice=False))
    for e in db.execute("SELECT * FROM exams WHERE course_id = ? AND published = 1", (course_id,)).fetchall():
        st = exam_state(e, student_id)
        if st["status"] == "mở" and not st["used"]:
            recs.append(dict(kind="exam", text=f"Làm đề “{e['title']}”" + (f" trước {fmt_dt(e['closes_at'])}" if e["closes_at"] else "") + ".",
                             mats=[], practice=False, exam_id=e["id"]))
    if not bd["rows"]:
        recs.append(dict(kind="start", text="Bạn chưa làm bài trắc nghiệm nào. Hãy làm một bài luyện tập để biết mình đang ở đâu.", mats=[], practice=True))
    return recs


@app.route("/sv/ket-qua", endpoint="s_results")
@login_required()
def s_results():
    db, c, u = get_db(), current_course(), current_user()
    attempts = db.execute("SELECT * FROM attempts WHERE course_id = ? AND student_id = ? AND submitted_at IS NOT NULL ORDER BY submitted_at DESC",
                          (c["id"], u["id"])).fetchall()
    bd = an.breakdown(c["id"], student_id=u["id"])
    series = an.progress_series(c["id"], u["id"])
    return render_template("s_results.html", attempts=attempts, bd=bd, series=series, trend=an.trend(series),
                           completion=an.completion(c["id"], u["id"]), lessons=an.lesson_completion(c["id"], u["id"]),
                           recs=recommendations(c["id"], u["id"], bd))


@app.route("/api/ai/khuyen-nghi", methods=["POST"], endpoint="api_advice")
@login_required()
def api_advice():
    if (r := ai_guard()):
        return r
    c, u = current_course(), current_user()
    bd = an.breakdown(c["id"], student_id=u["id"])
    done, total = an.completion(c["id"], u["id"])
    data = dict(
        completion=f"{done}/{total} tài liệu",
        scores=", ".join(f"{v:.1f}" for _, v in an.progress_series(c["id"], u["id"])),
        topics="; ".join(f"{t['name']}: {round(100 * t['correct_rate'])}% ({t['total']} câu)" for t in bd["topics"][:12]),
        errors="; ".join(f"{e['error']} ({e['n']} lần)" for e in an.common_errors(bd["rows"], 8)),
        unfinished="; ".join(f"{l['lesson']} ({l['done']}/{l['total']})" for l in an.lesson_completion(c["id"], u["id"]) if l["done"] < l["total"]),
        open_exams="; ".join(r["text"] for r in recommendations(c["id"], u["id"], bd) if r["kind"] == "exam"),
    )
    prompt = ai.advice_prompt(u["full_name"], f"{c['code']} – {c['name']}", data)

    def gen():
        try:
            yield from ai.stream_text(ai.SYSTEM_ADVICE, [{"role": "user", "content": prompt}], effort="low", max_tokens=4000, model=ai.STUDENT_MODEL)
        except Exception as e:
            yield "[[ERROR]]" + ai.friendly_error(e)
    return stream_response(gen())
