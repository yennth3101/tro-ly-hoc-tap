"""Flask app object, auth, course context, shared helpers and the account/course/home pages."""
import os
import random
import re
import secrets
import sqlite3
import string
from datetime import datetime
from functools import wraps

from flask import (Flask, Response, abort, flash, g, redirect, render_template, request, session,
                   stream_with_context, url_for)
from markupsafe import Markup, escape
from werkzeug.security import check_password_hash, generate_password_hash

import ai
import docs
from db import close_db, get_db, now

BASE = os.path.dirname(os.path.abspath(__file__))


def load_env():
    path = os.path.join(BASE, ".env")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if v.strip():
                    os.environ.setdefault(k.strip(), v.strip().strip('"'))


load_env()
INSTANCE = os.environ.get("INSTANCE_DIR", os.path.join(BASE, "instance"))
UPLOADS = os.path.join(INSTANCE, "uploads")
os.makedirs(UPLOADS, exist_ok=True)


def secret_key():
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    path = os.path.join(INSTANCE, "secret.key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    return open(path).read().strip()


app = Flask(__name__)
app.config.update(
    SECRET_KEY=secret_key(),
    DATABASE=os.environ.get("DATABASE", os.path.join(INSTANCE, "trolyhoctap.db")),
    MAX_CONTENT_LENGTH=60 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)
app.teardown_appcontext(close_db)
if os.environ.get("TRUST_PROXY") == "1":  # behind Cloudflare Tunnel / Render / Nginx with HTTPS
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
if os.environ.get("COOKIE_SECURE") == "1":  # only when every visitor comes through HTTPS (cloud hosting)
    app.config["SESSION_COOKIE_SECURE"] = True
app.jinja_env.filters["md"] = docs.md_to_html
LETTERS = "ABCD"
LEVELS = ai.LEVELS


@app.template_filter("dt")
def fmt_dt(ts):
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M") if ts else ""


@app.template_filter("dtlocal")
def fmt_dtlocal(ts):
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%dT%H:%M") if ts else ""


@app.template_filter("pct")
def fmt_pct(x):
    return "—" if x is None else f"{round(100 * x)}%"


def page_head(cls, eyebrow, title, sub=""):
    s = f'<div class="head"><div class="eyebrow {escape(cls)}">{escape(eyebrow)}</div><h2>{escape(title)}</h2>'
    if sub:
        s += f'<p class="sub">{escape(sub)}</p>'
    return Markup(s + "</div>")


def line_chart(points, height=140, ymax=10):
    """Small SVG line chart. points: list of (label, value 0..ymax)."""
    if not points:
        return Markup('<div class="empty">Chưa có dữ liệu.</div>')
    w, h, pl, pr, pt, pb = 640, height, 34, 12, 10, 26
    n = len(points)
    xs = [pl + (w - pl - pr) * (i / (n - 1) if n > 1 else 0.5) for i in range(n)]
    ys = [pt + (h - pt - pb) * (1 - v / ymax) for _, v in points]
    grid = "".join(
        f'<line x1="{pl}" x2="{w - pr}" y1="{pt + (h - pt - pb) * (1 - t / ymax):.1f}" y2="{pt + (h - pt - pb) * (1 - t / ymax):.1f}" class="grid"/>'
        f'<text x="{pl - 6}" y="{pt + (h - pt - pb) * (1 - t / ymax) + 4:.1f}" text-anchor="end" class="axis">{t:g}</text>'
        for t in (0, ymax / 2, ymax))
    path = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{4 if i == n - 1 else 3}" class="dot"><title>{escape(lbl)}: {v:.1f}</title></circle>'
                   for i, ((lbl, v), x, y) in enumerate(zip(points, xs, ys)))
    step = max(1, n // 8)
    labels = "".join(f'<text x="{x:.1f}" y="{h - 6}" text-anchor="middle" class="axis">{i + 1}</text>' for i, x in enumerate(xs) if i % step == 0 or i == n - 1)
    return Markup(f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" aria-label="Biểu đồ tiến bộ">{grid}'
                  f'<polyline points="{path}" class="line"/>{dots}{labels}</svg>')


def donut(items, unit="", colors=None):
    """SVG donut chart with legend. items: list of (label, value). colors: slot numbers (1 blue, 2 green, 3 amber,
    4 red, 5 violet, 6 gray) per item; default is slot order."""
    colors = colors or list(range(1, len(items) + 1))
    total = sum(v for _, v in items)
    if not total:
        return Markup('<div class="empty">Chưa có dữ liệu.</div>')
    shown = [(i, l, v) for i, (l, v) in enumerate(items) if v]
    gap = 0.9 if len(shown) > 1 else 0
    segs, pos = [], 0.0
    for i, lbl, v in shown:
        frac = 100 * v / total
        seg = max(frac - gap, 0.3)
        segs.append(f'<circle class="seg s{colors[i]}" cx="21" cy="21" r="15.915" stroke-dasharray="{seg:.2f} {100 - seg:.2f}" '
                    f'stroke-dashoffset="{25 - pos:.2f}"><title>{escape(lbl)}: {v} {escape(unit)} ({frac:.0f}%)</title></circle>')
        pos += frac
    legend = "".join(f'<li><i class="sw s{colors[i]}"></i><span>{escape(lbl)}</span><b>{v}</b><small>{100 * v / total:.0f}%</small></li>'
                     for i, (lbl, v) in enumerate(items))
    return Markup(f'<div class="donut"><svg viewBox="0 0 42 42" role="img" aria-label="Biểu đồ tròn">'
                  f'<circle class="track" cx="21" cy="21" r="15.915"/>{"".join(segs)}'
                  f'<text x="21" y="21" class="d-total">{total}</text><text x="21" y="26.5" class="d-unit">{escape(unit)}</text></svg>'
                  f'<ul class="d-legend">{legend}</ul></div>')


app.jinja_env.globals.update(head=page_head, line_chart=line_chart, donut=donut, LEVELS=LEVELS)


def _fromjson(v):
    import json
    try:
        return json.loads(v or "[]")
    except (TypeError, ValueError):
        return []


app.jinja_env.filters["fromjson"] = _fromjson


# ---------------- auth & context ----------------

def current_user():
    if "user" not in g:
        uid = session.get("uid")
        g.user = get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone() if uid else None
    return g.user


def admin_id():
    """The admin is the first teacher account; only the admin creates teacher accounts and courses and assigns teachers."""
    if "admin_id" not in g:
        g.admin_id = get_db().execute("SELECT MIN(id) FROM users WHERE role = 'teacher'").fetchone()[0]
    return g.admin_id


def is_admin(user=None):
    user = user or current_user()
    return bool(user) and user["role"] == "teacher" and user["id"] == admin_id()


def user_courses(user):
    db = get_db()
    if user["role"] == "teacher":
        if is_admin(user):
            return db.execute("SELECT * FROM courses ORDER BY created_at DESC").fetchall()
        return db.execute("""SELECT * FROM courses WHERE id IN (SELECT course_id FROM course_teachers WHERE teacher_id = ?)
                             ORDER BY created_at DESC""", (user["id"],)).fetchall()
    return db.execute("SELECT c.* FROM courses c JOIN enrollments e ON e.course_id = c.id WHERE e.student_id = ? ORDER BY e.joined_at DESC",
                      (user["id"],)).fetchall()


def current_course():
    if "course" not in g:
        user = current_user()
        g.course = None
        if user:
            courses = user_courses(user)
            cid = session.get("course_id")
            g.course = next((c for c in courses if c["id"] == cid), courses[0] if courses else None)
    return g.course


def login_required(role=None, course=True):
    def deco(fn):
        @wraps(fn)
        def inner(*a, **kw):
            user = current_user()
            if not user:
                return redirect(url_for("login", next=request.path))
            if role and user["role"] != role:
                abort(403)
            if course and not current_course():
                flash("Bạn cần tham gia một học phần trước." if user["role"] == "student" else
                      "Hãy tạo học phần đầu tiên." if is_admin(user) else "Bạn chưa được gán học phần nào. Hãy liên hệ quản trị viên.")
                return redirect(url_for("courses"))
            return fn(*a, **kw)
        return inner
    return deco


def is_teacher():
    return current_user() is not None and current_user()["role"] == "teacher"


@app.before_request
def csrf_protect():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    if request.method == "POST":
        token = request.form.get("csrf") or request.headers.get("X-CSRF")
        if not token or not secrets.compare_digest(token, session["csrf"]):
            abort(400, "Phiên làm việc đã hết hạn, hãy tải lại trang.")


def student_preview():
    """True while a teacher is looking at the course through the student pages."""
    u = current_user()
    return bool(u) and u["role"] == "teacher" and bool(session.get("preview"))


@app.before_request
def leave_preview_on_teacher_pages():
    # opening any teacher or admin page ends the student view, so the navigation always matches the page
    ep = request.endpoint or ""
    if session.get("preview") and (ep.startswith("t_") or ep in ("courses", "account")):
        session.pop("preview", None)


@app.route("/xem-nhu-sinh-vien", endpoint="student_view")
def student_view():
    u = current_user()
    if not u or u["role"] != "teacher":
        return redirect(url_for("home"))
    if request.args.get("thoat"):
        session.pop("preview", None)
        return redirect(url_for("home"))
    session["preview"] = 1
    return redirect(url_for("home"))


def course_structure(course_id):
    """[(chapter_row, [lesson_rows])] ordered."""
    db = get_db()
    chapters = db.execute("SELECT * FROM chapters WHERE course_id = ? ORDER BY position, id", (course_id,)).fetchall()
    lessons = db.execute("SELECT * FROM lessons WHERE course_id = ? ORDER BY position, id", (course_id,)).fetchall()
    return [(c, [l for l in lessons if l["chapter_id"] == c["id"]]) for c in chapters]


def placement_value(chapter_id, lesson_id):
    return f"{chapter_id or ''}:{lesson_id or ''}"


def parse_placement(value):
    """'12:34' -> (12, 34) validated against the current course."""
    c, _, l = (value or ":").partition(":")
    cid = int(c) if c.isdigit() else None
    lid = int(l) if l.isdigit() else None
    db, course = get_db(), current_course()
    if cid and not db.execute("SELECT 1 FROM chapters WHERE id = ? AND course_id = ?", (cid, course["id"])).fetchone():
        cid = None
    if lid:
        row = db.execute("SELECT chapter_id FROM lessons WHERE id = ? AND course_id = ?", (lid, course["id"])).fetchone()
        if row:
            cid = row["chapter_id"]
        else:
            lid = None
    return cid, lid


@app.context_processor
def inject():
    user = current_user()
    course = current_course() if user else None
    pending = 0
    if course and user["role"] == "teacher":
        pending = get_db().execute("SELECT COUNT(*) FROM questions WHERE course_id = ? AND status = 'pending'", (course["id"],)).fetchone()[0]
    open_exams = 0
    if course and user and (user["role"] == "student" or student_preview()):
        try:
            from views_student import exam_state
            for e in get_db().execute("SELECT * FROM exams WHERE course_id = ? AND published = 1", (course["id"],)):
                st = exam_state(e, user["id"])
                open_exams += 1 if st["open_att"] or (st["status"] == "mở" and not st["used"]) else 0
        except Exception:
            open_exams = 0
    return dict(me=user, course=course, my_courses=user_courses(user) if user else [], csrf=session.get("csrf", ""), nav_open_exams=open_exams,
                ai_ok=ai.available(), LETTERS=LETTERS, placement_value=placement_value, nav_pending=pending, preview=student_preview(),
                structure=(lambda: course_structure(course["id"])) if course else (lambda: []))


def owned(table, row_id):
    row = get_db().execute(f"SELECT * FROM {table} WHERE id = ? AND course_id = ?", (row_id, current_course()["id"])).fetchone()
    if not row:
        abort(404)
    return row


def stream_response(gen):
    return Response(stream_with_context(gen), mimetype="text/plain; charset=utf-8",
                    headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"})


def ai_guard():
    if not ai.available():
        return Response("[[ERROR]]Chưa cấu hình khoá API Claude (ANTHROPIC_API_KEY) trên máy chủ.", mimetype="text/plain; charset=utf-8")
    return None


def db_write(sql, args):
    """Write from inside a streaming generator (request context DB may be closed)."""
    con = sqlite3.connect(app.config["DATABASE"])
    con.execute(sql, args)
    con.commit()
    con.close()


# ---------------- auth pages ----------------

_FAILS = {}  # username -> [timestamps of failed logins]
MAX_FAILS, FAIL_WINDOW = 5, 600


@app.route("/dang-nhap", methods=["GET", "POST"], endpoint="login")
def login():
    if request.method == "POST":
        name = request.form["username"].strip().lower()
        recent = [t for t in _FAILS.get(name, []) if now() - t < FAIL_WINDOW]
        if len(recent) >= MAX_FAILS:
            flash("Tài khoản tạm khoá đăng nhập 10 phút do nhập sai mật khẩu nhiều lần.")
            return render_template("login.html"), 429
        u = get_db().execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()
        if not (u and check_password_hash(u["password_hash"], request.form["password"])):
            _FAILS[name] = recent + [now()]
        else:
            _FAILS.pop(name, None)
            token = session.get("csrf")
            session.clear()
            session["uid"], session["csrf"] = u["id"], token
            nxt = request.args.get("next") or ""
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("home"))
        if name in _FAILS:
            flash("Sai tên đăng nhập hoặc mật khẩu.")
    return render_template("login.html")


@app.route("/dang-ky", methods=["GET", "POST"], endpoint="register")
def register():
    if request.method == "POST":
        f = request.form
        username = f["username"].strip().lower()
        if len(f["password"]) < 6:
            flash("Mật khẩu cần ít nhất 6 ký tự.")
        elif "password2" in f and f["password2"] != f["password"]:
            flash("Hai lần nhập mật khẩu không khớp. Hãy nhập lại.")
        elif not username.replace("_", "").replace(".", "").isalnum() or not username.isascii():
            flash("Tên đăng nhập chỉ gồm chữ không dấu, số, dấu chấm hoặc gạch dưới.")
        else:
            db = get_db()
            course = None
            if f.get("join_code", "").strip():
                course = db.execute("SELECT * FROM courses WHERE join_code = ?", (f["join_code"].strip().upper(),)).fetchone()
                if not course:
                    flash("Mã lớp không đúng.")
                    return render_template("register.html", form=f)
            try:
                cur = db.execute("INSERT INTO users (username, full_name, password_hash, role, student_code, created_at, class_name) VALUES (?,?,?,?,?,?,?)",
                                 (username, f["full_name"].strip(), generate_password_hash(f["password"]), "student", f.get("student_code", "").strip(), now(),
                                  " ".join(f.get("class_name", "").split())[:60]))
            except sqlite3.IntegrityError:
                flash("Tên đăng nhập đã có người dùng.")
                return render_template("register.html", form=f)
            if course:
                db.execute("INSERT INTO enrollments VALUES (?,?,?)", (course["id"], cur.lastrowid, now()))
            db.commit()
            token = session.get("csrf")
            session.clear()
            session["uid"], session["csrf"] = cur.lastrowid, token
            return redirect(url_for("home"))
        return render_template("register.html", form=f)
    return render_template("register.html", form={"join_code": request.args.get("ma", "")[:12]})


@app.route("/dang-xuat", methods=["POST"], endpoint="logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/tai-khoan", methods=["GET", "POST"], endpoint="account")
@login_required(course=False)
def account():
    if request.method == "POST" and request.form.get("action") == "profile":
        user = current_user()
        name = " ".join(request.form.get("full_name", "").split())[:80]
        cls = " ".join(request.form.get("class_name", "").split())[:60]
        if not name:
            flash("Họ và tên không được để trống.")
        else:
            get_db().execute("UPDATE users SET full_name = ?, class_name = ? WHERE id = ?", (name, cls, user["id"]))
            get_db().commit()
            flash("Đã lưu thông tin cá nhân.")
        nxt = request.form.get("next", "")
        return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("account"))
    if request.method == "POST":
        user = current_user()
        if not check_password_hash(user["password_hash"], request.form["old"]):
            flash("Mật khẩu hiện tại không đúng.")
        elif len(request.form["new"]) < 6:
            flash("Mật khẩu mới cần ít nhất 6 ký tự.")
        else:
            get_db().execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(request.form["new"]), user["id"]))
            get_db().commit()
            flash("Đã đổi mật khẩu.")
    return render_template("account.html")


# ---------------- courses & home ----------------

def new_join_code():
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=6))


TERMS = ("Kỳ 1", "Kỳ 2", "Kỳ phụ")


def valid_year(y):
    import re
    m = re.fullmatch(r"(\d{4})-(\d{4})", (y or "").strip())
    return bool(m) and int(m.group(2)) == int(m.group(1)) + 1


def school_years():
    """School years from 5 years back to next year; the current one (starting in August) first in order of use."""
    today = datetime.now()
    start = today.year if today.month >= 8 else today.year - 1
    return [f"{y}-{y + 1}" for y in range(start + 1, start - 6, -1)], f"{start}-{start + 1}"


@app.route("/hoc-phan", methods=["GET", "POST"], endpoint="courses")
@login_required(course=False)
def courses():
    user, db = current_user(), get_db()
    if request.method == "POST":
        action = request.form.get("action")
        mine = {c["id"] for c in user_courses(user)} if user["role"] == "teacher" else set()
        if action in ("create", "edit", "delete") and not is_admin(user):
            abort(403)
        if action == "create":
            f = request.form
            year, term = f.get("school_year", "").strip(), f.get("term", "").strip()
            code, name = f.get("code", "").strip(), f.get("name", "").strip()
            if not valid_year(year) or term not in TERMS or not code or not name:
                flash("Cần chọn năm học, học kỳ và nhập mã, tên học phần.")
                return redirect(url_for("courses"))
            cur = db.execute("INSERT INTO courses (teacher_id, code, name, join_code, description, created_at, school_year, term) VALUES (?,?,?,?,?,?,?,?)",
                             (user["id"], code, name, new_join_code(), "", now(), year, term))
            cid = cur.lastrowid
            db.commit()
            session["course_id"] = cid
            flash(f"Đã tạo học phần {code} – {name} ({year}, {term}).")
            return redirect(url_for("courses", moi=cid))
        if action == "join" and user["role"] == "student":
            c = db.execute("SELECT * FROM courses WHERE join_code = ?", (request.form["join_code"].strip().upper(),)).fetchone()
            if not c:
                flash("Mã lớp không đúng.")
            else:
                db.execute("INSERT OR IGNORE INTO enrollments VALUES (?,?,?)", (c["id"], user["id"], now()))
                db.commit()
                session["course_id"] = c["id"]
                flash(f"Đã tham gia học phần {c['name']}.")
        elif action == "switch":
            session["course_id"] = int(request.form["course_id"])
            back = request.form.get("back") or ""
            return redirect(back if back.startswith("/") and not back.startswith("//") else url_for("home"))
        elif action == "regen" and user["role"] == "teacher":
            if int(request.form["course_id"]) not in mine:
                abort(404)
            code = re.sub(r"\s+", "", request.form.get("join_code", "")).upper()
            if not code:
                code = new_join_code()
            if not re.fullmatch(r"[A-Z0-9-]{4,16}", code):
                flash("Mã lớp chỉ gồm chữ không dấu, số hoặc dấu gạch ngang, dài 4–16 ký tự.")
            elif db.execute("SELECT 1 FROM courses WHERE join_code = ? AND id != ?", (code, request.form["course_id"])).fetchone():
                flash(f"Mã lớp {code} đã được học phần khác dùng, hãy chọn mã khác.")
            else:
                db.execute("UPDATE courses SET join_code = ? WHERE id = ?", (code, request.form["course_id"]))
                db.commit()
                flash(f"Đã đổi mã lớp thành {code}. Link mời cũ không còn dùng được, hãy gửi link mới cho sinh viên.")
        elif action == "edit":
            f = request.form
            if f.get("code", "").strip() and f.get("name", "").strip() and valid_year(f.get("school_year", "")) and f.get("term") in TERMS:
                db.execute("UPDATE courses SET code = ?, name = ?, school_year = ?, term = ? WHERE id = ?",
                           (f["code"].strip(), f["name"].strip(), f["school_year"].strip(), f["term"], f["course_id"]))
                db.commit()
                flash("Đã cập nhật thông tin học phần.")
            else:
                flash("Cần chọn năm học, học kỳ và nhập mã, tên học phần.")
        elif action == "delete":
            cid = int(request.form["course_id"])
            if not db.execute("SELECT 1 FROM courses WHERE id = ?", (cid,)).fetchone():
                abort(404)
            used = sum(db.execute(f"SELECT COUNT(*) FROM {t} WHERE course_id = ?", (cid,)).fetchone()[0]
                       for t in ("materials", "lectures", "questions", "exams", "enrollments", "attempts"))
            if used:  # safety: only empty courses can be deleted from the UI
                flash("Chỉ xoá được học phần chưa có tài liệu, bài giảng, câu hỏi, đề hay sinh viên.")
            else:
                db.execute("DELETE FROM courses WHERE id = ?", (cid,))
                db.commit()
                if session.get("course_id") == cid:
                    session.pop("course_id", None)
                flash("Đã xoá học phần trống.")
        return redirect(url_for("courses"))
    rows = [(c, db.execute("SELECT COUNT(*) FROM enrollments WHERE course_id = ?", (c["id"],)).fetchone()[0]) for c in user_courses(user)]
    assigned = {}
    if user["role"] == "teacher":
        for r in db.execute("""SELECT ct.course_id, u.id, u.full_name, u.username FROM course_teachers ct JOIN users u ON u.id = ct.teacher_id
                               ORDER BY u.full_name"""):
            assigned.setdefault(r["course_id"], []).append(r)
    new = db.execute("SELECT * FROM courses WHERE id = ?", (request.args.get("moi", type=int),)).fetchone() if is_admin(user) else None
    year_list, year_now = school_years()
    f = dict(q=request.args.get("q", "").strip(), nam=request.args.get("nam", year_now if is_admin(user) else ""),
             ky=request.args.get("ky", current_term() if is_admin(user) else ""))
    stats = None
    if is_admin(user):
        # admin overview (like the reference demo): this term's courses, students in class, teachers, unassigned courses
        in_term = [c for c, _ in rows if c["school_year"] == year_now and c["term"] == current_term()]
        stats = dict(
            term_label=f"{current_term()} {year_now}", term_courses=len(in_term),
            prev_courses=sum(1 for c, _ in rows if c["school_year"] and c["school_year"] != year_now),
            students=db.execute("SELECT COUNT(DISTINCT student_id) FROM enrollments").fetchone()[0],
            new_students=db.execute("SELECT COUNT(*) FROM enrollments WHERE joined_at > ?", (now() - 7 * 86400,)).fetchone()[0],
            teachers=db.execute("SELECT COUNT(*) FROM users WHERE role = 'teacher' AND id != ?", (user["id"],)).fetchone()[0],
            busy=db.execute("SELECT COUNT(DISTINCT teacher_id) FROM course_teachers").fetchone()[0],
            unassigned=sum(1 for c, _ in rows if not assigned.get(c["id"])),
        )
        def keep(c):
            if f["q"] and f["q"].lower() not in f"{c['code']} {c['name']}".lower():
                return False
            if not c["school_year"]:
                return True  # older courses without a school year are always shown
            return (not f["nam"] or c["school_year"] == f["nam"]) and (not f["ky"] or c["term"] == f["ky"])
        rows = [(c, n) for c, n in rows if keep(c)]
    return render_template("courses.html", rows=rows, assigned=assigned, years=(year_list, year_now), terms=TERMS, new=new, f=f, stats=stats)


def current_term():
    """Kỳ 1: Aug–Dec, Kỳ 2: Jan–May, Kỳ phụ: Jun–Jul."""
    m = datetime.now().month
    return TERMS[0] if m >= 8 else TERMS[1] if m <= 5 else TERMS[2]


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
def err(e):
    msgs = {403: "Bạn không có quyền vào trang này.", 404: "Không tìm thấy nội dung.", 413: "Tệp quá lớn (tối đa 60 MB mỗi lần tải)."}
    return render_template("error.html", code=e.code, msg=msgs.get(e.code) or getattr(e, "description", "Có lỗi xảy ra.")), e.code
