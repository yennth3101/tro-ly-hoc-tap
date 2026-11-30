"""Documents: import (PDF/Word/PowerPoint/text), safe Markdown, filling Word/PowerPoint templates, exam export."""
import copy
import io
import re
from datetime import date

from markupsafe import Markup, escape

ALLOWED = {".txt": "txt", ".md": "md", ".markdown": "md", ".pdf": "pdf", ".docx": "docx", ".pptx": "pptx"}
PH = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")

# Placeholders the system fills from the lecture itself; anything else in a template is written by AI.
STANDARD_FIELDS = {
    "ten_bai": "Tên bài giảng", "hoc_phan": "Tên học phần", "ma_hoc_phan": "Mã học phần",
    "chuong": "Chương", "bai_hoc": "Bài học", "giang_vien": "Họ tên giảng viên", "truong": "Trường / Khoa",
    "ngay": "Ngày xuất", "thoi_luong": "Thời lượng (phút)", "doi_tuong": "Đối tượng người học",
    "muc_tieu": "Mục tiêu bài học", "tom_tat": "Tóm tắt nội dung", "noi_dung": "Nội dung bài giảng",
    "vi_du": "Ví dụ minh hoạ", "cau_hoi_on_tap": "Câu hỏi ôn tập",
}
BLOCK_FIELDS = {"muc_tieu", "tom_tat", "noi_dung", "vi_du", "cau_hoi_on_tap"}
SLIDE_FIELDS = {"slide_tieu_de", "slide_noi_dung", "slide_ghi_chu"}


# ---------------- import ----------------

def extract_text(filename, data: bytes) -> str:
    name = filename.lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        pages = [(p.extract_text() or "").strip() for p in reader.pages]
        return "\n\n".join(f"## Trang {i}\n\n{p}" for i, p in enumerate(pages, 1) if p)
    if name.endswith(".docx"):
        import docx
        d = docx.Document(io.BytesIO(data))
        out = []
        for p in d.paragraphs:
            t = p.text.strip()
            if not t:
                continue
            style = (p.style.name or "").lower()
            if style.startswith("heading") or style.startswith("title"):
                level = re.sub(r"\D", "", style) or "1"
                out.append("#" * min(int(level) + 1, 4) + " " + t)
            elif "list" in style:
                out.append("- " + t)
            else:
                out.append(t)
        for table in d.tables:
            for row in table.rows:
                out.append(" | ".join(c.text.strip() for c in row.cells))
        return "\n\n".join(out)
    if name.endswith(".pptx"):
        from pptx import Presentation
        prs = Presentation(io.BytesIO(data))
        out = []
        for i, slide in enumerate(prs.slides, 1):
            title = slide.shapes.title.text.strip() if slide.shapes.title is not None and slide.shapes.title.has_text_frame else ""
            out.append(f"## Slide {i}{': ' + title if title else ''}")
            for shape in slide.shapes:
                if shape == slide.shapes.title:
                    continue
                if shape.has_text_frame:
                    for para in shape.text_frame.paragraphs:
                        t = "".join(r.text for r in para.runs).strip()
                        if t:
                            out.append(("  " * para.level) + "- " + t)
                if getattr(shape, "has_table", False) and shape.has_table:
                    for row in shape.table.rows:
                        out.append(" | ".join(c.text.strip() for c in row.cells))
            if slide.has_notes_slide:
                notes = slide.notes_slide.notes_text_frame.text.strip()
                if notes:
                    out.append(f"Ghi chú: {notes}")
            out.append("")
        return "\n".join(out).strip()
    for enc in ("utf-8-sig", "utf-16", "cp1258", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


# ---------------- Markdown -> safe HTML ----------------

def _inline(s):
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(^|[^*])\*([^*\n]+)\*", r"\1<em>\2</em>", s)
    return s


def md_to_html(src) -> Markup:
    lines = str(escape(src or "")).split("\n")
    out, lst, code = [], None, False

    def close():
        nonlocal lst
        if lst:
            out.append(f"</{lst}>")
            lst = None

    for line in lines:
        if line.startswith("```"):
            close()
            out.append("</code></pre>" if code else "<pre><code>")
            code = not code
            continue
        if code:
            out.append(line + "\n")
            continue
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            close()
            lvl = min(len(m.group(1)) + 1, 5)
            out.append(f"<h{lvl}>{_inline(m.group(2))}</h{lvl}>")
            continue
        m = re.match(r"^\s*[-*•]\s+(.*)", line)
        if m:
            if lst != "ul":
                close(); out.append("<ul>"); lst = "ul"
            out.append(f"<li>{_inline(m.group(1))}</li>")
            continue
        m = re.match(r"^\s*\d+[.)]\s+(.*)", line)
        if m:
            if lst != "ol":
                close(); out.append("<ol>"); lst = "ol"
            out.append(f"<li>{_inline(m.group(1))}</li>")
            continue
        if not line.strip():
            close()
            continue
        close()
        out.append(f"<p>{_inline(line)}</p>")
    close()
    if code:
        out.append("</code></pre>")
    return Markup("".join(out))


def plain(s):
    return re.sub(r"[*`]", "", s or "")


def md_lines(text):
    """Yield (kind, level, text) for simple Markdown: kind in heading|bullet|number|para|code."""
    code = False
    for raw in (text or "").split("\n"):
        line = raw.rstrip()
        if line.startswith("```"):
            code = not code
            continue
        if code:
            yield "code", 0, line
            continue
        if not line.strip():
            continue
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            yield "heading", len(m.group(1)), plain(m.group(2))
            continue
        m = re.match(r"^(\s*)[-*•]\s+(.*)", line)
        if m:
            yield "bullet", len(m.group(1)) // 2, m.group(2)
            continue
        m = re.match(r"^(\s*)\d+[.)]\s+(.*)", line)
        if m:
            yield "number", len(m.group(1)) // 2, m.group(2)
            continue
        yield "para", 0, line


# ---------------- placeholders ----------------

def find_placeholders(kind, data: bytes):
    keys = []
    if kind == "docx":
        import docx
        d = docx.Document(io.BytesIO(data))
        for p in _docx_paragraphs(d):
            keys += PH.findall(p.text)
    else:
        from pptx import Presentation
        prs = Presentation(io.BytesIO(data))
        for slide in prs.slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    keys += PH.findall(shape.text_frame.text)
    return list(dict.fromkeys(keys))


# ---------------- Word ----------------

def _docx_paragraphs(d):
    def from_container(c):
        for p in c.paragraphs:
            yield p
        for t in getattr(c, "tables", []):
            for row in t.rows:
                for cell in row.cells:
                    yield from from_container(cell)
    yield from from_container(d)
    for s in d.sections:
        for part in (s.header, s.footer):
            yield from from_container(part)


def _style_or(d, name, fallback):
    try:
        d.styles[name]
        return name
    except KeyError:
        return fallback


def _add_runs(p, s):
    for part in re.split(r"(\*\*[^*]+\*\*)", s):
        if part.startswith("**") and part.endswith("**"):
            p.add_run(part[2:-2]).bold = True
        elif part:
            p.add_run(part.replace("`", ""))


def _insert_after(par, d, kind, level, text, base_style):
    from docx.shared import Pt
    from docx.text.paragraph import Paragraph
    from docx.oxml import OxmlElement
    new_p = OxmlElement("w:p")
    par._p.addnext(new_p)
    np_ = Paragraph(new_p, par._parent)
    if kind == "heading":
        np_.style = _style_or(d, f"Heading {min(level + 1, 4)}", base_style)
        _add_runs(np_, text)
    elif kind == "bullet":  # dash bullets, never round black dots
        np_.style = base_style
        np_.paragraph_format.left_indent = Pt(18 * (level + 1))
        np_.paragraph_format.first_line_indent = Pt(-12)
        _add_runs(np_, "- " + text)
    elif kind == "number":
        style = _style_or(d, "List Number", None)
        np_.style = style or base_style
        _add_runs(np_, text)
    elif kind == "code":
        np_.style = base_style
        r = np_.add_run(text)
        r.font.name = "Consolas"
    else:
        np_.style = base_style
        _add_runs(np_, text)
    return np_


def fill_docx(template_bytes, values: dict) -> bytes:
    """Replace {{key}} in a Word template. A paragraph holding only a block key becomes formatted paragraphs."""
    import docx
    d = docx.Document(io.BytesIO(template_bytes))
    for p in list(_docx_paragraphs(d)):
        text = p.text
        if "{{" not in text:
            continue
        only = PH.fullmatch(text.strip())
        if only and ("\n" in str(values.get(only.group(1), "")) or only.group(1) in BLOCK_FIELDS):
            value = str(values.get(only.group(1), ""))
            anchor = p
            for kind, level, t in md_lines(value):
                anchor = _insert_after(anchor, d, kind, level, t, p.style)
            p._p.getparent().remove(p._p)
            continue
        new = PH.sub(lambda m: plain(str(values.get(m.group(1), m.group(0)))).replace("\n", " "), text)
        if p.runs:
            p.runs[0].text = new
            for r in p.runs[1:]:
                r.text = ""
        else:
            p.add_run(new)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


# ---------------- PowerPoint ----------------

def _set_text(tf, value):
    """Write (possibly multi-line Markdown) value into a text frame keeping the first run's formatting."""
    first = tf.paragraphs[0]
    rpr = None
    if first.runs and first.runs[0]._r.find("{http://schemas.openxmlformats.org/drawingml/2006/main}rPr") is not None:
        rpr = copy.deepcopy(first.runs[0]._r.find("{http://schemas.openxmlformats.org/drawingml/2006/main}rPr"))
    items = [(k, lvl, plain(t)) for k, lvl, t in md_lines(value)] or [("para", 0, "")]
    for p in list(tf.paragraphs)[1:]:
        p._p.getparent().remove(p._p)
    for r in list(first.runs):
        r._r.getparent().remove(r._r)
    for i, (kind, level, text) in enumerate(items):
        para = first if i == 0 else tf.add_paragraph()
        para.level = min(level, 4)
        # no round bullet from the slide layout; list items are written with a dash instead
        A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
        ppr = para._p.get_or_add_pPr()
        for tag in ("buNone", "buChar", "buAutoNum", "buBlip"):
            for old in ppr.findall(A + tag):
                ppr.remove(old)
        bu = ppr.makeelement(A + "buNone", {})
        after = next((c for c in ppr if c.tag in (A + "tabLst", A + "defRPr", A + "extLst")), None)
        if after is not None:
            after.addprevious(bu)
        else:
            ppr.append(bu)
        run = para.add_run()
        run.text = ("- " + text) if kind == "bullet" else text
        if rpr is not None:
            run._r.insert(0, copy.deepcopy(rpr))
        if kind == "heading":
            run.font.bold = True


def _replace_in_slide(slide, values):
    for shape in slide.shapes:
        if not shape.has_text_frame:
            continue
        tf = shape.text_frame
        text = tf.text
        if "{{" not in text:
            continue
        only = PH.fullmatch(text.strip())
        if only:
            _set_text(tf, str(values.get(only.group(1), "")))
            continue
        for para in tf.paragraphs:
            t = "".join(r.text for r in para.runs)
            if "{{" in t and para.runs:
                para.runs[0].text = PH.sub(lambda m: plain(str(values.get(m.group(1), m.group(0)))).replace("\n", " "), t)
                for r in para.runs[1:]:
                    r.text = ""


def _duplicate_slide(prs, src):
    new = prs.slides.add_slide(src.slide_layout)
    for shp in list(new.shapes):
        shp._element.getparent().remove(shp._element)
    for shp in src.shapes:
        new.shapes._spTree.append(copy.deepcopy(shp._element))
    return new


def _move_slide(prs, slide, new_index):
    lst = prs.slides._sldIdLst
    el = None
    for i in list(lst):
        if prs.part.related_part(i.rId) is slide.part:
            el = i
            break
    lst.remove(el)
    lst.insert(new_index, el)


def _delete_slide(prs, slide):
    lst = prs.slides._sldIdLst
    for i in list(lst):
        if prs.part.related_part(i.rId) is slide.part:
            prs.part.drop_rel(i.rId)
            lst.remove(i)
            return


def fill_pptx(template_bytes, values: dict, slides: list) -> bytes:
    """Replace placeholders; expand AI slides through a prototype slide holding {{slide_tieu_de}}/{{slide_noi_dung}}."""
    from pptx import Presentation
    prs = Presentation(io.BytesIO(template_bytes))
    proto, proto_idx = None, None
    for i, s in enumerate(prs.slides):
        txt = " ".join(sh.text_frame.text for sh in s.shapes if sh.has_text_frame)
        if "slide_noi_dung" in txt or "slide_tieu_de" in txt:
            proto, proto_idx = s, i
            break
    for s in list(prs.slides):
        if s is not proto:
            _replace_in_slide(s, values)
    if proto is not None:
        for k, sd in enumerate(slides):
            new = _duplicate_slide(prs, proto)
            _replace_in_slide(new, {**values, "slide_tieu_de": sd["title"], "slide_noi_dung": "\n".join("- " + b for b in sd["bullets"]),
                                    "slide_ghi_chu": sd.get("notes", "")})
            if sd.get("notes"):
                new.notes_slide.notes_text_frame.text = sd["notes"]
            _move_slide(prs, new, proto_idx + 1 + k)
        _delete_slide(prs, proto)
    else:
        layout = _content_layout(prs)
        for sd in slides:
            s = prs.slides.add_slide(layout)
            if s.shapes.title is not None:
                s.shapes.title.text = sd["title"]
            body = next((p for p in s.placeholders if p.placeholder_format.idx != 0 and p.has_text_frame), None)
            if body is not None:
                _set_text(body.text_frame, "\n".join("- " + b for b in sd["bullets"]))
            if sd.get("notes"):
                s.notes_slide.notes_text_frame.text = sd["notes"]
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _content_layout(prs):
    for layout in prs.slide_layouts:
        idxs = [p.placeholder_format.idx for p in layout.placeholders]
        if 0 in idxs and 1 in idxs:
            return layout
    return prs.slide_layouts[min(1, len(prs.slide_layouts) - 1)]


# ---------------- built-in sample templates ----------------

def sample_docx() -> bytes:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, Cm
    d = docx.Document()
    for s in d.sections:
        s.top_margin = s.bottom_margin = Cm(2)
        s.left_margin, s.right_margin = Cm(3), Cm(2)
    d.styles["Normal"].font.name = "Times New Roman"
    d.styles["Normal"].font.size = Pt(13)

    def center(t, bold=True, size=None):
        p = d.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(t)
        r.bold = bold
        if size:
            r.font.size = Pt(size)
    center("{{truong}}", size=12)
    center("KẾ HOẠCH BÀI DẠY", size=16)
    center("{{ten_bai}}")
    t = d.add_table(rows=0, cols=2)
    t.style = "Table Grid"
    for k, v in [("Học phần", "{{ma_hoc_phan}} – {{hoc_phan}}"), ("Chương", "{{chuong}}"), ("Giảng viên", "{{giang_vien}}"),
                 ("Thời lượng", "{{thoi_luong}} phút"), ("Đối tượng", "{{doi_tuong}}")]:
        row = t.add_row().cells
        row[0].text, row[1].text = k, v
    for h, key in [("I. Mục tiêu", "muc_tieu"), ("II. Tóm tắt nội dung", "tom_tat"), ("III. Phương pháp và phương tiện dạy học", "phuong_phap_day_hoc"),
                   ("IV. Tiến trình dạy học", "noi_dung"), ("V. Ví dụ minh hoạ", "vi_du"), ("VI. Câu hỏi ôn tập", "cau_hoi_on_tap"),
                   ("VII. Rút kinh nghiệm", "rut_kinh_nghiem")]:
        d.add_heading(h, level=2)
        d.add_paragraph("{{" + key + "}}")
    p = d.add_paragraph("Ngày {{ngay}}")
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p = d.add_paragraph("GIẢNG VIÊN\n\n\n{{giang_vien}}")
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def sample_pptx() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = "{{ten_bai}}"
    s.placeholders[1].text = "{{hoc_phan}} · {{giang_vien}}"
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Mục tiêu bài học"
    s.placeholders[1].text = "{{muc_tieu}}"
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "{{slide_tieu_de}}"
    s.placeholders[1].text = "{{slide_noi_dung}}"
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Câu hỏi ôn tập"
    s.placeholders[1].text = "{{cau_hoi_on_tap}}"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


# ---------------- exam export ----------------

def exam_docx(exam, course, questions, school="", with_key=True) -> bytes:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt
    d = docx.Document()
    d.styles["Normal"].font.name = "Times New Roman"
    d.styles["Normal"].font.size = Pt(13)

    def center(t, bold=True, size=None):
        p = d.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(t)
        r.bold = bold
        if size:
            r.font.size = Pt(size)
    if school:
        center(school.upper(), size=12)
    center(exam["title"].upper(), size=15)
    center(f"Học phần: {course['code']} – {course['name']}", bold=False)
    center(f"Thời gian làm bài: {exam['time_limit']} phút" if exam["time_limit"] else "Không giới hạn thời gian", bold=False)
    d.add_paragraph("Họ tên: ..................................................  Mã sinh viên: ....................")
    L = "ABCD"
    for i, q in enumerate(questions, 1):
        p = d.add_paragraph()
        p.add_run(f"Câu {i}. ").bold = True
        p.add_run(q["stem"])
        for j, o in enumerate(q["options"]):
            d.add_paragraph(f"    {L[j]}. {o}")
    if with_key:
        d.add_page_break()
        center("ĐÁP ÁN VÀ GIẢI THÍCH", size=14)
        t = d.add_table(rows=1, cols=4)
        t.style = "Table Grid"
        for c, h in zip(t.rows[0].cells, ["Câu", "Đáp án", "Mức độ / Chủ đề", "Giải thích"]):
            c.text = h
        for i, q in enumerate(questions, 1):
            r = t.add_row().cells
            r[0].text, r[1].text = str(i), L[q["answer"]]
            r[2].text = f"{q['level']} · {q['topic']}"
            r[3].text = q.get("explanation") or ""
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def qbank_docx(course, groups, levels, with_key=True, scope="", school="") -> bytes:
    """Question bank as Word. groups: [(chapter title, [question dict with 'label'])]."""
    import docx
    from datetime import datetime
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor
    d = docx.Document()
    d.styles["Normal"].font.name = "Times New Roman"
    d.styles["Normal"].font.size = Pt(13)
    for sec in d.sections:
        sec.left_margin = sec.right_margin = Pt(56)

    def center(t, bold=True, size=None):
        p = d.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(t)
        r.bold = bold
        if size:
            r.font.size = Pt(size)
    total = sum(len(qs) for _, qs in groups)
    if school:
        center(school.upper(), size=12)
    center("NGÂN HÀNG CÂU HỎI TRẮC NGHIỆM" + (" (KÈM ĐÁP ÁN)" if with_key else ""), size=15)
    center(f"Học phần: {course['code']} – {course['name']}", bold=False)
    center(f"{total} câu hỏi{(' · ' + scope) if scope else ''} · Xuất ngày {datetime.now():%d/%m/%Y}", bold=False, size=11)

    # summary: chapter x level
    t = d.add_table(rows=1, cols=len(levels) + 2)
    t.style = "Table Grid"
    for cell, h in zip(t.rows[0].cells, ["Chương", *levels, "Tổng"]):
        cell.text = h
        cell.paragraphs[0].runs[0].bold = True
    for title, qs in groups:
        r = t.add_row().cells
        r[0].text = title
        for i, lv in enumerate(levels):
            r[i + 1].text = str(sum(1 for q in qs if q["level"] == lv))
        r[-1].text = str(len(qs))
    r = t.add_row().cells
    r[0].text = "Tổng"
    for i, lv in enumerate(levels):
        r[i + 1].text = str(sum(1 for _, qs in groups for q in qs if q["level"] == lv))
    r[-1].text = str(total)
    for cell in r:
        cell.paragraphs[0].runs[0].bold = True

    L = "ABCD"
    for title, qs in groups:
        h = d.add_paragraph()
        h.paragraph_format.space_before = Pt(14)
        run = h.add_run(title.upper())
        run.bold = True
        run.font.size = Pt(14)
        for q in qs:
            p = d.add_paragraph()
            p.paragraph_format.space_before = Pt(8)
            p.paragraph_format.keep_with_next = True
            p.add_run(f"Câu {q['label']} ").bold = True
            meta = p.add_run(f"[{q['level']}{(' · ' + q['topic']) if q.get('topic') else ''}] ")
            meta.italic = True
            meta.font.size = Pt(11)
            p.add_run(q["stem"])
            for j, o in enumerate(q["options"]):
                op = d.add_paragraph()
                op.paragraph_format.left_indent = Pt(24)
                op.paragraph_format.space_after = Pt(0)
                right = with_key and j == q["answer"]
                rr = op.add_run(f"{L[j]}. {o}" + ("  ✓" if right else ""))
                if right:
                    rr.bold = True
                    rr.font.color.rgb = RGBColor(0x15, 0x80, 0x3D)
            if with_key:
                k = d.add_paragraph()
                k.paragraph_format.left_indent = Pt(24)
                k.add_run(f"Đáp án: {L[q['answer']]}. ").bold = True
                if q.get("explanation"):
                    k.add_run(q["explanation"])
                errs = [(L[j], e) for j, e in enumerate(q.get("errors") or []) if e and j != q["answer"]]
                if errs:
                    e = d.add_paragraph()
                    e.paragraph_format.left_indent = Pt(24)
                    er = e.add_run("Phương án nhiễu: " + "; ".join(f"{a} – {x}" for a, x in errs))
                    er.italic = True
                    er.font.size = Pt(11)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


# ---------------- sample-based templates (a real lesson plan / slide deck without {{placeholders}}) ----------------

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_NUMBERED = re.compile(r"^\s*(?:[IVXLC]+|[A-ZĐ]|\d+(?:\.\d+)*|[a-zđ])\s*[.)]\s+\S")


def _is_heading(p):
    text = p.text.strip()
    if not text or len(text) > 140:
        return False
    style = (p.style.name if p.style is not None else "") or ""
    if style.lower().startswith(("heading", "title", "tiêu đề")):
        return True
    runs = [r for r in p.runs if r.text.strip()]
    style_bold = bool(p.style is not None and p.style.font.bold)
    bold = bool(runs) and all(r.bold or (r.bold is None and style_bold) for r in runs)
    if bold and len(text) <= 120:
        return True
    return bool(_NUMBERED.match(text)) and len(text) <= 90 and text.isupper()


def _table_rows(t):
    rows = []
    for row in t.rows:
        cells, seen = [], set()
        for c in row.cells:
            if id(c._tc) in seen:
                continue
            seen.add(id(c._tc))
            cells.append(c.text.strip())
        rows.append(cells)
    return rows


def _docx_blocks(d):
    """Body blocks in order: ('p', Paragraph) or ('t', Table)."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    for el in d.element.body.iterchildren():
        if el.tag == _W + "p":
            yield "p", Paragraph(el, d)
        elif el.tag == _W + "tbl":
            yield "t", Table(el, d)


def docx_sections(d):
    """Split a sample lesson plan into sections: [{heading: Paragraph|None, paras: [...], tables: [...]}]."""
    secs = [{"heading": None, "paras": [], "tables": []}]
    for kind, b in _docx_blocks(d):
        if kind == "p" and _is_heading(b):
            secs.append({"heading": b, "paras": [], "tables": []})
        elif kind == "p":
            secs[-1]["paras"].append(b)
        else:
            secs[-1]["tables"].append(b)
    if secs[0]["heading"] is None and not any(p.text.strip() for p in secs[0]["paras"]) and not secs[0]["tables"]:
        secs = secs[1:]
    return secs


def sample_outline_docx(data: bytes):
    """Describe a sample lesson plan for the AI: list of sections with the sample text (truncated)."""
    import docx
    d = docx.Document(io.BytesIO(data))
    out = []
    for i, s in enumerate(docx_sections(d)):
        body = "\n".join(p.text for p in s["paras"] if p.text.strip())
        tables = [_table_rows(t) for t in s["tables"]]
        out.append({"i": i, "heading": s["heading"].text.strip() if s["heading"] is not None else "",
                    "sample": body[:700], "tables": [{"cols": max((len(r) for r in rows), default=0), "rows": rows[:6]} for rows in tables]})
    return out


def outline_text(outline):
    parts = []
    for s in outline:
        parts.append(f'[Mục {s["i"]}] Tiêu đề trong mẫu: "{s["heading"] or "(phần mở đầu, không có tiêu đề)"}"')
        if s["sample"]:
            parts.append("Nội dung mẫu:\n" + s["sample"])
        for k, t in enumerate(s["tables"]):
            parts.append(f"Bảng {k} ({t['cols']} cột), các hàng mẫu:\n" + "\n".join(" | ".join(c[:120] for c in r) for r in t["rows"]))
    return "\n\n".join(parts)


def _clone_ppr_para(src_p, after_el):
    """New empty paragraph right after `after_el`, with the paragraph properties (minus numbering) of src_p."""
    from docx.oxml import OxmlElement
    new = OxmlElement("w:p")
    if src_p is not None and src_p._p.pPr is not None:
        ppr = copy.deepcopy(src_p._p.pPr)
        for tag in ("numPr", "rPr"):
            for el in ppr.findall(_W + tag):
                ppr.remove(el)
        new.append(ppr)
    after_el.addnext(new)
    return new


def _base_rpr(src_p):
    if src_p is None:
        return None
    for r in src_p.runs:
        if r.text.strip() and r._r.rPr is not None:
            rpr = copy.deepcopy(r._r.rPr)
            for tag in ("b", "bCs", "i", "iCs", "u"):
                for el in rpr.findall(_W + tag):
                    rpr.remove(el)
            return rpr
    return None


def _md_keep_numbers(md):
    """Like md_lines, but numbered items keep their own numbering text ("1.", "a)") as written."""
    code = False
    for raw in (md or "").split("\n"):
        line = raw.rstrip()
        if line.startswith("```"):
            code = not code
            continue
        if code:
            yield "code", 0, line
            continue
        if not line.strip():
            continue
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            yield "heading", 0, plain(m.group(2))
            continue
        m = re.match(r"^(\s*)[-*•]\s+(.*)", line)
        if m:
            yield "bullet", len(m.group(1)) // 2, m.group(2)
            continue
        indent = len(line) - len(line.lstrip())
        yield "para", indent // 2, line.strip()


def _write_md(after_el, parent, src_p, md, rpr):
    """Insert Markdown lines as paragraphs after `after_el`, formatted like src_p. Returns the last element."""
    from docx.text.paragraph import Paragraph
    for kind, level, text in _md_keep_numbers(md):
        el = _clone_ppr_para(src_p, after_el)
        p = Paragraph(el, parent)
        prefix = ("    " * level) + ("- " if kind == "bullet" else "")
        for seg in re.split(r"(\*\*[^*]+\*\*)", prefix + text):
            if not seg:
                continue
            bold = seg.startswith("**") and seg.endswith("**") and len(seg) > 4
            run = p.add_run(seg[2:-2] if bold else seg.replace("`", ""))
            if rpr is not None:
                run._r.insert(0, copy.deepcopy(rpr))
            if bold or kind == "heading":
                run.bold = True
            if kind == "code":
                run.font.name = "Consolas"
        after_el = el
    return after_el


def _set_heading_text(p, text):
    if p.text.strip() == text.strip():
        return
    runs = [r for r in p.runs if r.text]
    if not runs:
        p.add_run(text)
        return
    runs[0].text = text
    for r in runs[1:]:
        r.text = ""


def _set_cell(cell, md):
    paras = cell.paragraphs
    src = next((p for p in paras if p.text.strip()), paras[0])
    rpr = _base_rpr(src)
    first = paras[0]
    for p in paras[1:]:
        p._p.getparent().remove(p._p)
    for r in list(first.runs):
        r._r.getparent().remove(r._r)
    lines = list(_md_keep_numbers(md)) or [("para", 0, "")]
    k0, _, t0 = lines[0]
    run = first.add_run(("- " if k0 == "bullet" else "") + plain(t0))
    if rpr is not None:
        run._r.insert(0, copy.deepcopy(rpr))
    if len(lines) > 1:
        rest = "\n".join(("- " if k == "bullet" else "") + t for k, _, t in lines[1:])
        _write_md(first._p, cell, src, rest, rpr)


def _fill_table(t, rows, keep_header=True):
    """Replace data rows of a sample table with `rows` (list of lists of cell text), cloning the sample row format."""
    from docx.table import _Row
    trs = list(t._tbl.tr_lst)
    if not trs or not rows:
        return
    head = 1 if keep_header and len(trs) > 1 else 0
    proto = copy.deepcopy(trs[head] if len(trs) > head else trs[-1])
    for tr in trs[head:]:
        t._tbl.remove(tr)
    for data in rows:
        tr = copy.deepcopy(proto)
        t._tbl.append(tr)
        row = _Row(tr, t)
        cells, seen = [], set()
        for c in row.cells:
            if id(c._tc) not in seen:
                seen.add(id(c._tc))
                cells.append(c)
        for c, val in zip(cells, list(data) + [""] * len(cells)):
            _set_cell(c, val)


def fill_docx_sample(template_bytes, sections_out) -> bytes:
    """sections_out: [{i, heading, content, remove, tables: [{keep, header_kept, rows}]}] produced by the AI from sample_outline_docx."""
    import docx
    from docx.oxml import OxmlElement
    d = docx.Document(io.BytesIO(template_bytes))
    secs = docx_sections(d)
    by_i = {s["i"]: s for s in sections_out}
    for i, s in enumerate(secs):
        o = by_i.get(i)
        if o is None:
            continue
        if o.get("remove"):
            for p in ([s["heading"]] if s["heading"] is not None else []) + s["paras"]:
                p._p.getparent().remove(p._p)
            for t in s["tables"]:
                t._tbl.getparent().remove(t._tbl)
            continue
        if s["heading"] is not None and o.get("heading", "").strip():
            _set_heading_text(s["heading"], plain(o["heading"]))
        src = next((p for p in s["paras"] if p.text.strip()), None)
        rpr = _base_rpr(src)
        old = list(s["paras"])
        if o.get("content", "").strip():
            if s["heading"] is not None:
                _write_md(s["heading"]._p, d, src, o["content"], rpr)
            else:
                first = old[0]._p if old else (s["tables"][0]._tbl if s["tables"] else None)
                if first is not None:
                    tmp = OxmlElement("w:p")
                    first.addprevious(tmp)
                    _write_md(tmp, d, src, o["content"], rpr)
                    tmp.getparent().remove(tmp)
        for p in old:
            if p._p.getparent() is not None:
                p._p.getparent().remove(p._p)
        for t, to in zip(s["tables"], o.get("tables", [])):
            if not to.get("keep") and to.get("rows"):
                _fill_table(t, to["rows"], keep_header=to.get("header_kept", True))
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


# ---- PowerPoint sample decks ----

def _text_shapes(slide):
    return [sh for sh in slide.shapes if sh.has_text_frame and sh.text_frame.text.strip()]


def sample_outline_pptx(data: bytes):
    from pptx import Presentation
    prs = Presentation(io.BytesIO(data))
    return [{"i": i, "texts": [sh.text_frame.text.strip()[:300] for sh in _text_shapes(s)]} for i, s in enumerate(prs.slides)]


def _title_body(slide):
    shapes = [sh for sh in slide.shapes if sh.has_text_frame]
    title = slide.shapes.title
    if title is None:
        filled = [sh for sh in shapes if sh.text_frame.text.strip()] or shapes
        title = min(filled, key=lambda sh: (sh.top or 0, -(sh.width or 0))) if filled else None
    tid = title.shape_id if title is not None else None
    others = [sh for sh in shapes if sh.shape_id != tid]
    body = max(others, key=lambda sh: (sh.width or 0) * (sh.height or 0)) if others else None
    return title, body


def _copy_slide(prs, src):
    """Duplicate a slide including its pictures (relationships are re-created on the new slide)."""
    new = prs.slides.add_slide(src.slide_layout)
    for shp in list(new.shapes):
        shp._element.getparent().remove(shp._element)
    R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    for shp in src.shapes:
        el = copy.deepcopy(shp._element)
        for node in el.iter():
            for attr in (R + "embed", R + "link", R + "id"):
                rid = node.get(attr)
                if rid and rid in src.part.rels:
                    rel = src.part.rels[rid]
                    if rel.is_external:
                        node.set(attr, new.part.rels.get_or_add_ext_rel(rel.reltype, rel.target_ref))
                    else:
                        node.set(attr, new.part.relate_to(rel.target_part, rel.reltype))
        new.shapes._spTree.append(el)
    bg = src._element.cSld.bg
    if bg is not None:
        new._element.cSld.insert(0, copy.deepcopy(bg))
    return new


def fill_pptx_sample(template_bytes, cover: dict, slides: list) -> bytes:
    """Keep the sample deck's design: slide 1 becomes the cover, slide 2 is the prototype for every content slide,
    the last sample slide (if the deck has 3+ slides) is kept unchanged as the closing slide. Other sample slides are removed."""
    from pptx import Presentation
    prs = Presentation(io.BytesIO(template_bytes))
    orig = list(prs.slides)
    if not orig:
        return fill_pptx(template_bytes, {}, slides)
    t, b = _title_body(orig[0])
    if t is not None:
        _set_text(t.text_frame, cover.get("title", ""))
    if b is not None:
        _set_text(b.text_frame, cover.get("subtitle", ""))
    proto = orig[1] if len(orig) > 1 else None
    last = orig[-1] if len(orig) > 2 else None
    for pos, sd in enumerate(slides, start=1):
        s = _copy_slide(prs, proto) if proto is not None else prs.slides.add_slide(_content_layout(prs))
        t, b = _title_body(s)
        if t is not None:
            _set_text(t.text_frame, sd["title"])
        if b is not None:
            _set_text(b.text_frame, "\n".join("- " + x for x in sd["bullets"]))
        if sd.get("notes"):
            s.notes_slide.notes_text_frame.text = sd["notes"]
        _move_slide(prs, s, pos)
    for s in orig[1:]:
        if s is not last:
            _delete_slide(prs, s)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()
