"""SQLite storage: schema, connection helper and the AI knowledge base (chunk index)."""
import json
import os
import re
import sqlite3
import time

from flask import g, current_app

SCHEMA_VERSION = 2

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('teacher', 'student')),
    student_code TEXT,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY,
    teacher_id INTEGER NOT NULL REFERENCES users(id),
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    join_code TEXT UNIQUE NOT NULL,
    description TEXT DEFAULT '',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS course_teachers (
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    teacher_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    assigned_at REAL NOT NULL,
    PRIMARY KEY (course_id, teacher_id)
);

CREATE TABLE IF NOT EXISTS enrollments (
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    joined_at REAL NOT NULL,
    PRIMARY KEY (course_id, student_id)
);

-- Học phần > Chương > Bài học
CREATE TABLE IF NOT EXISTS chapters (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lessons (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    chapter_id INTEGER NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    chapter_id INTEGER REFERENCES chapters(id) ON DELETE SET NULL,
    lesson_id INTEGER REFERENCES lessons(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'text',      -- pdf | docx | pptx | txt | md | text
    content TEXT NOT NULL,
    file_path TEXT,                          -- stored original, relative to instance/uploads
    file_name TEXT,
    published INTEGER NOT NULL DEFAULT 1,    -- sinh viên được xem
    in_kb INTEGER NOT NULL DEFAULT 1,        -- đã đưa vào kho tri thức của AI
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    text TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, content='chunks', content_rowid='id', tokenize='unicode61');
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;

CREATE TABLE IF NOT EXISTS lectures (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    chapter_id INTEGER REFERENCES chapters(id) ON DELETE SET NULL,
    lesson_id INTEGER REFERENCES lessons(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    minutes INTEGER DEFAULT 90,
    audience TEXT DEFAULT '',
    source_ids TEXT DEFAULT '[]',            -- JSON list of material ids
    objectives TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    content TEXT DEFAULT '',
    examples TEXT DEFAULT '',
    review TEXT DEFAULT '',
    reviewed INTEGER NOT NULL DEFAULT 0,     -- giảng viên đã rà soát nội dung AI
    published INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS templates (
    id INTEGER PRIMARY KEY,
    teacher_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('docx', 'pptx')),
    file_path TEXT NOT NULL,
    placeholders TEXT DEFAULT '[]',
    instructions TEXT DEFAULT '',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    chapter_id INTEGER REFERENCES chapters(id) ON DELETE SET NULL,
    lesson_id INTEGER REFERENCES lessons(id) ON DELETE SET NULL,
    material_id INTEGER REFERENCES materials(id) ON DELETE SET NULL,
    topic TEXT DEFAULT '',                   -- chủ đề
    component TEXT DEFAULT '',               -- thành phần kiến thức / kỹ năng được đo
    skill_type TEXT DEFAULT 'Kiến thức',     -- Kiến thức | Kỹ năng
    level TEXT DEFAULT 'Thông hiểu',         -- mức độ nhận thức
    stem TEXT NOT NULL,
    options TEXT NOT NULL,                   -- JSON [4 strings]
    answer INTEGER NOT NULL CHECK (answer BETWEEN 0 AND 3),
    explanation TEXT DEFAULT '',
    option_errors TEXT DEFAULT '[]',         -- JSON [4]: lỗi/quan niệm sai ứng với mỗi phương án nhiễu
    status TEXT NOT NULL DEFAULT 'approved' CHECK (status IN ('pending', 'approved')),
    source TEXT NOT NULL DEFAULT 'manual',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS exams (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    spec TEXT DEFAULT '{}',                  -- JSON: chương, ma trận mức độ…
    question_ids TEXT NOT NULL,              -- JSON list
    time_limit INTEGER DEFAULT 0,            -- phút, 0 = không giới hạn
    max_attempts INTEGER DEFAULT 1,          -- 0 = không giới hạn
    opens_at REAL,
    closes_at REAL,
    show_answers INTEGER NOT NULL DEFAULT 1,
    published INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    exam_id INTEGER REFERENCES exams(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    score INTEGER,
    total INTEGER NOT NULL,
    started_at REAL NOT NULL,
    deadline_at REAL,
    submitted_at REAL
);

CREATE TABLE IF NOT EXISTS attempt_answers (
    id INTEGER PRIMARY KEY,
    attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
    question_id INTEGER REFERENCES questions(id) ON DELETE SET NULL,
    position INTEGER NOT NULL,
    stem TEXT NOT NULL,
    options TEXT NOT NULL,                   -- JSON, shuffled snapshot
    answer INTEGER NOT NULL,                 -- index in the shuffled options
    errors TEXT DEFAULT '[]',                -- JSON, shuffled with options
    chapter_id INTEGER,
    topic TEXT DEFAULT '',
    component TEXT DEFAULT '',
    skill_type TEXT DEFAULT '',
    level TEXT DEFAULT '',
    chosen INTEGER,
    correct INTEGER,
    feedback TEXT
);

CREATE TABLE IF NOT EXISTS progress (
    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    completed_at REAL NOT NULL,
    PRIMARY KEY (student_id, material_id)
);

CREATE TABLE IF NOT EXISTS lecture_progress (
    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lecture_id INTEGER NOT NULL REFERENCES lectures(id) ON DELETE CASCADE,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    completed_at REAL NOT NULL,
    PRIMARY KEY (student_id, lecture_id)
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    mode TEXT NOT NULL,                      -- ask | explain | example | exercise | check
    thread TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    sources TEXT DEFAULT '',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS analyses (
    id INTEGER PRIMARY KEY,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    scope TEXT DEFAULT '',
    content TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_chunks_material ON chunks(material_id);
CREATE INDEX IF NOT EXISTS ix_materials_course ON materials(course_id, chapter_id, lesson_id);
CREATE INDEX IF NOT EXISTS ix_questions_course ON questions(course_id, chapter_id, status);
CREATE INDEX IF NOT EXISTS ix_attempts_course ON attempts(course_id, student_id);
CREATE INDEX IF NOT EXISTS ix_answers_attempt ON attempt_answers(attempt_id);
CREATE INDEX IF NOT EXISTS ix_chat ON chat_messages(course_id, student_id, mode, thread);
"""


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    con = sqlite3.connect(path)
    old = con.execute("SELECT name FROM sqlite_master WHERE name = 'materials'").fetchone()
    has_meta = con.execute("SELECT name FROM sqlite_master WHERE name = 'meta'").fetchone()
    if old and not has_meta:
        con.close()
        raise SystemExit(
            f"Cơ sở dữ liệu {path} được tạo bởi phiên bản cũ và không tương thích.\n"
            "Hãy đổi tên hoặc xoá tệp đó rồi chạy lại (dữ liệu thử nghiệm cũ sẽ không được giữ)."
        )
    con.executescript(SCHEMA)
    # additive migrations for databases created by earlier builds of this version
    cols = {r[1] for r in con.execute("PRAGMA table_info(exams)")}
    if "randomize" not in cols:  # 1 = each student draws their own question set from the bank
        con.execute("ALTER TABLE exams ADD COLUMN randomize INTEGER NOT NULL DEFAULT 1")
    cols = {r[1] for r in con.execute("PRAGMA table_info(templates)")}
    if "is_default" not in cols:  # 1 = the teacher's lesson-plan / slide sample used when drafting with AI
        con.execute("ALTER TABLE templates ADD COLUMN is_default INTEGER NOT NULL DEFAULT 0")
    cols = {r[1] for r in con.execute("PRAGMA table_info(exams)")}
    if "shuffle_q" not in cols:  # 1 = shuffle question order / answer order per student
        con.execute("ALTER TABLE exams ADD COLUMN shuffle_q INTEGER NOT NULL DEFAULT 1")
        con.execute("ALTER TABLE exams ADD COLUMN shuffle_opts INTEGER NOT NULL DEFAULT 1")
    cols = {r[1] for r in con.execute("PRAGMA table_info(lectures)")}
    if "reviewed_sections" not in cols:  # JSON list of section keys the teacher has reviewed
        con.execute("ALTER TABLE lectures ADD COLUMN reviewed_sections TEXT NOT NULL DEFAULT '[]'")
        con.execute("""UPDATE lectures SET reviewed_sections = '["objectives","summary","content","examples","review"]' WHERE reviewed = 1""")
    cols = {r[1] for r in con.execute("PRAGMA table_info(users)")}
    if "gender" not in cols:  # 'nam' | 'nu' | '' (used to greet teachers as thầy / cô)
        con.execute("ALTER TABLE users ADD COLUMN gender TEXT NOT NULL DEFAULT ''")
    if "class_name" not in cols:  # administrative class of a student, e.g. "K47A Kế toán"
        con.execute("ALTER TABLE users ADD COLUMN class_name TEXT NOT NULL DEFAULT ''")
    cols = {r[1] for r in con.execute("PRAGMA table_info(courses)")}
    if "school_year" not in cols:
        con.execute("ALTER TABLE courses ADD COLUMN school_year TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE courses ADD COLUMN term TEXT NOT NULL DEFAULT ''")
    # courses created by a non-admin teacher (before admin-managed assignment existed) stay assigned to that teacher
    admin = con.execute("SELECT MIN(id) FROM users WHERE role = 'teacher'").fetchone()[0]
    con.execute("""INSERT OR IGNORE INTO course_teachers (course_id, teacher_id, assigned_at)
                   SELECT id, teacher_id, created_at FROM courses WHERE teacher_id != ?""", (admin or 0,))
    con.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    con.commit()
    con.close()


def now():
    return time.time()


def jload(s, default=None):
    try:
        return json.loads(s) if s else (default if default is not None else [])
    except (TypeError, ValueError):
        return default if default is not None else []


def jdump(v):
    return json.dumps(v, ensure_ascii=False)


# ---------- knowledge base ----------

def split_chunks(text, size=1100):
    """Split by paragraphs, keeping each chunk under ~size chars."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        while len(p) > size:
            cut = p.rfind(" ", 0, size)
            cut = cut if cut > size // 2 else size
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(p[:cut].strip())
            p = p[cut:].strip()
        if cur and len(cur) + len(p) + 2 > size:
            chunks.append(cur)
            cur = p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        chunks.append(cur)
    return chunks


def sync_kb(db, material_id):
    """(Re)build the chunk index for one material according to its in_kb flag."""
    db.execute("DELETE FROM chunks WHERE material_id = ?", (material_id,))
    m = db.execute("SELECT content, in_kb FROM materials WHERE id = ?", (material_id,)).fetchone()
    if m and m["in_kb"]:
        for i, c in enumerate(split_chunks(m["content"])):
            db.execute("INSERT INTO chunks (material_id, idx, text) VALUES (?, ?, ?)", (material_id, i, c))


_word = re.compile(r"\w{2,}", re.UNICODE)


def search_chunks(db, course_id, query, material_ids=None, chapter_id=None, limit=8, published_only=True):
    """BM25 search over the course knowledge base. Returns rows with id, idx, text, title."""
    words = list(dict.fromkeys(w.lower() for w in _word.findall(query or "")))[:30]
    where = "m.course_id = ? AND m.in_kb = 1" + (" AND m.published = 1" if published_only else "")
    args = [course_id]
    if material_ids:
        where += f" AND m.id IN ({','.join('?' * len(material_ids))})"
        args += list(material_ids)
    if chapter_id:
        where += " AND m.chapter_id = ?"
        args.append(chapter_id)
    rows = []
    if words:
        fts_q = " OR ".join('"' + w.replace('"', "") + '"' for w in words)
        try:
            rows = db.execute(
                f"""SELECT c.id, c.idx, c.text, m.title, m.id AS material_id, bm25(chunks_fts) AS score
                    FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid
                    JOIN materials m ON m.id = c.material_id
                    WHERE chunks_fts MATCH ? AND {where}
                    ORDER BY score LIMIT ?""",
                [fts_q, *args, limit],
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
    if len(rows) < 3:
        seen = {r["id"] for r in rows}
        extra = db.execute(
            f"""SELECT c.id, c.idx, c.text, m.title, m.id AS material_id, 0 AS score
                FROM chunks c JOIN materials m ON m.id = c.material_id
                WHERE {where} ORDER BY m.id, c.idx LIMIT ?""",
            [*args, limit],
        ).fetchall()
        rows = list(rows) + [r for r in extra if r["id"] not in seen][: max(0, limit - len(rows))]
    return rows


def kb_text(db, material_ids):
    """Full text of knowledge-base materials, for drafting tasks that need the whole source."""
    if not material_ids:
        return []
    q = f"SELECT id, title, content FROM materials WHERE in_kb = 1 AND id IN ({','.join('?' * len(material_ids))}) ORDER BY id"
    return db.execute(q, list(material_ids)).fetchall()
