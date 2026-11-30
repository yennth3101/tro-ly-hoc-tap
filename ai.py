"""Claude integration: prompts, streaming, structured outputs."""
import json
import os

import anthropic

# Teacher work (lectures, lesson plans, question bank, error analysis) needs quality: Sonnet.
# Student traffic (tutor chat, feedback on attempts, study advice) is frequent and light: Haiku.
MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")
STUDENT_MODEL = os.environ.get("CLAUDE_STUDENT_MODEL", "claude-haiku-5-5")
FALLBACK_BETA = "server-side-fallback-2026-07-01"
LEVELS = ["Nhận biết", "Thông hiểu", "Vận dụng", "Vận dụng cao"]

_client = None


def client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
    return _client


def available():
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def friendly_error(e):
    if isinstance(e, anthropic.AuthenticationError):
        return "Khoá API Claude không hợp lệ. Kiểm tra ANTHROPIC_API_KEY trong tệp .env."
    if isinstance(e, anthropic.PermissionDeniedError):
        return "Khoá API không có quyền dùng mô hình này."
    if isinstance(e, anthropic.RateLimitError):
        return "AI đang quá tải hoặc đã hết hạn mức. Vui lòng thử lại sau ít phút."
    if isinstance(e, anthropic.BadRequestError):
        if "usage limits" in str(e.message).lower() or "credit balance" in str(e.message).lower():
            return ("Tài khoản Claude API đã hết hạn mức chi tiêu hoặc hết tín dụng. "
                    "Quản trị viên vào console.anthropic.com (Settings › Limits / Billing) để tăng giới hạn hoặc nạp thêm; "
                    "nếu không, AI sẽ dùng lại được khi sang tháng mới.")
        return f"Yêu cầu gửi AI không hợp lệ: {e.message}"
    if isinstance(e, anthropic.APIStatusError):
        return "Máy chủ AI đang lỗi, thử lại sau." if e.status_code >= 500 else f"Lỗi AI: {e.message}"
    if isinstance(e, anthropic.APIConnectionError):
        return "Không kết nối được tới máy chủ AI. Kiểm tra mạng Internet của máy chủ."
    if isinstance(e, ValueError):
        return f"AI trả kết quả không hợp lệ: {e}"
    return f"Lỗi AI: {e}"


def _params(effort, fmt=None, model=None):
    model = model or MODEL
    oc = {"effort": effort}
    if fmt:
        oc["format"] = {"type": "json_schema", "schema": fmt}
    p = dict(model=model, output_config=oc)
    if model == "claude-sonnet-5-5":
        # if Sonnet 5.5 declines a request, retry on the previous Sonnet (never an Opus model)
        p.update(betas=[FALLBACK_BETA], fallbacks=[{"model": "claude-sonnet-5"}])
    return p


_VI_CHARS = set("ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ")


def detect_lang(text):
    """'en' when the text is clearly English (almost no Vietnamese letters), otherwise 'vi'."""
    sample = (text or "")[:200000].lower()
    letters = sum(1 for ch in sample if ch.isalpha())
    if letters < 300:
        return "vi"
    vi = sum(1 for ch in sample if ch in _VI_CHARS)
    return "en" if vi / letters < 0.01 else "vi"


def lang_note(text, questions=False):
    """Extra instruction appended to drafting prompts when the sources are in English."""
    if detect_lang(text) != "en":
        return ""
    if questions:
        return ("\n\nNGÔN NGỮ: Tài liệu nguồn viết bằng tiếng Anh. Viết \"stem\", \"options\" và \"explanation\" bằng tiếng Anh (English); "
                "giữ \"option_errors\", \"topic\", \"component\" bằng tiếng Việt để giảng viên theo dõi lỗi; \"skill_type\" và \"level\" giữ đúng giá trị cho phép.")
    return ("\n\nNGÔN NGỮ: Tài liệu nguồn viết bằng tiếng Anh, vì vậy viết TOÀN BỘ nội dung đầu ra bằng tiếng Anh (English) — "
            "tiêu đề, gạch đầu dòng, bảng, lời giảng — giữ nguyên thuật ngữ chuyên ngành tiếng Anh như trong tài liệu.")


def user_with_sources(sources_text, instruction, questions=False):
    """The first block (source documents) is cached, so several drafting calls on the same sources reuse it.
    The output language follows the sources: English documents produce English drafts."""
    return [{"role": "user", "content": [
        {"type": "text", "text": sources_text, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": instruction + lang_note(sources_text, questions)},
    ]}]


def stream_text(system, messages, effort="medium", max_tokens=32000, model=None):
    with client().beta.messages.stream(system=system, messages=messages, max_tokens=max_tokens, **_params(effort, model=model)) as stream:
        for text in stream.text_stream:
            yield text
        final = stream.get_final_message()
        if final.stop_reason == "refusal":
            yield "\n\n*(AI từ chối trả lời yêu cầu này.)*"
        elif final.stop_reason == "max_tokens":
            yield "\n\n*(Nội dung bị cắt do quá dài.)*"


def complete_json(system, messages, schema, effort="medium", max_tokens=32000):
    if isinstance(messages, str):
        messages = [{"role": "user", "content": messages}]
    with client().beta.messages.stream(system=system, messages=messages, max_tokens=max_tokens, **_params(effort, schema)) as stream:
        final = stream.get_final_message()
    if final.stop_reason == "refusal":
        raise ValueError("AI từ chối yêu cầu này.")
    if final.stop_reason == "max_tokens":
        raise ValueError("kết quả quá dài, hãy giảm số lượng yêu cầu.")
    return json.loads(next((b.text for b in final.content if b.type == "text"), "{}"))


def json_with_heartbeat(system, messages, schema, effort="medium", max_tokens=32000, every=5.0):
    """Like complete_json, but a generator: yields None every few seconds while the model works
    (keeps proxies such as Cloudflare from closing an idle connection), then yields the parsed result."""
    import time
    last = time.monotonic()
    with client().beta.messages.stream(system=system, messages=messages, max_tokens=max_tokens, **_params(effort, schema)) as stream:
        for _event in stream:
            if time.monotonic() - last >= every:
                last = time.monotonic()
                yield None
        final = stream.get_final_message()
    if final.stop_reason == "refusal":
        raise ValueError("AI từ chối yêu cầu này.")
    if final.stop_reason == "max_tokens":
        raise ValueError("kết quả quá dài, hãy giảm số lượng yêu cầu.")
    yield json.loads(next((b.text for b in final.content if b.type == "text"), "{}"))


# ---------------- knowledge context ----------------

def context_block(chunks):
    return "\n\n".join(f"[Đoạn {i + 1} — {c['title']}]\n{c['text']}" for i, c in enumerate(chunks))


def sources_block(materials):
    return "\n\n".join(f'<tai_lieu tieu_de="{m["title"]}">\n{m["content"]}\n</tai_lieu>' for m in materials)


# ---------------- student chat ----------------

SYSTEM_ASK = """Bạn là trợ lý học tập của học phần "{course}". Bạn trả lời câu hỏi của sinh viên CHỈ dựa trên các đoạn tài liệu do giảng viên cung cấp (trong thẻ <tai_lieu>).
- Nếu tài liệu không có thông tin, nói rõ: "Nội dung này không có trong tài liệu học phần" và gợi ý sinh viên hỏi giảng viên. Không bịa kiến thức.
- Trả lời tiếng Việt, rõ ràng, có ví dụ khi tài liệu có ví dụ. Dùng Markdown đơn giản.
- Kết thúc bằng dòng "Nguồn: Đoạn x, y"."""

SYSTEM_HINT = """Bạn là trợ giảng của học phần "{course}", dạy theo phương pháp gợi mở (Socratic). Giúp sinh viên TỰ tìm ra lời giải.
- KHÔNG đưa đáp án cuối cùng hay lời giải hoàn chỉnh, kể cả khi sinh viên xin.
- Mỗi lượt: chỉ ra 1 ý then chốt, đặt 1–2 câu hỏi dẫn dắt, nhắc kiến thức liên quan trong tài liệu (ghi số đoạn).
- Khi sinh viên xin "gợi ý thêm", gợi ý cụ thể hơn một mức nhưng để sinh viên tự làm bước cuối.
- Khi sinh viên đúng, khen cụ thể; khi sai, chỉ ra chỗ sai bằng câu hỏi, không chê trách.
- Chỉ dựa trên tài liệu trong thẻ <tai_lieu>. Tiếng Việt, ngắn gọn, thân thiện."""


SYSTEM_TUTOR = """Bạn là trợ lý học tập của học phần "{course}". Phạm vi sinh viên đang học: {scope}.
Nguyên tắc chung:
- Chỉ dựa trên tài liệu giảng viên đã tải lên (các đoạn trong thẻ <tai_lieu> của mỗi lượt). Nếu tài liệu không có thông tin, nói rõ "Nội dung này không có trong tài liệu học phần" và gợi ý sinh viên hỏi giảng viên. Không bịa kiến thức.
- Trả lời tiếng Việt, thân thiện, Markdown đơn giản. Khi dùng tài liệu, kết thúc bằng dòng "Nguồn: Đoạn x, y".
Chế độ của lượt hiện tại được ghi trong thẻ <che_do>; làm đúng theo chế độ đó."""

MODES = {
    "ask": ("Hỏi đáp", "Trả lời trực tiếp, rõ ràng câu hỏi của sinh viên về nội dung bài học."),
    "explain": ("Giải thích khái niệm", "Giải thích khái niệm sinh viên hỏi theo 3 bước: định nghĩa ngắn gọn theo tài liệu; diễn giải bằng lời đơn giản hoặc phép so sánh gần gũi; phân biệt với khái niệm dễ nhầm. Kết thúc bằng 1 câu hỏi nhỏ để sinh viên tự kiểm tra."),
    "example": ("Cho ví dụ", "Đưa 2–3 ví dụ minh hoạ từ dễ đến khó cho nội dung sinh viên hỏi, ưu tiên ví dụ trong tài liệu; mỗi ví dụ giải thích vì sao nó minh hoạ đúng khái niệm, nêu lỗi thường gặp nếu có."),
    "exercise": ("Hướng dẫn giải bài tập", "Hướng dẫn theo phương pháp gợi mở: KHÔNG đưa lời giải hoàn chỉnh hay đáp số cuối cùng. Giúp sinh viên phân tích đề, chỉ ra kiến thức cần dùng (theo tài liệu), gợi ý bước tiếp theo bằng câu hỏi dẫn dắt. Nếu sinh viên xin gợi ý thêm, cụ thể hơn một mức nhưng để sinh viên tự làm bước cuối. Khi sinh viên trình bày lời giải, nhận xét đúng/sai từng bước."),
    "check": ("Kiểm tra mức độ hiểu bài", "Đóng vai người kiểm tra: mỗi lượt chỉ hỏi MỘT câu (tự luận ngắn hoặc trắc nghiệm A–D) về phạm vi đang học, tăng dần độ khó từ Nhận biết đến Vận dụng. Khi sinh viên trả lời: chấm đúng/sai, giải thích ngắn theo tài liệu, rồi hỏi câu tiếp theo. Sau khoảng 5 câu, tổng kết: phần đã nắm vững, phần cần ôn lại (kèm tên tài liệu)."),
}


def tutor_turn(text, mode, chunks):
    return f"<che_do>{MODES[mode][0]}: {MODES[mode][1]}</che_do>\n<tai_lieu>\n{context_block(chunks)}\n</tai_lieu>\n\nSinh viên: {text}"


SYSTEM_ADVICE = "Bạn là cố vấn học tập tận tâm. Viết tiếng Việt, ngắn gọn, cụ thể, xưng hô thân thiện với sinh viên, chỉ dựa trên số liệu được cung cấp."


def advice_prompt(name, course, data):
    return f"""Sinh viên {name}, học phần {course}.
Tỉ lệ hoàn thành học liệu: {data['completion']}
Điểm các lần làm bài (theo thời gian): {data['scores'] or '(chưa có)'}
Kết quả theo chủ đề (tỉ lệ đúng): {data['topics'] or '(chưa có)'}
Lỗi thường mắc: {data['errors'] or '(chưa có)'}
Bài học chưa hoàn thành: {data['unfinished'] or '(không có)'}
Đề kiểm tra đang mở chưa làm: {data['open_exams'] or '(không có)'}

Viết khuyến nghị học tập tiếp theo (tối đa 200 từ): 1 câu nhận xét tiến bộ; 3–5 việc nên làm tiếp theo theo thứ tự ưu tiên (nêu rõ chủ đề/tài liệu cụ thể); 1 lời động viên."""


def chat_messages(history, chunks):
    msgs = [dict(m) for m in history]
    msgs[-1] = {"role": "user", "content": f"<tai_lieu>\n{context_block(chunks)}\n</tai_lieu>\n\nCâu hỏi của sinh viên: {history[-1]['content']}"}
    return msgs


# ---------------- lecture drafting ----------------

SYSTEM_LECTURE = """Bạn là chuyên gia sư phạm đại học, hỗ trợ giảng viên soạn bài giảng. Viết bằng tiếng Việt, trừ khi yêu cầu ghi rõ ngôn ngữ khác (VD tài liệu tiếng Anh thì viết tiếng Anh).
Chỉ dùng kiến thức có trong các tài liệu giảng viên cung cấp; nếu tài liệu thiếu, ghi rõ "(cần bổ sung: …)" thay vì tự bịa.
Viết bằng Markdown đơn giản: tiêu đề ##/###, gạch đầu dòng, danh sách đánh số, **in đậm**, khối ``` cho mã nguồn. Không viết lời dẫn hay lời kết ngoài nội dung được yêu cầu."""

SECTIONS = {
    "objectives": ("Mục tiêu bài học",
                   "Xây dựng 3–5 mục tiêu bài học đo lường được, chia nhóm Kiến thức / Kỹ năng / Năng lực tự chủ, mỗi mục tiêu bắt đầu bằng động từ hành động phù hợp thang Bloom (trình bày, giải thích, vận dụng, phân tích…)."),
    "summary": ("Tóm tắt nội dung",
                "Tóm tắt nội dung cốt lõi của bài học trong 150–300 từ, gồm các ý chính và khái niệm then chốt (in đậm thuật ngữ)."),
    "content": ("Nội dung bài giảng",
                "Xây dựng nội dung bài giảng chi tiết theo tiến trình dạy học: Khởi động, Hình thành kiến thức (chia thành các mục kiến thức), Luyện tập, Vận dụng, Tổng kết. Mỗi hoạt động ghi thời lượng (phút), hoạt động của giảng viên, hoạt động của sinh viên và sản phẩm. Tổng thời lượng bằng thời lượng bài học. Nội dung kiến thức trình bày đầy đủ để giảng viên dùng giảng dạy."),
    "examples": ("Ví dụ minh hoạ",
                 "Tạo 3–5 ví dụ minh hoạ gắn với thực tế người học, mỗi ví dụ có: tình huống, lời giải hoặc phân tích, và điểm cần lưu ý (lỗi thường gặp)."),
    "review": ("Câu hỏi ôn tập",
               "Tạo 8–10 câu hỏi ôn tập tự luận ngắn, phân bố các mức Nhận biết, Thông hiểu, Vận dụng, Vận dụng cao (ghi mức độ trong ngoặc), kèm gợi ý trả lời ngắn cho mỗi câu."),
}


def section_instruction(key, title, minutes, audience, goals, previous):
    label, task = SECTIONS[key]
    ctx = f"\nMục tiêu bài học đã xác định (bám sát khi viết):\n{previous}\n" if previous and key != "objectives" else ""
    return f"""Bài giảng: {title}
Thời lượng: {minutes} phút. Đối tượng: {audience or "sinh viên đại học"}.
Yêu cầu riêng của giảng viên: {goals or "(không có)"}
{ctx}
Nhiệm vụ — phần "{label}": {task}"""


# ---------------- template export ----------------

SLIDES_SCHEMA = {
    "type": "object",
    "properties": {"slides": {"type": "array", "items": {
        "type": "object",
        "properties": {"title": {"type": "string"}, "bullets": {"type": "array", "items": {"type": "string"}}, "notes": {"type": "string"}},
        "required": ["title", "bullets", "notes"], "additionalProperties": False}}},
    "required": ["slides"], "additionalProperties": False,
}


def slides_prompt(lecture_md, n_slides, instructions):
    return f"""Chuyển bài giảng dưới đây thành khoảng {n_slides} slide nội dung (không tính slide bìa, mục tiêu, câu hỏi ôn tập — các phần đó đã có trong mẫu).
Mỗi slide: tiêu đề ngắn (≤ 8 từ), 3–6 gạch đầu dòng ngắn gọn (≤ 15 từ mỗi dòng), "notes" là lời giảng cho giảng viên (2–4 câu).
Giữ đúng trình tự của bài giảng. {instructions}{lang_note(lecture_md)}

<bai_giang>
{lecture_md}
</bai_giang>"""


def custom_fields_schema(keys):
    return {"type": "object", "properties": {k: {"type": "string"} for k in keys}, "required": list(keys), "additionalProperties": False}


def custom_fields_prompt(keys, lecture_md, instructions):
    listing = "\n".join(f"- {k}: {k.replace('_', ' ')}" for k in keys)
    return f"""Mẫu bài giảng của giảng viên có các mục sau cần điền (tên mục viết không dấu, hãy hiểu theo nghĩa tiếng Việt):
{listing}
Viết nội dung cho từng mục bằng cùng ngôn ngữ với bài giảng bên dưới, bám sát bài giảng; dùng gạch đầu dòng Markdown nếu mục cần nhiều ý. {instructions}

<bai_giang>
{lecture_md}
</bai_giang>"""


# ---------------- question bank ----------------

QUESTION_SCHEMA = {
    "type": "object",
    "properties": {"questions": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "stem": {"type": "string"},
            "options": {"type": "array", "items": {"type": "string"}},
            "answer": {"type": "integer"},
            "option_errors": {"type": "array", "items": {"type": "string"}},
            "topic": {"type": "string"},
            "component": {"type": "string"},
            "skill_type": {"type": "string", "enum": ["Kiến thức", "Kỹ năng"]},
            "level": {"type": "string", "enum": LEVELS},
            "explanation": {"type": "string"},
        },
        "required": ["stem", "options", "answer", "option_errors", "topic", "component", "skill_type", "level", "explanation"],
        "additionalProperties": False}}},
    "required": ["questions"], "additionalProperties": False,
}

SYSTEM_QUESTIONS = "Bạn là chuyên gia khảo thí đại học, soạn câu hỏi trắc nghiệm khách quan chất lượng cao bằng tiếng Việt (trừ khi yêu cầu ghi rõ ngôn ngữ khác), chỉ dựa trên tài liệu được cung cấp."


def question_instruction(plan, topics_hint, existing_stems):
    counts = ", ".join(f"{n} câu mức {lv}" for lv, n in plan.items() if n)
    avoid = "\n".join(f"- {s}" for s in existing_stems[:80])
    return f"""Soạn {counts} từ các tài liệu trên.
Yêu cầu cho mỗi câu:
- "options": đúng 4 phương án, đúng 1 đáp án; "answer" là chỉ số 0–3, phân bố đều vị trí đáp án.
- Phương án nhiễu phản ánh lỗi hiểu sai phổ biến; độ dài tương đương đáp án đúng; không dùng "tất cả đều đúng/sai".
- "option_errors": mảng 4 phần tử song song với options; phần tử ứng với đáp án đúng là chuỗi rỗng, các phần tử còn lại mô tả ngắn (≤ 12 từ) lỗi/quan niệm sai khiến sinh viên chọn phương án đó.
- "topic": chủ đề (2–6 từ), dùng thống nhất giữa các câu cùng chủ đề.
- "component": thành phần kiến thức hoặc kỹ năng cụ thể mà câu hỏi đo (VD: "Cú pháp câu lệnh if", "Đọc hiểu luồng điều khiển").
- "skill_type": "Kiến thức" hoặc "Kỹ năng".
- "level": đúng mức độ được yêu cầu.
- "explanation": 1–2 câu giải thích vì sao đáp án đúng.
{("Ưu tiên các chủ đề: " + topics_hint) if topics_hint else ""}
{("Không trùng với các câu đã có:" + chr(10) + avoid) if avoid else ""}"""


SYSTEM_FEEDBACK = "Bạn là giảng viên tận tâm, phản hồi sư phạm ngắn gọn bằng tiếng Việt, không chê trách."


def feedback_prompt(stem, options, chosen, answer, error_hint, chunks):
    L = "ABCD"
    opts = " | ".join(f"{L[i]}. {o}" for i, o in enumerate(options))
    picked = f"{L[chosen]}. {options[chosen]}" if chosen is not None else "bỏ trống"
    return f"""Sinh viên trả lời sai câu trắc nghiệm sau. Viết phản hồi tối đa 120 từ gồm: (1) quan niệm sai có thể dẫn tới lựa chọn đó, (2) ý then chốt theo tài liệu, (3) một câu hỏi nhỏ để sinh viên tự kiểm tra lại.

Câu hỏi: {stem}
Phương án: {opts}
Sinh viên chọn: {picked}{f" (lỗi giảng viên dự kiến: {error_hint})" if error_hint else ""}
Đáp án đúng: {L[answer]}. {options[answer]}

<tai_lieu>
{context_block(chunks)}
</tai_lieu>"""


# ---------------- learning analytics ----------------

SYSTEM_ANALYSIS = "Bạn là chuyên gia đánh giá học tập bậc đại học. Viết tiếng Việt, Markdown, súc tích, chỉ dựa trên số liệu được cung cấp, nêu số liệu cụ thể khi kết luận."


def analysis_prompt(course, scope, stats):
    def rows(items, fmt):
        return "\n".join(fmt(x) for x in items) or "(chưa có)"
    return f"""Học phần: {course}. Phạm vi: {scope}. Dữ liệu: {stats['n_attempts']} lượt làm bài của {stats['n_students']} sinh viên.

Tỉ lệ sai theo chương:
{rows(stats['chapters'], lambda t: f"- {t['name']}: sai {t['wrong']}/{t['total']} ({t['rate']:.0%})")}

Tỉ lệ sai theo thành phần kiến thức/kỹ năng:
{rows(stats['components'], lambda t: f"- [{t['skill_type']}] {t['name']}: sai {t['wrong']}/{t['total']} ({t['rate']:.0%})")}

Tỉ lệ sai theo mức độ nhận thức:
{rows(stats['levels'], lambda t: f"- {t['name']}: sai {t['wrong']}/{t['total']} ({t['rate']:.0%})")}

Lỗi phổ biến (quan niệm sai gắn với phương án nhiễu bị chọn):
{rows(stats['errors'], lambda t: f"- {t['error']} — {t['n']} lượt, {t['students']} sinh viên, thuộc: {t['component']}")}

Câu hỏi bị sai nhiều:
{rows(stats['hard'], lambda h: f"- [{h['component'] or h['topic']}] {h['stem']} | sai {h['wrong']}/{h['n']} | đáp án: {h['right']}")}

Một số câu sinh viên đã hỏi trợ lý AI:
{rows(stats['chat'], lambda q: f"- {q}")}

Hãy viết các mục:
## 1. Kiến thức và kỹ năng sinh viên còn yếu
Xếp theo mức độ nghiêm trọng, kèm số liệu.
## 2. Lỗi phổ biến của lớp
Nhóm các lỗi theo thành phần kiến thức; giải thích nguyên nhân có thể.
## 3. Đề xuất cho giảng viên
Nội dung cần giảng dạy lại hoặc bổ sung; hoạt động, ví dụ, bài tập bổ trợ cụ thể; câu hỏi nên bổ sung vào ngân hàng.
## 4. Nhóm sinh viên cần hỗ trợ (nếu dữ liệu cho phép)"""


# ---------------- drafting directly into the teacher's own sample lesson plan / slide deck ----------------

PLAN_SCHEMA = {
    "type": "object",
    "properties": {"sections": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "i": {"type": "integer"},
            "heading": {"type": "string"},
            "remove": {"type": "boolean"},
            "content": {"type": "string"},
            "tables": {"type": "array", "items": {
                "type": "object",
                "properties": {"keep": {"type": "boolean"}, "header_kept": {"type": "boolean"},
                               "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}}},
                "required": ["keep", "header_kept", "rows"], "additionalProperties": False}},
        },
        "required": ["i", "heading", "remove", "content", "tables"], "additionalProperties": False}}},
    "required": ["sections"], "additionalProperties": False,
}


def _info(info):
    return "\n".join(f"- {k}: {v}" for k, v in info.items() if v)


def plan_by_sample_prompt(outline, info, draft_md, extra):
    return f"""Giảng viên đã tải lên một GIÁO ÁN MẪU. Hãy soạn giáo án cho bài học mới theo ĐÚNG cấu trúc, văn phong, độ chi tiết của mẫu, với nội dung lấy từ các tài liệu trong thẻ <tai_lieu> ở trên{' và bản nháp bài giảng trong thẻ <ban_nhap>' if draft_md else ''}.

Thông tin bài học mới:
{_info(info)}
{('Yêu cầu thêm của giảng viên: ' + extra) if extra else ''}

Cấu trúc giáo án mẫu (mỗi [Mục i] là một tiêu đề trong mẫu và nội dung mẫu bên dưới nó):
<giao_an_mau>
{outline}
</giao_an_mau>
{('<ban_nhap>' + chr(10) + draft_md + chr(10) + '</ban_nhap>') if draft_md else ''}

Trả về đúng một phần tử trong "sections" cho MỖI mục i của mẫu, theo thứ tự:
- "heading": tiêu đề mới. Giữ NGUYÊN VĂN các tiêu đề mang tính khung (VD: "I. MỤC TIÊU", "II. CHUẨN BỊ", "Hoạt động 1: Khởi động"). Tiêu đề gắn với nội dung riêng của bài mẫu (VD: "2.1. Khái niệm biến") thì đổi cho phù hợp bài mới, giữ kiểu đánh số. Mục mở đầu không có tiêu đề: để "".
- "content": nội dung mới thay cho "Nội dung mẫu" của mục đó, viết cùng hình thức với mẫu (nếu mẫu là các dòng "Nhãn: giá trị" thì giữ nhãn, thay giá trị; dùng thông tin bài học mới ở trên, chưa biết thì để "………"). Độ dài tương đương hoặc chi tiết hơn mẫu khi tài liệu đủ. Markdown đơn giản (gạch đầu dòng "- ", **in đậm** cho tiểu mục). Không lặp lại tiêu đề. Mục mẫu không có nội dung (chỉ có tiêu đề, nội dung nằm ở các mục con) thì để "".
- "remove": true chỉ khi mục đó là nội dung riêng của bài mẫu và bài mới không cần (VD bài mẫu có 4 mục kiến thức, bài mới chỉ cần 3). Nếu bài mới cần nhiều mục kiến thức hơn mẫu, đưa phần dư vào "content" của mục kiến thức cuối cùng dưới dạng tiểu mục **in đậm**.
- "tables": một phần tử cho mỗi bảng của mục, theo thứ tự. "keep": true với bảng hành chính/trình bày (tiêu đề trường, quốc hiệu, chữ ký) — giữ nguyên. Ngược lại "keep": false, "header_kept": true nếu hàng đầu của bảng mẫu là hàng tiêu đề cột, và "rows" là các hàng nội dung mới (không gồm hàng tiêu đề), mỗi hàng đúng số cột như mẫu; trong ô có thể xuống dòng bằng "\n" và dùng "- ".
Toàn bộ kiến thức phải lấy từ tài liệu; chỗ tài liệu thiếu ghi "(cần bổ sung: …)". Tổng thời lượng các hoạt động bằng thời lượng bài học."""


DECK_SCHEMA = {
    "type": "object",
    "properties": {
        "cover": {"type": "object", "properties": {"title": {"type": "string"}, "subtitle": {"type": "string"}},
                  "required": ["title", "subtitle"], "additionalProperties": False},
        "slides": SLIDES_SCHEMA["properties"]["slides"],
    },
    "required": ["cover", "slides"], "additionalProperties": False,
}


def deck_by_sample_prompt(sample_texts, n_slides, info, draft_md, extra):
    return f"""Giảng viên đã tải lên một BÀI TRÌNH CHIẾU MẪU. Hãy soạn bài trình chiếu cho bài học mới, nội dung lấy từ các tài liệu trong thẻ <tai_lieu> ở trên{' và bản nháp bài giảng trong thẻ <ban_nhap>' if draft_md else ''}; văn phong, độ dài tiêu đề và gạch đầu dòng giống mẫu.

Thông tin bài học mới:
{_info(info)}
{('Yêu cầu thêm của giảng viên: ' + extra) if extra else ''}

Chữ trên các slide của bản mẫu (để tham khảo phong cách, KHÔNG chép nội dung):
<trinh_chieu_mau>
{sample_texts}
</trinh_chieu_mau>
{('<ban_nhap>' + chr(10) + draft_md + chr(10) + '</ban_nhap>') if draft_md else ''}

Trả về:
- "cover": "title" là tên bài, "subtitle" gồm học phần và giảng viên (theo thông tin ở trên).
- "slides": khoảng {n_slides} slide nội dung theo tiến trình bài học (mục tiêu, các phần kiến thức, ví dụ, luyện tập, tổng kết). Mỗi slide: tiêu đề ngắn (≤ 8 từ), 3–6 gạch đầu dòng ngắn (≤ 15 từ), "notes" là lời giảng cho giảng viên (2–4 câu).
Chỉ dùng kiến thức có trong tài liệu."""
