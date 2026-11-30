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
    // every chosen item is shown as a chip (the box grows onto more lines); × on a chip unticks it
    const upd = () => {
      const chosen = [...box.querySelectorAll("input[type=checkbox]:checked")];
      text.replaceChildren();
      if (!chosen.length) text.textContent = box.dataset.placeholder;
      chosen.forEach(c => {
        const chip = document.createElement("span"); chip.className = "msel-chip";
        chip.append(document.createTextNode(c.dataset.label));
        const x = document.createElement("button"); x.type = "button"; x.textContent = "×";
        x.setAttribute("aria-label", "Bỏ chọn " + c.dataset.label);
        x.addEventListener("click", e => { e.preventDefault(); e.stopPropagation(); c.checked = false; c.dispatchEvent(new Event("change", { bubbles: true })); });
        chip.append(x); text.append(chip);
      });
      const n = box.querySelector(".msel-count"); if (n) n.textContent = chosen.length ? chosen.length + " người" : "";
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

// App shell: light/dark toggle, mobile sidebar, close dropdowns (course switch, account) on outside click.
document.addEventListener("DOMContentLoaded", () => {
  const root = document.documentElement;
  const dark = () => root.getAttribute("data-theme") === "dark" ||
    (!root.getAttribute("data-theme") && matchMedia("(prefers-color-scheme: dark)").matches);
  document.querySelectorAll("#themeBtn").forEach(b => b.addEventListener("click", () => {
    const t = dark() ? "light" : "dark";
    root.setAttribute("data-theme", t);
    try { localStorage.setItem("tlht-theme", t); } catch (e) {}
  }));
  const menuBtn = document.getElementById("menuBtn"), scrim = document.getElementById("scrim");
  menuBtn?.addEventListener("click", () => document.body.classList.toggle("nav-open"));
  scrim?.addEventListener("click", () => document.body.classList.remove("nav-open"));
  document.addEventListener("click", e => {
    document.querySelectorAll("details.course-switch[open], details.dropdown[open]").forEach(d => { if (!d.contains(e.target)) d.open = false; });
  });
});

// Reference-style widgets: modals (data-open / data-close), tabs (data-tabs), toasts.
document.addEventListener("DOMContentLoaded", () => {
  const open = id => { const m = document.getElementById(id); if (m) { m.classList.add("show"); m.querySelector("input:not([type=hidden]),select,textarea")?.focus(); } };
  document.addEventListener("click", e => {
    const o = e.target.closest("[data-open]");
    if (o) { e.preventDefault(); open(o.dataset.open); return; }
    if (e.target.closest("[data-close]") || e.target.classList.contains("modal-back")) {
      e.target.closest(".modal-back")?.classList.remove("show");
    }
    const t = e.target.closest("[data-tabs] .tab[data-tab]");
    if (t) {
      const box = t.closest("[data-tabs]");
      box.querySelectorAll(".tab[data-tab]").forEach(x => { x.classList.toggle("on", x === t); x.setAttribute("aria-selected", x === t); });
      box.querySelectorAll(".tab-panel").forEach(p => p.classList.toggle("on", p.id === t.dataset.tab));
    }
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape") document.querySelectorAll(".modal-back.show").forEach(m => m.classList.remove("show")); });
  if (location.hash && document.getElementById(location.hash.slice(1))?.classList.contains("modal-back")) open(location.hash.slice(1));
});
function toast(msg) {
  let box = document.querySelector(".toasts");
  if (!box) { box = document.createElement("div"); box.className = "toasts"; document.body.appendChild(box); }
  const t = document.createElement("div"); t.className = "toast"; t.textContent = msg; box.appendChild(t);
  setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 250); }, 2600);
}

// Dialogs declared inside the animated content area are moved to a body-level container, so "position: fixed"
// covers the whole window (an animated ancestor would otherwise trap them). Keeps the .pgx scope for styling.
document.addEventListener("DOMContentLoaded", () => {
  const inner = document.querySelectorAll(".content .modal-back");
  if (!inner.length) return;
  const portal = document.createElement("div");
  portal.className = "pgx dialogs";
  document.body.appendChild(portal);
  inner.forEach(m => portal.appendChild(m));
});

// Keep pop-up menus (dropdowns, multi-selects) fully on screen: they open toward the side with room, never under the
// sidebar or past the window edge, and open upward when there is no room below.
(() => {
  const place = d => {
    const m = d.querySelector(":scope > .menu, :scope > .msel-pop, :scope > .cs-menu");
    if (!m) return;
    m.style.left = m.style.right = m.style.top = m.style.bottom = m.style.maxWidth = "";
    const side = d.closest(".sidebar") ? null : document.querySelector(".sidebar");
    const sb = side && getComputedStyle(side).transform === "none" ? side.getBoundingClientRect().right : 0;
    const minL = Math.max(sb, 0) + 8, maxR = window.innerWidth - 8;
    m.style.maxWidth = (maxR - minL) + "px";
    let r = m.getBoundingClientRect();
    if (r.left < minL) { m.style.left = "0"; m.style.right = "auto"; r = m.getBoundingClientRect(); }
    if (r.right > maxR) { m.style.left = "auto"; m.style.right = "0"; r = m.getBoundingClientRect(); }
    if (r.left < minL) { m.style.left = (minL - d.getBoundingClientRect().left) + "px"; m.style.right = "auto"; }
    r = m.getBoundingClientRect();
    const top = d.getBoundingClientRect().top;
    if (r.bottom > window.innerHeight - 8 && top - 70 > window.innerHeight - r.top) { m.style.top = "auto"; m.style.bottom = "calc(100% + 6px)"; }
  };
  document.addEventListener("toggle", e => {
    const d = e.target;
    if (d.open && d.matches && d.matches("details.dropdown, details.msel, details.course-switch")) place(d);
    if (d.open && d.matches && d.matches("details.dropdown, details.course-switch")) {
      // only one menu open at a time
      document.querySelectorAll("details.dropdown[open], details.course-switch[open]").forEach(o => { if (o !== d && !o.contains(d)) o.open = false; });
    }
  }, true);
  window.addEventListener("resize", () => document.querySelectorAll("details.dropdown[open], details.msel[open]").forEach(place));
})();
