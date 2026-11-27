"""Phân hệ Giảng viên."""
import csv
import io
import json
import os
import random
import re
import sqlite3
import uuid
from datetime import date, datetime

from flask import abort, flash, jsonify, redirect, render_template, request, send_file, url_for

import ai
import analytics as an
import docs
from core import (LEVELS, UPLOADS, ai_guard, app, course_structure, current_course, current_user, db_write, login_required,
                  owned, parse_placement, stream_response)
from db import get_db, jdump, jload, kb_text, now, search_chunks, sync_kb

T = "teacher"
MAX_PER_LEVEL = 50   # câu tối đa mỗi mức độ trong một lần tạo bằng AI
BATCH = 10           # số câu mỗi lần gọi AI (đợt nhỏ để không bị ngắt kết nối và dễ thử lại)


# ---------------- course structure: chapters & lessons ----------------

@app.route("/gv/cau-truc", methods=["GET", "POST"], endpoint="t_structure")
@login_required(T)
def t_structure():
    db, c = get_db(), current_course()
    if request.method == "POST":
        f, act = request.form, request.form["action"]
        if act == "add_chapter" and f.get("title", "").strip():
            pos = db.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM chapters WHERE course_id = ?", (c["id"],)).fetchone()[0]
            db.execute("INSERT INTO chapters (course_id, position, title) VALUES (?,?,?)", (c["id"], pos, f["title"].strip()))
        elif act == "add_lesson" and f.get("title", "").strip():
            ch = owned("chapters", int(f["chapter_id"]))
            pos = db.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM lessons WHERE chapter_id = ?", (ch["id"],)).fetchone()[0]
            db.execute("INSERT INTO lessons (course_id, chapter_id, position, title) VALUES (?,?,?,?)", (c["id"], ch["id"], pos, f["title"].strip()))
        elif act in ("rename_chapter", "rename_lesson"):
            table = "chapters" if act == "rename_chapter" else "lessons"
            row = owned(table, int(f["id"]))
            db.execute(f"UPDATE {table} SET title = ?, position = ? WHERE id = ?", (f["title"].strip() or row["title"], int(f.get("position") or row["position"]), row["id"]))
        elif act in ("delete_chapter", "delete_lesson"):
            table = "chapters" if act == "delete_chapter" else "lessons"
            row = owned(table, int(f["id"]))
            db.execute(f"DELETE FROM {table} WHERE id = ?", (row["id"],))
            flash("Đã xoá. Học liệu và câu hỏi thuộc mục này được giữ lại ở trạng thái chưa phân loại.")
        db.commit()
        return redirect(url_for("t_structure"))
    counts = {r["k"]: r["n"] for r in db.execute(
        """SELECT 'c' || chapter_id AS k, COUNT(*) AS n FROM materials WHERE course_id = ? GROUP BY chapter_id
           UNION ALL SELECT 'l' || lesson_id, COUNT(*) FROM materials WHERE course_id = ? AND lesson_id IS NOT NULL GROUP BY lesson_id""",
        (c["id"], c["id"]))}
    qcounts = {r["chapter_id"]: r["n"] for r in db.execute("SELECT chapter_id, COUNT(*) AS n FROM questions WHERE course_id = ? GROUP BY chapter_id", (c["id"],))}
    return render_template("t_structure.html", tree=course_structure(c["id"]), counts=counts, qcounts=qcounts)


# ---------------- 1. materials ----------------

def save_upload(file, subdir=""):
    ext = os.path.splitext(file.filename)[1].lower()
    name = f"{uuid.uuid4().hex}{ext}"
    folder = os.path.join(UPLOADS, subdir)
    os.makedirs(folder, exist_ok=True)
    data = file.read()
    with open(os.path.join(folder, name), "wb") as fh:
        fh.write(data)
    return os.path.join(subdir, name) if subdir else name, data


def material_rows(course_id, chapter=None, lesson=None, q=None):
    sql = """SELECT m.id, m.title, m.kind, m.file_name, m.published, m.in_kb, m.updated_at, m.chapter_id, m.lesson_id, LENGTH(m.content) AS size,
                    c.title AS chapter, l.title AS lesson,
                    (SELECT COUNT(*) FROM chunks k WHERE k.material_id = m.id) AS nchunks,
                    (SELECT COUNT(*) FROM questions q WHERE q.material_id = m.id) AS nq
             FROM materials m LEFT JOIN chapters c ON c.id = m.chapter_id LEFT JOIN lessons l ON l.id = m.lesson_id
             WHERE m.course_id = ?"""
    args = [course_id]
    if chapter == "none":
        sql += " AND m.chapter_id IS NULL"
    elif chapter:
        sql += " AND m.chapter_id = ?"
        args.append(int(chapter))
    if lesson:
        sql += " AND m.lesson_id = ?"
        args.append(int(lesson))
    if q:
        sql += " AND (m.title LIKE ? OR m.content LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    return get_db().execute(sql + " ORDER BY c.position, c.id, l.position, l.id, m.title", args).fetchall()


@app.route("/gv/hoc-lieu", methods=["GET", "POST"], endpoint="t_materials")
@login_required(T)
def t_materials():
    db, c = get_db(), current_course()
    if request.method == "POST":
        f = request.form
        cid, lid = parse_placement(f.get("placement"))
        published, in_kb = 1 if f.get("published") else 0, 1 if f.get("in_kb") else 0
        files = [x for x in request.files.getlist("files") if x and x.filename]
        added, warnings = 0, []
        for file in files:
            ext = os.path.splitext(file.filename)[1].lower()
            if ext not in docs.ALLOWED:
                warnings.append(f"{file.filename}: định dạng không hỗ trợ")
                continue
            path, data = save_upload(file)
            try:
                text = docs.extract_text(file.filename, data)
            except Exception as e:
                warnings.append(f"{file.filename}: không đọc được nội dung ({e})")
                text = ""
            if not text.strip():
                warnings.append(f"{file.filename}: không có chữ để AI đọc (có thể là bản quét ảnh)")
            title = os.path.splitext(file.filename)[0] if len(files) > 1 or not f.get("title", "").strip() else f["title"].strip()
            cur = db.execute("""INSERT INTO materials (course_id, chapter_id, lesson_id, title, kind, content, file_path, file_name, published, in_kb, created_at, updated_at)
                                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                             (c["id"], cid, lid, title, docs.ALLOWED[ext], text, path, file.filename, published, in_kb, now(), now()))
            sync_kb(db, cur.lastrowid)
            added += 1
        if not files and f.get("content", "").strip():
            if not f.get("title", "").strip():
                flash("Cần đặt tên cho học liệu soạn trực tiếp.")
                return redirect(url_for("t_materials"))
            cur = db.execute("""INSERT INTO materials (course_id, chapter_id, lesson_id, title, kind, content, published, in_kb, created_at, updated_at)
                                VALUES (?,?,?,?,?,?,?,?,?,?)""", (c["id"], cid, lid, f["title"].strip(), "text", f["content"], published, in_kb, now(), now()))
            sync_kb(db, cur.lastrowid)
            added += 1
        db.commit()
        flash(f"Đã thêm {added} học liệu." + (" Lưu ý: " + "; ".join(warnings) if warnings else "") if added or warnings else "Chưa chọn tệp hoặc nhập nội dung.")
        return redirect(url_for("t_materials", chuong=request.args.get("chuong")))
    rows = material_rows(c["id"], request.args.get("chuong"), request.args.get("bai"), request.args.get("q"))
    return render_template("t_materials.html", rows=rows, sel_ch=request.args.get("chuong", ""), q=request.args.get("q", ""))


@app.route("/gv/hoc-lieu/<int:mid>", methods=["GET", "POST"], endpoint="t_material_edit")
@login_required(T)
def t_material_edit(mid):
    db = get_db()
    m = owned("materials", mid)
    if request.method == "POST":
        f = request.form
        cid, lid = parse_placement(f.get("placement"))
        content, path, fname, kind = f.get("content", ""), m["file_path"], m["file_name"], m["kind"]
        file = request.files.get("file")
        if file and file.filename:
            ext = os.path.splitext(file.filename)[1].lower()
            if ext not in docs.ALLOWED:
                flash("Định dạng không hỗ trợ.")
                return redirect(url_for("t_material_edit", mid=mid))
            path, data = save_upload(file)
            content = docs.extract_text(file.filename, data)
            fname, kind = file.filename, docs.ALLOWED[ext]
        db.execute("""UPDATE materials SET title=?, chapter_id=?, lesson_id=?, content=?, file_path=?, file_name=?, kind=?, published=?, in_kb=?, updated_at=?
                      WHERE id=?""", (f["title"].strip() or m["title"], cid, lid, content, path, fname, kind,
                                      1 if f.get("published") else 0, 1 if f.get("in_kb") else 0, now(), mid))
        sync_kb(db, mid)
        db.commit()
        flash("Đã lưu học liệu và cập nhật kho tri thức.")
        return redirect(url_for("t_materials"))
    n = db.execute("SELECT COUNT(*) FROM chunks WHERE material_id = ?", (mid,)).fetchone()[0]
    return render_template("t_material_edit.html", m=m, nchunks=n)


@app.route("/gv/hoc-lieu/<int:mid>/kho", methods=["POST"], endpoint="t_material_kb")
@login_required(T)
def t_material_kb(mid):
    db = get_db()
    m = owned("materials", mid)
    db.execute("UPDATE materials SET in_kb = ? WHERE id = ?", (0 if m["in_kb"] else 1, mid))
    sync_kb(db, mid)
    db.commit()
    flash(f"Đã {'gỡ' if m['in_kb'] else 'đưa'} “{m['title']}” {'khỏi' if m['in_kb'] else 'vào'} kho tri thức AI.")
    return redirect(request.referrer or url_for("t_materials"))


@app.route("/gv/hoc-lieu/hang-loat", methods=["POST"], endpoint="t_materials_bulk")
@login_required(T)
def t_materials_bulk():
    db = get_db()
    ids = [int(x) for x in request.form.getlist("ids")]
    act = request.form.get("action")
    for mid in ids:
        m = owned("materials", mid)
        if act == "kb_on":
            db.execute("UPDATE materials SET in_kb = 1 WHERE id = ?", (mid,))
        elif act == "kb_off":
            db.execute("UPDATE materials SET in_kb = 0 WHERE id = ?", (mid,))
        elif act == "publish":
            db.execute("UPDATE materials SET published = 1 WHERE id = ?", (mid,))
        elif act == "hide":
            db.execute("UPDATE materials SET published = 0 WHERE id = ?", (mid,))
        elif act == "move":
            cid, lid = parse_placement(request.form.get("placement"))
            db.execute("UPDATE materials SET chapter_id = ?, lesson_id = ? WHERE id = ?", (cid, lid, mid))
        elif act == "delete":
            db.execute("DELETE FROM materials WHERE id = ?", (mid,))
            if m["file_path"]:
                try:
                    os.remove(os.path.join(UPLOADS, m["file_path"]))
                except OSError:
                    pass
            continue
        sync_kb(db, mid)
    db.commit()
    flash(f"Đã cập nhật {len(ids)} học liệu." if ids else "Chưa chọn học liệu nào.")
    return redirect(url_for("t_materials") if act == "delete" else (request.referrer or url_for("t_materials")))


# ---------------- 2. lectures ----------------

def lecture_md(l):
    parts = [("Mục tiêu bài học", l["objectives"]), ("Tóm tắt nội dung", l["summary"]), ("Nội dung bài giảng", l["content"]),
             ("Ví dụ minh hoạ", l["examples"]), ("Câu hỏi ôn tập", l["review"])]
    return f"# {l['title']}\n\n" + "\n\n".join(f"## {h}\n\n{t}" for h, t in parts if (t or "").strip())


@app.route("/gv/bai-giang", endpoint="t_lectures")
@login_required(T)
def t_lectures():
    rows = get_db().execute("""SELECT l.*, c.title AS chapter, s.title AS lesson FROM lectures l LEFT JOIN chapters c ON c.id = l.chapter_id
                               LEFT JOIN lessons s ON s.id = l.lesson_id WHERE l.course_id = ? ORDER BY c.position, l.updated_at DESC""",
                            (current_course()["id"],)).fetchall()
    return render_template("t_lectures.html", rows=rows, samples=default_samples(current_user()["id"]))


@app.route("/gv/bai-giang/soan", methods=["GET", "POST"], endpoint="t_lecture_edit")
@login_required(T)
def t_lecture_edit():
    db, c = get_db(), current_course()
    lec = owned("lectures", int(request.values["id"])) if request.values.get("id") else None
    if request.method == "POST":
        f = request.form
        if not f["title"].strip():
            flash("Cần đặt tên bài giảng.")
            return redirect(url_for("t_lecture_edit", id=lec["id"] if lec else None))
        cid, lid = parse_placement(f.get("placement"))
        src = [int(x) for x in f.getlist("sources") if x.isdigit()]
        vals = (f["title"].strip(), cid, lid, int(f.get("minutes") or 90), f.get("audience", ""), jdump(src), f.get("objectives", ""), f.get("summary", ""),
                f.get("content", ""), f.get("examples", ""), f.get("review", ""), 1 if f.get("reviewed") else 0, 1 if f.get("published") else 0, now())
        if lec:
            db.execute("""UPDATE lectures SET title=?, chapter_id=?, lesson_id=?, minutes=?, audience=?, source_ids=?, objectives=?, summary=?, content=?,
                          examples=?, review=?, reviewed=?, published=?, updated_at=? WHERE id=?""", (*vals, lec["id"]))
            lid_ = lec["id"]
        else:
            lid_ = db.execute("""INSERT INTO lectures (title, chapter_id, lesson_id, minutes, audience, source_ids, objectives, summary, content, examples,
                                 review, reviewed, published, updated_at, course_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                              (*vals, c["id"], now())).lastrowid
        db.commit()
        flash("Đã lưu bài giảng." + ("" if f.get("reviewed") else " Nhớ rà soát nội dung AI tạo trước khi công bố cho sinh viên."))
        return redirect(url_for("t_lecture_edit", id=lid_))
    kb = db.execute("""SELECT m.id, m.title, m.chapter_id, m.lesson_id, c.title AS chapter, l.title AS lesson FROM materials m
                       LEFT JOIN chapters c ON c.id = m.chapter_id LEFT JOIN lessons l ON l.id = m.lesson_id
                       WHERE m.course_id = ? AND m.in_kb = 1 ORDER BY c.position, c.id, l.position, l.id, m.title""", (c["id"],)).fetchall()
    return render_template("t_lecture_edit.html", lec=lec, kb=kb, selected=set(jload(lec["source_ids"])) if lec else set(), sections=ai.SECTIONS,
                           samples=default_samples(current_user()["id"]))


@app.route("/gv/bai-giang/<int:lid>/xoa", methods=["POST"], endpoint="t_lecture_delete")
@login_required(T)
def t_lecture_delete(lid):
    owned("lectures", lid)
    get_db().execute("DELETE FROM lectures WHERE id = ?", (lid,))
    get_db().commit()
    flash("Đã xoá bài giảng.")
    return redirect(url_for("t_lectures"))


MAX_SOURCE_CHARS = 600_000


@app.route("/api/ai/bai-giang-phan", methods=["POST"], endpoint="api_lecture_section")
@login_required(T)
def api_lecture_section():
    if (r := ai_guard()):
        return r
    f, c = request.form, current_course()
    key = f.get("section")
    if key not in ai.SECTIONS:
        abort(400)
    ids = [int(x) for x in f.get("sources", "").split(",") if x.isdigit()]
    ids = [i for i in ids if get_db().execute("SELECT 1 FROM materials WHERE id = ? AND course_id = ?", (i, c["id"])).fetchone()]
    mats = kb_text(get_db(), ids)
    if not mats:
        return stream_response(iter(["[[ERROR]]Hãy chọn ít nhất một tài liệu trong kho tri thức (hoặc chọn cả chương)."]))
    size = sum(len(m["content"]) for m in mats)
    if size > MAX_SOURCE_CHARS:
        return stream_response(iter([f"[[ERROR]]Các tài liệu đã chọn quá dài ({size:,} ký tự). Hãy chọn ít tài liệu hơn (tối đa khoảng {MAX_SOURCE_CHARS:,} ký tự)."]))
    messages = ai.user_with_sources(ai.sources_block(mats), ai.section_instruction(
        key, f.get("title") or "Bài giảng", f.get("minutes") or 90, f.get("audience", ""), f.get("goals", ""), f.get("objectives", "")))

    def gen():
        try:
            yield from ai.stream_text(ai.SYSTEM_LECTURE, messages, effort="medium")
        except Exception as e:
            yield "[[ERROR]]" + ai.friendly_error(e)
    return stream_response(gen())


# ---------------- 2b. drafting into the teacher's own sample lesson plan / slide deck ----------------

EXPORTS = os.path.join(os.path.dirname(UPLOADS), "exports")


def default_samples(uid):
    rows = get_db().execute("SELECT * FROM templates WHERE teacher_id = ? AND is_default = 1 ORDER BY created_at DESC", (uid,)).fetchall()
    out = {}
    for r in rows:
        out.setdefault(r["kind"], r)
    return out


@app.route("/gv/bai-giang/mau", methods=["POST"], endpoint="t_lecture_samples")
@login_required(T)
def t_lecture_samples():
    db, u = get_db(), current_user()
    kind = request.form.get("kind")
    if kind not in ("docx", "pptx"):
        abort(400)
    label = "Giáo án mẫu" if kind == "docx" else "Trình chiếu mẫu"
    if request.form.get("action") == "clear":
        db.execute("UPDATE templates SET is_default = 0 WHERE teacher_id = ? AND kind = ?", (u["id"], kind))
        db.commit()
        flash(f"Đã bỏ {label.lower()}. Tệp vẫn còn trong mục Xuất theo mẫu.")
        return redirect(url_for("t_lectures"))
    file = request.files.get("file")
    ext = os.path.splitext(file.filename if file else "")[1].lower()
    if ext != "." + kind:
        flash(f"{label} phải là tệp .{kind}. Tệp .doc/.ppt cũ hãy mở bằng Office rồi lưu lại dạng .{kind}.")
        return redirect(url_for("t_lectures"))
    path, data = save_upload(file, "templates")
    try:
        if kind == "docx":
            outline = docs.sample_outline_docx(data)
            n, what = len(outline), "mục"
            names = [s["heading"] for s in outline if s["heading"]][:6]
        else:
            outline = docs.sample_outline_pptx(data)
            n, what = len(outline), "slide"
            names = []
        keys = docs.find_placeholders(kind, data)
    except Exception as e:
        try:
            os.remove(tpl_path(path))
        except OSError:
            pass
        flash(f"Không đọc được tệp mẫu: {e}")
        return redirect(url_for("t_lectures"))
    if not n:
        flash("Tệp mẫu trống, hãy chọn tệp khác.")
        return redirect(url_for("t_lectures"))
    db.execute("UPDATE templates SET is_default = 0 WHERE teacher_id = ? AND kind = ?", (u["id"], kind))
    db.execute("INSERT INTO templates (teacher_id, name, kind, file_path, placeholders, instructions, created_at, is_default) VALUES (?,?,?,?,?,?,?,1)",
               (u["id"], os.path.splitext(file.filename)[0], kind, path, jdump(keys), request.form.get("instructions", "").strip(), now()))
    db.commit()
    flash(f"Đã nhận {label.lower()} ({n} {what}" + (f": {', '.join(names)}…" if names else "") + "). Từ giờ AI sẽ soạn theo mẫu này.")
    return redirect(url_for("t_lectures"))


def _form_draft_md(f):
    parts = [("Mục tiêu bài học", f.get("objectives")), ("Tóm tắt nội dung", f.get("summary")), ("Nội dung bài giảng", f.get("content")),
             ("Ví dụ minh hoạ", f.get("examples")), ("Câu hỏi ôn tập", f.get("review"))]
    return "\n\n".join(f"## {h}\n\n{t.strip()}" for h, t in parts if (t or "").strip())


@app.route("/api/ai/soan-theo-mau", methods=["POST"], endpoint="api_lecture_by_sample")
@login_required(T)
def api_lecture_by_sample():
    if (r := ai_guard()):
        return r
    f, c, u = request.form, current_course(), current_user()
    kind = f.get("kind")
    sample = default_samples(u["id"]).get(kind)
    if not sample:
        return stream_response(iter(["[[ERROR]]Bạn chưa tải " + ("giáo án mẫu" if kind == "docx" else "trình chiếu mẫu") + " lên (trang Bài giảng)."]))
    db = get_db()
    ids = [int(x) for x in f.get("sources", "").split(",") if x.isdigit()]
    ids = [i for i in ids if db.execute("SELECT 1 FROM materials WHERE id = ? AND course_id = ?", (i, c["id"])).fetchone()]
    mats = kb_text(db, ids)
    draft = _form_draft_md(f)
    if not mats:
        return stream_response(iter(["[[ERROR]]Hãy chọn ít nhất một tài liệu nguồn (mục 2)."]))
    size = sum(len(m["content"]) for m in mats)
    if size > MAX_SOURCE_CHARS:
        return stream_response(iter([f"[[ERROR]]Các tài liệu đã chọn quá dài ({size:,} ký tự). Hãy chọn ít tài liệu hơn."]))
    try:
        tbytes = open(tpl_path(sample["file_path"]), "rb").read()
    except OSError:
        return stream_response(iter(["[[ERROR]]Không tìm thấy tệp mẫu trên máy chủ, hãy tải lại mẫu."]))
    cid, lid = parse_placement(f.get("placement"))
    ch = db.execute("SELECT title FROM chapters WHERE id = ? AND course_id = ?", (cid, c["id"])).fetchone() if cid else None
    ls = db.execute("SELECT title FROM lessons WHERE id = ?", (lid,)).fetchone() if lid else None
    title = (f.get("title") or "").strip() or "Bài giảng"
    info = {"Tên bài": title, "Học phần": f"{c['name']} ({c['code']})", "Chương": ch["title"] if ch else "", "Bài học": ls["title"] if ls else "",
            "Thời lượng": f"{f.get('minutes') or 90} phút", "Đối tượng": f.get("audience", ""), "Giảng viên": u["full_name"],
            "Ngày soạn": date.today().strftime("%d/%m/%Y")}
    extra = " ".join(x for x in ((sample["instructions"] or "").strip(), (f.get("goals") or "").strip()) if x)
    src = ai.sources_block(mats)
    if kind == "docx":
        outline = docs.outline_text(docs.sample_outline_docx(tbytes))
        messages = ai.user_with_sources(src, ai.plan_by_sample_prompt(outline, info, draft, extra))
        schema = ai.PLAN_SCHEMA
    else:
        n = max(3, min(40, int(f.get("n_slides") or 12)))
        texts = "\n".join(f"Slide {s['i'] + 1}: " + " / ".join(s["texts"]) for s in docs.sample_outline_pptx(tbytes)[:12])
        messages = ai.user_with_sources(src, ai.deck_by_sample_prompt(texts, n, info, draft, extra))
        schema = ai.DECK_SCHEMA
    uid = u["id"]

    def gen():
        try:
            result = None
            for x in ai.json_with_heartbeat(ai.SYSTEM_LECTURE, messages, schema, effort="medium", max_tokens=48000):
                if x is None:
                    yield "."
                else:
                    result = x
            yield "\nP:build\n"
            if kind == "docx":
                data = docs.fill_docx_sample(tbytes, result["sections"])
            else:
                data = docs.fill_pptx_sample(tbytes, result["cover"], result["slides"])
            os.makedirs(EXPORTS, exist_ok=True)
            name = f"{uid}-{uuid.uuid4().hex}.{kind}"
            with open(os.path.join(EXPORTS, name), "wb") as fh:
                fh.write(data)
            yield f"\nF:{name}\n"
        except Exception as e:
            yield "[[ERROR]]" + ai.friendly_error(e)
    return stream_response(gen())


@app.route("/gv/tai-ve/<name>", endpoint="t_download")
@login_required(T, course=False)
def t_download(name):
    if not re.fullmatch(r"\d+-[0-9a-f]{32}\.(docx|pptx)", name) or not name.startswith(f"{current_user()['id']}-"):
        abort(404)
    path = os.path.join(EXPORTS, name)
    if not os.path.exists(path):
        abort(404)
    base = re.sub(r'[\\/:*?"<>|]', "", request.args.get("ten", "") or "bai-giang")[:100] or "bai-giang"
    return send_file(path, as_attachment=True, download_name=f"{base}.{name.rsplit('.', 1)[1]}")

# ---------------- 3. templates & export ----------------

def tpl_path(rel):
    return os.path.join(UPLOADS, rel)


@app.route("/gv/mau", methods=["GET", "POST"], endpoint="t_templates")
@login_required(T)
def t_templates():
    db, u = get_db(), current_user()
    if request.method == "POST":
        if request.form.get("action") == "delete":
            row = db.execute("SELECT * FROM templates WHERE id = ? AND teacher_id = ?", (request.form["id"], u["id"])).fetchone()
            if row:
                db.execute("DELETE FROM templates WHERE id = ?", (row["id"],))
                try:
                    os.remove(tpl_path(row["file_path"]))
                except OSError:
                    pass
                db.commit()
                flash("Đã xoá mẫu.")
            return redirect(url_for("t_templates"))
        file = request.files.get("file")
        ext = os.path.splitext(file.filename if file else "")[1].lower()
        if ext not in (".docx", ".pptx"):
            flash("Mẫu phải là tệp Word (.docx) hoặc PowerPoint (.pptx). Tệp .doc/.ppt cũ hãy mở bằng Office và lưu lại dạng mới.")
            return redirect(url_for("t_templates"))
        path, data = save_upload(file, "templates")
        try:
            keys = docs.find_placeholders(ext[1:], data)
        except Exception as e:
            flash(f"Không đọc được mẫu: {e}")
            return redirect(url_for("t_templates"))
        db.execute("INSERT INTO templates (teacher_id, name, kind, file_path, placeholders, instructions, created_at) VALUES (?,?,?,?,?,?,?)",
                   (u["id"], request.form.get("name", "").strip() or os.path.splitext(file.filename)[0], ext[1:], path, jdump(keys),
                    request.form.get("instructions", ""), now()))
        db.commit()
        custom = [k for k in keys if k not in docs.STANDARD_FIELDS and k not in docs.SLIDE_FIELDS]
        flash(f"Đã tải mẫu, tìm thấy {len(keys)} vị trí cần điền" + (f", trong đó AI sẽ tự viết: {', '.join(custom)}." if custom else ".")
              + ("" if keys else " Mẫu chưa có ô {{...}} nào nên nội dung sẽ được thêm vào cuối tệp."))
        return redirect(url_for("t_templates"))
    rows = db.execute("SELECT * FROM templates WHERE teacher_id = ? ORDER BY created_at DESC", (u["id"],)).fetchall()
    return render_template("t_templates.html", rows=rows, fields=docs.STANDARD_FIELDS, jload=jload)


@app.route("/gv/mau/mau-goc.<kind>", endpoint="t_template_sample")
@login_required(T, course=False)
def t_template_sample(kind):
    if kind == "docx":
        return send_file(io.BytesIO(docs.sample_docx()), as_attachment=True, download_name="mau-giao-an.docx")
    if kind == "pptx":
        return send_file(io.BytesIO(docs.sample_pptx()), as_attachment=True, download_name="mau-trinh-chieu.pptx")
    abort(404)


@app.route("/gv/xuat", methods=["GET", "POST"], endpoint="t_export")
@login_required(T)
def t_export():
    db, c, u = get_db(), current_course(), current_user()
    templates = db.execute("SELECT * FROM templates WHERE teacher_id = ? ORDER BY created_at DESC", (u["id"],)).fetchall()
    lectures = db.execute("SELECT id, title, reviewed FROM lectures WHERE course_id = ? ORDER BY updated_at DESC", (c["id"],)).fetchall()
    if request.method == "GET":
        return render_template("t_export.html", lectures=lectures, templates=templates, sel=request.args.get("id", type=int))
    f = request.form
    lec = owned("lectures", int(f["lecture_id"]))
    tsel = f.get("template", "builtin-docx")
    if tsel == "builtin-docx":
        kind, tbytes, tname, instr = "docx", docs.sample_docx(), "Giáo án", ""
    elif tsel == "builtin-pptx":
        kind, tbytes, tname, instr = "pptx", docs.sample_pptx(), "Trình chiếu", ""
    else:
        t = db.execute("SELECT * FROM templates WHERE id = ? AND teacher_id = ?", (int(tsel), u["id"])).fetchone()
        if not t:
            abort(404)
        kind, tname, instr = t["kind"], t["name"], t["instructions"] or ""
        tbytes = open(tpl_path(t["file_path"]), "rb").read()
    instr = (instr + " " + f.get("extra", "")).strip()
    ch = db.execute("SELECT title FROM chapters WHERE id = ?", (lec["chapter_id"],)).fetchone() if lec["chapter_id"] else None
    ls = db.execute("SELECT title FROM lessons WHERE id = ?", (lec["lesson_id"],)).fetchone() if lec["lesson_id"] else None
    values = dict(ten_bai=lec["title"], hoc_phan=c["name"], ma_hoc_phan=c["code"], chuong=ch["title"] if ch else "", bai_hoc=ls["title"] if ls else "",
                  giang_vien=f.get("teacher") or u["full_name"], truong=f.get("school", ""), ngay=date.today().strftime("%d/%m/%Y"),
                  thoi_luong=str(lec["minutes"]), doi_tuong=lec["audience"] or "Sinh viên",
                  muc_tieu=lec["objectives"], tom_tat=lec["summary"], noi_dung=lec["content"], vi_du=lec["examples"], cau_hoi_on_tap=lec["review"])
    keys = docs.find_placeholders(kind, tbytes)
    custom = [k for k in keys if k not in values and k not in docs.SLIDE_FIELDS]
    md = lecture_md(lec)
    try:
        if custom:
            if ai.available():
                values.update(ai.complete_json(ai.SYSTEM_LECTURE, ai.custom_fields_prompt(custom, md, instr), ai.custom_fields_schema(custom)))
            else:
                values.update({k: "" for k in custom})
        if kind == "pptx":
            n = max(3, min(40, int(f.get("n_slides") or 10)))
            if ai.available():
                slides = ai.complete_json(ai.SYSTEM_LECTURE, ai.slides_prompt(md, n, instr), ai.SLIDES_SCHEMA)["slides"]
            else:
                slides = heuristic_slides(lec["content"])
            data = docs.fill_pptx(tbytes, values, slides)
        else:
            if not keys:  # template without placeholders: append everything at the end
                tbytes = append_marker(tbytes)
                values["noi_dung_day_du"] = md
            data = docs.fill_docx(tbytes, values)
    except Exception as e:
        return jsonify(error=ai.friendly_error(e)), 502
    safe = re.sub(r'[\\/:*?"<>|]', "", f"{lec['title']} - {tname}")[:100]
    mime = ("application/vnd.openxmlformats-officedocument.presentationml.presentation" if kind == "pptx"
            else "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    return send_file(io.BytesIO(data), as_attachment=True, download_name=f"{safe}.{kind}", mimetype=mime)


def append_marker(tbytes):
    import docx
    d = docx.Document(io.BytesIO(tbytes))
    d.add_paragraph("{{noi_dung_day_du}}")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def heuristic_slides(content):
    slides, cur = [], None
    for kind, level, text in docs.md_lines(content):
        if kind == "heading" and level <= 3:
            cur = {"title": text[:80], "bullets": [], "notes": ""}
            slides.append(cur)
        elif cur is not None and kind in ("bullet", "number", "para") and len(cur["bullets"]) < 6:
            cur["bullets"].append(docs.plain(text)[:140])
    return [s for s in slides if s["bullets"]] or [{"title": "Nội dung", "bullets": ["(Chưa có nội dung)"], "notes": ""}]


@app.route("/gv/bai-giang/<int:lid>.md", endpoint="t_lecture_md")
@login_required(T)
def t_lecture_md(lid):
    lec = owned("lectures", lid)
    return send_file(io.BytesIO(lecture_md(lec).encode("utf-8")), as_attachment=True, download_name=f"bai-giang-{lid}.md", mimetype="text/markdown")


# ---------------- 4. question bank ----------------

def q_dict(q):
    return dict(id=q["id"], stem=q["stem"], options=jload(q["options"]), answer=q["answer"], explanation=q["explanation"], topic=q["topic"],
                component=q["component"], skill_type=q["skill_type"], level=q["level"], errors=jload(q["option_errors"], ["", "", "", ""]),
                chapter_id=q["chapter_id"], lesson_id=q["lesson_id"], status=q["status"], source=q["source"])


@app.route("/gv/cau-hoi", endpoint="t_questions")
@login_required(T)
def t_questions():
    db, c = get_db(), current_course()
    a = request.args
    sql = """SELECT q.*, ch.title AS chapter,
             (SELECT COUNT(*) FROM attempt_answers x WHERE x.question_id = q.id) AS used,
             (SELECT COUNT(*) FROM attempt_answers x WHERE x.question_id = q.id AND x.correct = 0) AS wrong
             FROM questions q LEFT JOIN chapters ch ON ch.id = q.chapter_id WHERE q.course_id = ?"""
    args = [c["id"]]
    if a.get("chuong") == "none":
        sql += " AND q.chapter_id IS NULL"
    elif a.get("chuong"):
        sql += " AND q.chapter_id = ?"
        args.append(int(a["chuong"]))
    for col, key in (("q.level", "muc"), ("q.status", "tt"), ("q.skill_type", "loai")):
        if a.get(key):
            sql += f" AND {col} = ?"
            args.append(a[key])
    if a.get("q"):
        sql += " AND (q.stem LIKE ? OR q.topic LIKE ? OR q.component LIKE ?)"
        args += [f"%{a['q']}%"] * 3
    rows = db.execute(sql + " ORDER BY q.status DESC, ch.position, q.topic, q.id DESC", args).fetchall()
    matrix = {}
    for r in db.execute("SELECT chapter_id, level, COUNT(*) AS n FROM questions WHERE course_id = ? AND status = 'approved' GROUP BY 1, 2", (c["id"],)):
        matrix[(r["chapter_id"], r["level"])] = r["n"]
    pending = db.execute("SELECT COUNT(*) FROM questions WHERE course_id = ? AND status = 'pending'", (c["id"],)).fetchone()[0]
    return render_template("t_questions.html", rows=[(r, q_dict(r)) for r in rows], matrix=matrix, pending=pending, f=a)


@app.route("/gv/cau-hoi/sua", methods=["GET", "POST"], endpoint="t_question_edit")
@login_required(T)
def t_question_edit():
    db, c = get_db(), current_course()
    q = owned("questions", int(request.values["id"])) if request.values.get("id") else None
    if request.method == "POST":
        f = request.form
        opts = [f.get(f"opt{i}", "").strip() for i in range(4)]
        errs = [f.get(f"err{i}", "").strip() for i in range(4)]
        ans = int(f.get("answer", 0))
        errs[ans] = ""
        if not f.get("stem", "").strip() or not all(opts):
            flash("Cần nhập câu hỏi và đủ 4 phương án.")
            return render_template("t_question_edit.html", q=None, d=dict(f, options=opts, errors=errs, answer=ans, stem=f.get("stem", "")))
        cid, lid = parse_placement(f.get("placement"))
        status = "approved" if f.get("approve") else "pending"
        vals = (cid, lid, f.get("topic", "").strip(), f.get("component", "").strip(), f.get("skill_type", "Kiến thức"), f.get("level", "Thông hiểu"),
                f["stem"].strip(), jdump(opts), ans, f.get("explanation", "").strip(), jdump(errs), status, now())
        if q:
            db.execute("""UPDATE questions SET chapter_id=?, lesson_id=?, topic=?, component=?, skill_type=?, level=?, stem=?, options=?, answer=?,
                          explanation=?, option_errors=?, status=?, updated_at=? WHERE id=?""", (*vals, q["id"]))
        else:
            db.execute("""INSERT INTO questions (chapter_id, lesson_id, topic, component, skill_type, level, stem, options, answer, explanation, option_errors,
                          status, updated_at, course_id, source, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (*vals, c["id"], "manual", now()))
        db.commit()
        flash("Đã lưu và duyệt câu hỏi." if status == "approved" else "Đã lưu câu hỏi (chờ duyệt).")
        nxt = db.execute("SELECT id FROM questions WHERE course_id = ? AND status = 'pending' AND id != ? ORDER BY id LIMIT 1",
                         (c["id"], q["id"] if q else 0)).fetchone() if f.get("next") else None
        return redirect(url_for("t_question_edit", id=nxt["id"]) if nxt else url_for("t_questions", tt=request.args.get("tt")))
    d = q_dict(q) if q else dict(stem="", options=["", "", "", ""], errors=["", "", "", ""], answer=0, explanation="", topic="", component="",
                                 skill_type="Kiến thức", level="Thông hiểu", chapter_id=None, lesson_id=None, status="approved", source="manual")
    return render_template("t_question_edit.html", q=q, d=d)


@app.route("/gv/cau-hoi/hang-loat", methods=["POST"], endpoint="t_questions_bulk")
@login_required(T)
def t_questions_bulk():
    db = get_db()
    ids = [int(x) for x in request.form.getlist("ids")]
    act = request.form.get("action")
    for qid in ids:
        owned("questions", qid)
        if act == "approve":
            db.execute("UPDATE questions SET status = 'approved', updated_at = ? WHERE id = ?", (now(), qid))
        elif act == "unapprove":
            db.execute("UPDATE questions SET status = 'pending', updated_at = ? WHERE id = ?", (now(), qid))
        elif act == "delete":
            db.execute("DELETE FROM questions WHERE id = ?", (qid,))
        elif act == "move":
            cid, lid = parse_placement(request.form.get("placement"))
            db.execute("UPDATE questions SET chapter_id = ?, lesson_id = ? WHERE id = ?", (cid, lid, qid))
        elif act == "level" and request.form.get("level") in LEVELS:
            db.execute("UPDATE questions SET level = ? WHERE id = ?", (request.form["level"], qid))
    db.commit()
    flash(f"Đã cập nhật {len(ids)} câu hỏi." if ids else "Chưa chọn câu hỏi nào.")
    return redirect(request.referrer or url_for("t_questions"))


@app.route("/api/ai/cau-hoi", methods=["POST"], endpoint="api_questions")
@login_required(T)
def api_questions():
    if not ai.available():
        return jsonify(error="Chưa cấu hình khoá API Claude trên máy chủ."), 400
    db, c = get_db(), current_course()
    f = request.form
    cid, lid = parse_placement(f.get("placement"))
    if not cid:
        return jsonify(error="Hãy chọn chương (hoặc bài học) để AI lấy tài liệu."), 400
    sql = "SELECT id, title, content FROM materials WHERE course_id = ? AND in_kb = 1 AND chapter_id = ?" + (" AND lesson_id = ?" if lid else "")
    mats = db.execute(sql, (c["id"], cid, lid) if lid else (c["id"], cid)).fetchall()
    if not mats:
        return jsonify(error="Chương/bài này chưa có tài liệu nào trong kho tri thức."), 400
    if sum(len(m["content"]) for m in mats) > MAX_SOURCE_CHARS:
        return jsonify(error="Tài liệu của chương quá dài; hãy chọn từng bài học."), 400
    plan = {lv: max(0, min(MAX_PER_LEVEL, int(f.get(f"n_{i}") or 0))) for i, lv in enumerate(LEVELS)}
    total = sum(plan.values())
    if not total:
        return jsonify(error="Hãy nhập số câu cho ít nhất một mức độ."), 400
    # split the request into batches of BATCH questions; each batch is one AI call reusing the cached source text
    queue = [lv for lv in LEVELS for _ in range(plan[lv])]
    batches = [queue[i:i + BATCH] for i in range(0, len(queue), BATCH)]
    seen = [r["stem"] for r in db.execute("SELECT stem FROM questions WHERE course_id = ? AND chapter_id = ?", (c["id"], cid))]
    sources = ai.sources_block(mats)
    cid_course, mat_id, topics = c["id"], (mats[0]["id"] if len(mats) == 1 else None), f.get("topics", "")

    def gen():
        made = 0
        for k, batch in enumerate(batches, 1):
            want = {lv: batch.count(lv) for lv in LEVELS}
            yield f"P:{made}/{total}:{k}/{len(batches)}\n"
            try:
                out = None
                for item in ai.json_with_heartbeat(ai.SYSTEM_QUESTIONS, ai.user_with_sources(sources, ai.question_instruction(want, topics, seen[-120:])),
                                                   ai.QUESTION_SCHEMA, effort="medium"):
                    if item is None:
                        yield ".\n"
                    else:
                        out = item
            except Exception as e:
                yield f"[[ERROR]]Đợt {k}/{len(batches)} lỗi: {ai.friendly_error(e)} Đã lưu {made} câu từ các đợt trước vào danh sách chờ duyệt."
                return
            rows = []
            for q in (out or {}).get("questions", []):
                opts = [str(o) for o in q.get("options", [])]
                ans = int(q.get("answer", -1)) if str(q.get("answer", "")).lstrip("-").isdigit() else -1
                if len(opts) != 4 or not 0 <= ans <= 3 or not q.get("stem"):
                    continue
                errs = ([str(x) for x in (q.get("option_errors") or [])] + [""] * 4)[:4]
                errs[ans] = ""
                rows.append((cid_course, cid, lid, mat_id, str(q.get("topic", ""))[:100], str(q.get("component", ""))[:150],
                             q.get("skill_type") if q.get("skill_type") in ("Kiến thức", "Kỹ năng") else "Kiến thức",
                             q.get("level") if q.get("level") in LEVELS else "Thông hiểu", q["stem"], jdump(opts), ans,
                             str(q.get("explanation", "")), jdump(errs), "pending", "ai", now(), now()))
                seen.append(q["stem"])
            con = sqlite3.connect(app.config["DATABASE"])
            con.executemany("""INSERT INTO questions (course_id, chapter_id, lesson_id, material_id, topic, component, skill_type, level, stem, options, answer,
                               explanation, option_errors, status, source, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
            con.commit()
            con.close()
            made += len(rows)
        yield f"P:{made}/{total}:{len(batches)}/{len(batches)}\nR:{made}\n"
    return stream_response(gen())


# ---------------- 4b. exams ----------------

def pick_questions(course_id, chapter_ids, topic_filter, matrix):
    db = get_db()
    chosen, short = [], []
    for lv in LEVELS:
        need = matrix.get(lv, 0)
        if not need:
            continue
        sql = "SELECT id FROM questions WHERE course_id = ? AND status = 'approved' AND level = ?"
        args = [course_id, lv]
        if chapter_ids:
            sql += f" AND chapter_id IN ({','.join('?' * len(chapter_ids))})"
            args += chapter_ids
        if topic_filter:
            sql += " AND (topic LIKE ? OR component LIKE ?)"
            args += [f"%{topic_filter}%"] * 2
        pool = [r["id"] for r in db.execute(sql, args)]
        random.shuffle(pool)
        if len(pool) < need:
            short.append(f"{lv}: cần {need}, chỉ có {len(pool)} câu đã duyệt")
        chosen += pool[:need]
    return chosen, short


def parse_dt(s):
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M").timestamp() if s else None
    except ValueError:
        return None


@app.route("/gv/de-kiem-tra", endpoint="t_exams")
@login_required(T)
def t_exams():
    return render_template("t_exams.html", rows=an.exam_summary(current_course()["id"]))


@app.route("/gv/de-kiem-tra/tao", methods=["GET", "POST"], endpoint="t_exam_new")
@login_required(T)
def t_exam_new():
    db, c = get_db(), current_course()
    avail = {}
    for r in db.execute("SELECT chapter_id, level, COUNT(*) AS n FROM questions WHERE course_id = ? AND status = 'approved' GROUP BY 1, 2", (c["id"],)):
        avail[(r["chapter_id"], r["level"])] = r["n"]
    if request.method == "POST":
        f = request.form
        chapter_ids = [int(x) for x in f.getlist("chapters") if x.isdigit()]
        matrix = {lv: max(0, int(f.get(f"n_{i}") or 0)) for i, lv in enumerate(LEVELS)}
        ids, short = pick_questions(c["id"], chapter_ids, f.get("topic", "").strip(), matrix)
        if short or not ids:
            flash("Ngân hàng chưa đủ câu hỏi: " + "; ".join(short or ["chưa chọn số câu"]) + ". Hãy giảm số câu hoặc duyệt thêm câu hỏi.")
            return render_template("t_exam_new.html", avail=avail, f=f, avail_js={f"{k[0] or ''}|{k[1]}": v for k, v in avail.items()})
        spec = dict(chapters=chapter_ids, matrix=matrix, topic=f.get("topic", ""))
        randomize = 0 if f.get("mode") == "fixed" else 1
        eid = db.execute("""INSERT INTO exams (course_id, title, description, spec, question_ids, time_limit, max_attempts, opens_at, closes_at, show_answers,
                            published, created_at, randomize) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (c["id"], f["title"].strip() or "Đề kiểm tra", f.get("description", ""), jdump(spec), jdump(ids), int(f.get("time_limit") or 0),
                          int(f.get("max_attempts") or 0), parse_dt(f.get("opens_at")), parse_dt(f.get("closes_at")), 1 if f.get("show_answers") else 0,
                          1 if f.get("published") else 0, now(), randomize)).lastrowid
        db.commit()
        flash(f"Đã tạo đề {len(ids)} câu. " + ("Mỗi sinh viên sẽ rút một bộ câu ngẫu nhiên khác nhau từ ngân hàng; bên dưới là một bộ mẫu."
                                                if randomize else "Cả lớp làm cùng bộ câu này (thứ tự câu và đáp án vẫn được tráo)."))
        return redirect(url_for("t_exam", eid=eid))
    return render_template("t_exam_new.html", avail=avail, f={}, avail_js={f"{k[0] or ''}|{k[1]}": v for k, v in avail.items()})


def exam_questions(e):
    db = get_db()
    ids = jload(e["question_ids"])
    rows = {r["id"]: r for r in db.execute(f"SELECT * FROM questions WHERE id IN ({','.join('?' * len(ids)) or 'NULL'})", ids)} if ids else {}
    return [q_dict(rows[i]) for i in ids if i in rows]


@app.route("/gv/de-kiem-tra/<int:eid>", methods=["GET", "POST"], endpoint="t_exam")
@login_required(T)
def t_exam(eid):
    db, c = get_db(), current_course()
    e = owned("exams", eid)
    n_att = db.execute("SELECT COUNT(*) FROM attempts WHERE exam_id = ?", (eid,)).fetchone()[0]
    if request.method == "POST":
        act = request.form["action"]
        if act == "publish":
            db.execute("UPDATE exams SET published = 1 - published WHERE id = ?", (eid,))
        elif act == "regen" and (e["randomize"] or not n_att):
            spec = jload(e["spec"], {})
            ids, short = pick_questions(c["id"], spec.get("chapters", []), spec.get("topic", ""), spec.get("matrix", {}))
            if short:
                flash("Không đủ câu để tạo lại: " + "; ".join(short))
            else:
                db.execute("UPDATE exams SET question_ids = ? WHERE id = ?", (jdump(ids), eid))
                flash("Đã chọn lại bộ câu hỏi.")
        elif act == "settings":
            f = request.form
            db.execute("UPDATE exams SET title=?, time_limit=?, max_attempts=?, opens_at=?, closes_at=?, show_answers=?, randomize=? WHERE id=?",
                       (f["title"].strip() or e["title"], int(f.get("time_limit") or 0), int(f.get("max_attempts") or 0), parse_dt(f.get("opens_at")),
                        parse_dt(f.get("closes_at")), 1 if f.get("show_answers") else 0, 0 if f.get("mode") == "fixed" else 1, eid))
        elif act == "delete":
            db.execute("DELETE FROM exams WHERE id = ?", (eid,))
            db.commit()
            flash("Đã xoá đề. Các bài làm cũ vẫn được giữ trong thống kê.")
            return redirect(url_for("t_exams"))
        db.commit()
        return redirect(url_for("t_exam", eid=eid))
    qs = exam_questions(e)
    spec = jload(e["spec"], {})
    # pool size per level for this exam's scope (what each student's random draw comes from)
    pool = {}
    for lv in LEVELS:
        sql, args = "SELECT COUNT(*) FROM questions WHERE course_id = ? AND status = 'approved' AND level = ?", [c["id"], lv]
        if spec.get("chapters"):
            sql += f" AND chapter_id IN ({','.join('?' * len(spec['chapters']))})"
            args += spec["chapters"]
        if spec.get("topic"):
            sql += " AND (topic LIKE ? OR component LIKE ?)"
            args += [f"%{spec['topic']}%"] * 2
        pool[lv] = db.execute(sql, args).fetchone()[0]
    level_count = {lv: spec.get("matrix", {}).get(lv, sum(1 for q in qs if q["level"] == lv)) for lv in LEVELS}
    bd = an.breakdown(c["id"], exam_id=eid)
    return render_template("t_exam.html", e=e, qs=qs, n_att=n_att, level_count=level_count, pool=pool, dist=an.score_distribution(eid), bd=bd,
                           hard=an.hard_questions(bd["rows"], 8), spec=spec)


@app.route("/gv/de-kiem-tra/<int:eid>.docx", endpoint="t_exam_docx")
@login_required(T)
def t_exam_docx(eid):
    e = owned("exams", eid)
    data = docs.exam_docx(e, current_course(), exam_questions(e), request.args.get("school", ""), with_key=request.args.get("dap_an") == "1")
    name = re.sub(r"[^\w -]", "", e["title"])[:80] or "de-kiem-tra"
    suffix = " - dap an" if request.args.get("dap_an") == "1" else ""
    return send_file(io.BytesIO(data), as_attachment=True, download_name=f"{name}{suffix}.docx")


# ---------------- 5. learning results ----------------

@app.route("/gv/ket-qua", endpoint="t_results")
@login_required(T)
def t_results():
    c = current_course()
    ch = request.args.get("chuong", type=int)
    return render_template("t_results.html", students=an.student_overview(c["id"]), bd=an.breakdown(c["id"], chapter_id=ch),
                           exams=an.exam_summary(c["id"]), sel_ch=ch)


@app.route("/gv/ket-qua.csv", endpoint="t_results_csv")
@login_required(T)
def t_results_csv():
    c = current_course()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Mã SV", "Họ tên", "Tên đăng nhập", "Số lượt làm bài", "Số bài kiểm tra", "Điểm TB (thang 10)", "Tiến bộ", "Hoàn thành học liệu"])
    for s in an.student_overview(c["id"]):
        w.writerow([s["code"] or "", s["name"], s["username"], s["n"], s["n_exam"], f"{s['avg']:.2f}" if s["avg"] is not None else "",
                    f"{s['trend']:+.2f}" if s["trend"] is not None else "", f"{s['done']}/{s['total_mat']}"])
    return send_file(io.BytesIO(("﻿" + buf.getvalue()).encode("utf-8")), as_attachment=True, download_name=f"ket-qua-{c['code']}.csv", mimetype="text/csv")


@app.route("/gv/ket-qua/sv/<int:sid>/mat-khau", methods=["POST"], endpoint="t_student_password")
@login_required(T)
def t_student_password(sid):
    """Teacher resets the password of a student enrolled in one of their courses."""
    from werkzeug.security import generate_password_hash
    import core
    db, c = get_db(), current_course()
    st = db.execute("SELECT u.* FROM users u JOIN enrollments e ON e.student_id = u.id WHERE u.id = ? AND e.course_id = ? AND u.role = 'student'",
                    (sid, c["id"])).fetchone()
    if not st:
        abort(404)
    pw = request.form.get("new_password", "")
    if len(pw) < 6:
        flash("Mật khẩu mới cần ít nhất 6 ký tự.")
    else:
        db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(pw), sid))
        db.commit()
        core._FAILS.pop(st["username"], None)  # lift any temporary lock from failed attempts
        flash(f"Đã đặt lại mật khẩu cho {st['full_name']} (tên đăng nhập: {st['username']}).")
    return redirect(url_for("t_student", sid=sid))


@app.route("/gv/ket-qua/sv/<int:sid>", endpoint="t_student")
@login_required(T)
def t_student(sid):
    db, c = get_db(), current_course()
    st = db.execute("SELECT u.* FROM users u JOIN enrollments e ON e.student_id = u.id WHERE u.id = ? AND e.course_id = ?", (sid, c["id"])).fetchone()
    if not st:
        abort(404)
    attempts = db.execute("SELECT * FROM attempts WHERE course_id = ? AND student_id = ? AND submitted_at IS NOT NULL ORDER BY submitted_at DESC", (c["id"], sid)).fetchall()
    chats = db.execute("SELECT * FROM chat_messages WHERE course_id = ? AND student_id = ? AND role = 'user' ORDER BY created_at DESC LIMIT 30", (c["id"], sid)).fetchall()
    bd = an.breakdown(c["id"], student_id=sid)
    return render_template("t_student.html", st=st, attempts=attempts, chats=chats, bd=bd, series=an.progress_series(c["id"], sid),
                           completion=an.completion(c["id"], sid), lessons=an.lesson_completion(c["id"], sid), errors=an.common_errors(bd["rows"], 10))


# ---------------- 6. error analysis ----------------

@app.route("/gv/phan-tich", endpoint="t_analysis")
@login_required(T)
def t_analysis():
    db, c = get_db(), current_course()
    ch, ex = request.args.get("chuong", type=int), request.args.get("de", type=int)
    bd = an.breakdown(c["id"], chapter_id=ch, exam_id=ex)
    errors = an.common_errors(bd["rows"])
    last = db.execute("SELECT * FROM analyses WHERE course_id = ? ORDER BY created_at DESC LIMIT 1", (c["id"],)).fetchone()
    exams = db.execute("SELECT id, title FROM exams WHERE course_id = ? ORDER BY created_at DESC", (c["id"],)).fetchall()
    return render_template("t_analysis.html", bd=bd, errors=errors, by_comp=an.errors_by_component(errors), hard=an.hard_questions(bd["rows"]),
                           last=last, exams=exams, sel_ch=ch, sel_ex=ex)


@app.route("/api/ai/phan-tich", methods=["POST"], endpoint="api_analysis")
@login_required(T)
def api_analysis():
    if (r := ai_guard()):
        return r
    db, c = get_db(), current_course()
    ch, ex = request.form.get("chuong", type=int), request.form.get("de", type=int)
    bd = an.breakdown(c["id"], chapter_id=ch, exam_id=ex)
    rows = bd["rows"]
    scope = "toàn học phần"
    if ch:
        scope = "chương " + (db.execute("SELECT title FROM chapters WHERE id = ?", (ch,)).fetchone() or {"title": ""})["title"]
    if ex:
        scope += ", đề " + (db.execute("SELECT title FROM exams WHERE id = ?", (ex,)).fetchone() or {"title": ""})["title"]
    stats = dict(n_attempts=len({r["attempt_id"] for r in rows}), n_students=len({r["student_id"] for r in rows}),
                 chapters=bd["chapters"][:15], components=bd["components"][:25], levels=bd["levels"], errors=an.common_errors(rows, 25),
                 hard=an.hard_questions(rows, 15),
                 chat=[r["content"][:200] for r in db.execute("SELECT content FROM chat_messages WHERE course_id = ? AND role = 'user' ORDER BY created_at DESC LIMIT 30", (c["id"],))])
    prompt = ai.analysis_prompt(f"{c['code']} – {c['name']}", scope, stats)
    cid = c["id"]

    def gen():
        parts = []
        try:
            for t in ai.stream_text(ai.SYSTEM_ANALYSIS, [{"role": "user", "content": prompt}], effort="medium"):
                parts.append(t)
                yield t
        except Exception as e:
            yield "[[ERROR]]" + ai.friendly_error(e)
            return
        db_write("INSERT INTO analyses (course_id, scope, content, created_at) VALUES (?,?,?,?)", (cid, scope, "".join(parts), now()))
    return stream_response(gen())
