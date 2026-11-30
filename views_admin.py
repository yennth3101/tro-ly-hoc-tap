"""Quản trị: tài khoản giảng viên và phân công giảng dạy. Chỉ giảng viên quản trị (tài khoản giảng viên đầu tiên) dùng được."""
from datetime import datetime

from flask import abort, flash, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

import core
from core import TERMS, admin_id, app, current_user, is_admin, login_required, school_years
from db import get_db, now


@app.context_processor
def inject_admin():
    return dict(is_admin=is_admin() if current_user() else False)


def _valid_username(u):
    return bool(u) and u.replace("_", "").replace(".", "").isalnum() and u.isascii()


def current_term():
    """Kỳ 1: Aug–Dec, Kỳ 2: Jan–May, Kỳ phụ: Jun–Jul."""
    m = datetime.now().month
    return TERMS[0] if m >= 8 else TERMS[1] if m <= 5 else TERMS[2]


@app.route("/gv/giang-vien", methods=["GET", "POST"], endpoint="t_teachers")
@login_required("teacher", course=False)
def t_teachers():
    if not is_admin():
        abort(403)
    db, me = get_db(), current_user()
    form = {}
    if request.method == "POST":
        f = request.form
        action = f.get("action", "create")
        if action == "create":
            form = dict(full_name=f.get("full_name", "").strip(), username=f.get("username", "").strip().lower(),
                        gender=f.get("gender") if f.get("gender") in ("nam", "nu") else "")
            pw = f.get("password", "")
            if not form["full_name"] or not form["username"]:
                flash("Cần nhập họ tên và tên đăng nhập.")
            elif not _valid_username(form["username"]):
                flash("Tên đăng nhập chỉ gồm chữ không dấu, số, dấu chấm hoặc gạch dưới, viết liền.")
            elif len(pw) < 6:
                flash("Mật khẩu cần ít nhất 6 ký tự.")
            elif db.execute("SELECT 1 FROM users WHERE username = ?", (form["username"],)).fetchone():
                flash("Tên đăng nhập này đã có người dùng, hãy chọn tên khác.")
            else:
                db.execute("INSERT INTO users (username, full_name, password_hash, role, created_at, gender) VALUES (?,?,?,?,?,?)",
                           (form["username"], form["full_name"], generate_password_hash(pw), "teacher", now(), form["gender"]))
                db.commit()
                flash(f"Đã tạo tài khoản giảng viên {form['full_name']} (tên đăng nhập: {form['username']}). "
                      "Phân công học phần cho giảng viên ở mục Phân công giảng dạy.")
                return redirect(url_for("t_teachers"))
        elif action in ("edit", "reset", "delete"):
            t = db.execute("SELECT * FROM users WHERE id = ? AND role = 'teacher'", (f.get("id", type=int),)).fetchone()
            if not t or (t["id"] == me["id"] and action != "edit"):
                abort(404)
            if action == "edit":
                name, user = f.get("full_name", "").strip(), f.get("username", "").strip().lower()
                if not name or not _valid_username(user):
                    flash("Cần nhập họ tên; tên đăng nhập chỉ gồm chữ không dấu, số, dấu chấm hoặc gạch dưới.")
                elif db.execute("SELECT 1 FROM users WHERE username = ? AND id != ?", (user, t["id"])).fetchone():
                    flash("Tên đăng nhập này đã có người dùng, hãy chọn tên khác.")
                else:
                    gender = f.get("gender") if f.get("gender") in ("nam", "nu") else ""
                    db.execute("UPDATE users SET full_name = ?, username = ?, gender = ? WHERE id = ?", (name, user, gender, t["id"]))
                    db.commit()
                    flash(f"Đã cập nhật thông tin {name} (tên đăng nhập: {user}).")
            elif action == "reset":
                pw = f.get("new_password", "")
                if len(pw) < 6:
                    flash("Mật khẩu mới cần ít nhất 6 ký tự.")
                else:
                    db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(pw), t["id"]))
                    db.commit()
                    core._FAILS.pop(t["username"], None)
                    flash(f"Đã đặt lại mật khẩu cho {t['full_name']} (tên đăng nhập: {t['username']}).")
            else:
                # course data belongs to the course, not the teacher: hand any course they created over to the admin
                db.execute("UPDATE courses SET teacher_id = ? WHERE teacher_id = ?", (me["id"], t["id"]))
                db.execute("DELETE FROM course_teachers WHERE teacher_id = ?", (t["id"],))
                db.execute("DELETE FROM users WHERE id = ?", (t["id"],))
                db.commit()
                flash(f"Đã xoá tài khoản giảng viên {t['full_name']}. Các học phần vẫn giữ nguyên.")
            return redirect(url_for("t_teachers"))
    rows = db.execute("SELECT * FROM users WHERE role = 'teacher' ORDER BY id").fetchall()
    links = {}
    for r in db.execute("""SELECT ct.teacher_id, c.* FROM course_teachers ct JOIN courses c ON c.id = ct.course_id
                           ORDER BY c.school_year DESC, c.term, c.code"""):
        links.setdefault(r["teacher_id"], []).append(r)
    return render_template("t_teachers.html", rows=rows, form=form, admin=admin_id(), links=links)


@app.route("/gv/phan-cong", methods=["GET", "POST"], endpoint="t_assign")
@login_required("teacher", course=False)
def t_assign():
    if not is_admin():
        abort(403)
    db, me = get_db(), current_user()
    year_list, year_now = school_years()
    year = request.values.get("nam", year_now)
    term = request.values.get("ky", current_term())
    if request.method == "POST":
        valid = {r[0] for r in db.execute("SELECT id FROM users WHERE role = 'teacher' AND id != ?", (me["id"],))}
        changed = 0
        for cid in {int(x) for x in request.form.getlist("course_ids") if x.isdigit()}:
            if not db.execute("SELECT 1 FROM courses WHERE id = ?", (cid,)).fetchone():
                continue
            want = {int(x) for x in request.form.getlist(f"t_{cid}") if x.isdigit()} & valid
            have = {r[0] for r in db.execute("SELECT teacher_id FROM course_teachers WHERE course_id = ?", (cid,))}
            for tid in want - have:
                db.execute("INSERT INTO course_teachers (course_id, teacher_id, assigned_at) VALUES (?,?,?)", (cid, tid, now()))
            for tid in have - want:
                db.execute("DELETE FROM course_teachers WHERE course_id = ? AND teacher_id = ?", (cid, tid))
            changed += bool(want ^ have)
        db.commit()
        flash(f"Đã lưu phân công ({changed} học phần thay đổi)." if changed else "Không có thay đổi nào.")
        return redirect(url_for("t_assign", nam=year, ky=term, xem=request.form.get("xem", "")))
    where, args = [], []
    if year == "none":
        where.append("c.school_year = ''")
    elif year:
        where.append("c.school_year = ?"); args.append(year)
    if term and year != "none":
        where.append("c.term = ?"); args.append(term)
    if where and year != "none":
        # courses created before school year / term existed are always listed, so none is ever missed
        where = ["((" + " AND ".join(where) + ") OR c.school_year = '')"]
    courses = db.execute(f"""SELECT c.*, (SELECT COUNT(*) FROM enrollments e WHERE e.course_id = c.id) AS n_students FROM courses c
                             {('WHERE ' + ' AND '.join(where)) if where else ''} ORDER BY c.school_year DESC, c.term, c.code""", args).fetchall()
    teachers = db.execute("SELECT id, full_name, username FROM users WHERE role = 'teacher' AND id != ? ORDER BY full_name", (me["id"],)).fetchall()
    assigned = {}
    for r in db.execute("SELECT course_id, teacher_id FROM course_teachers"):
        assigned.setdefault(r["course_id"], set()).add(r["teacher_id"])
    shown = {c["id"] for c in courses}
    by_teacher = [(t, [c for c in courses if t["id"] in assigned.get(c["id"], set())]) for t in teachers]
    has_legacy = bool(db.execute("SELECT 1 FROM courses WHERE school_year = ''").fetchone())
    return render_template("t_assign.html", courses=courses, teachers=teachers, assigned=assigned, by_teacher=by_teacher,
                           year=year, term=term, years=year_list, terms=TERMS, view=request.args.get("xem", ""),
                           hl=request.args.get("hl", type=int), has_legacy=has_legacy,
                           unassigned=sum(1 for c in shown if not assigned.get(c)))
