// Shared client helpers: safe Markdown, streaming fetch, confirm-on-delete.
const CSRF = document.querySelector('meta[name="csrf"]')?.content || "";

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function md(src) {
  const inline = s => s.replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  let out = "", list = null, code = false;
  const close = () => { if (list) { out += `</${list}>`; list = null; } };
  for (const l of esc(src).split("\n")) {
    if (/^```/.test(l)) { close(); out += code ? "</code></pre>" : "<pre><code>"; code = !code; continue; }
    if (code) { out += l + "\n"; continue; }
    let m;
    if ((m = l.match(/^(#{1,6})\s+(.*)/))) { close(); const h = Math.min(m[1].length + 1, 5); out += `<h${h}>${inline(m[2])}</h${h}>`; }
    else if ((m = l.match(/^\s*[-*•]\s+(.*)/))) { if (list !== "ul") { close(); out += "<ul>"; list = "ul"; } out += `<li>${inline(m[1])}</li>`; }
    else if ((m = l.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== "ol") { close(); out += "<ol>"; list = "ol"; } out += `<li>${inline(m[1])}</li>`; }
    else if (!l.trim()) close();
    else { close(); out += `<p>${inline(l)}</p>`; }
  }
  close(); if (code) out += "</code></pre>";
  return out;
}

// POST form data and stream the plain-text reply; onText gets the whole text so far.
async function streamPost(url, data, onText) {
  const body = data instanceof FormData ? data : new URLSearchParams(data);
  const res = await fetch(url, { method: "POST", body, headers: { "X-CSRF": CSRF } });
  if (!res.ok) throw new Error(res.status === 400 ? "Phiên đã hết hạn, hãy tải lại trang." : "Máy chủ báo lỗi " + res.status);
  const reader = res.body.getReader(), dec = new TextDecoder();
  let text = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    text += dec.decode(value, { stream: true });
    const i = text.indexOf("[[ERROR]]");
    if (i >= 0) throw new Error(text.slice(i + 9));
    onText(text);
  }
  return text;
}

document.addEventListener("submit", e => {
  const f = e.target;
  if (f.dataset.confirm && !f.dataset.ok) {
    e.preventDefault();
    const b = f.querySelector("button");
    const old = b.textContent;
    b.textContent = f.dataset.confirm;
    f.dataset.ok = "1";
    setTimeout(() => { delete f.dataset.ok; b.textContent = old; }, 3000);
  }
});

// Multi-select dropdowns (macro multi_pick): show chosen items in the summary, filter, close on outside click.
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".msel").forEach(box => {
    const text = box.querySelector(".msel-text"), q = box.querySelector(".msel-q");
    const upd = () => {
      const chosen = [...box.querySelectorAll("input[type=checkbox]:checked")].map(c => c.dataset.label);
      text.textContent = chosen.length ? (chosen.length <= 2 ? chosen.join(", ") : `Đã chọn ${chosen.length}: ${chosen.slice(0, 2).join(", ")}…`) : box.dataset.placeholder;
      box.classList.toggle("has", chosen.length > 0);
    };
    box.addEventListener("change", upd);
    q?.addEventListener("input", () => {
      const s = q.value.trim().toLowerCase();
      box.querySelectorAll(".msel-list label").forEach(l => l.hidden = s && !l.textContent.toLowerCase().includes(s));
    });
    box.closest("form")?.addEventListener("reset", () => setTimeout(upd));
    upd();
  });
  document.addEventListener("click", e => {
    document.querySelectorAll(".msel[open]").forEach(b => { if (!b.contains(e.target)) b.open = false; });
  });
});
