"""Overlay viewer: gold regions drawn over the rendered pages, for spot checks.

``render(entry)`` writes ``runs/overlay/<id>/index.html`` with the pages as PNGs and
the gold data plus the alignment report embedded. Opens from disk, no server.
Click a citation to see (and jump to) the reference(s) it links to; click a
reference to see every citation of it; step through citations with ◀ ▶ or j / k.
"""

from __future__ import annotations

import html
import json
from pathlib import Path

import pypdfium2 as pdfium

from .fetch import cached
from .paths import RUNS_DIR

SCALE = 1.5  # 108 dpi


def render(entry: dict, scale: float = SCALE) -> Path:
    pid = entry["id"]
    src = RUNS_DIR / "align"
    gold = json.loads((src / f"{pid}.gold.json").read_text())
    report = json.loads((src / f"{pid}.report.json").read_text())
    out = RUNS_DIR / "overlay" / pid
    (out / "pages").mkdir(parents=True, exist_ok=True)
    doc = pdfium.PdfDocument(str(cached(entry).pdf))
    try:
        for i in range(len(doc)):
            png = out / "pages" / f"p{i + 1:03d}.png"
            if not png.exists():
                doc[i].render(scale=scale).to_pil().save(png, optimize=True)
    finally:
        doc.close()
    failures = {
        "references": [r for r in report["references"] if not r["ok"]],
        "citations": [c for c in report["citations"] if c["status"] != "ok"],
        "headings": [h for h in report["headings"] if h["status"] != "ok"],
    }
    data = {"gold": gold, "report": {k: report[k] for k in ("passed", "checks", "metrics")}, "failures": failures,
            "entry": {k: entry.get(k) for k in ("id", "source", "pdf_url", "xml_url", "lang", "tags")}}
    page = TEMPLATE.replace("__TITLE__", html.escape(pid)).replace(
        "__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    (out / "index.html").write_text(page, encoding="utf-8")
    write_index()
    return out / "index.html"


def write_index() -> Path:
    """runs/overlay/index.html: one row per aligned paper."""
    rows = []
    for rp in sorted((RUNS_DIR / "align").glob("*.report.json")):
        r = json.loads(rp.read_text())
        m, c = r["metrics"], r["checks"]
        has = (RUNS_DIR / "overlay" / r["id"] / "index.html").exists()
        name = f'<a href="{r["id"]}/index.html">{html.escape(r["id"])}</a>' if has else html.escape(r["id"])

        def cell(v, ok, fmt="{:.3f}"):
            txt = "–" if v is None else (fmt.format(v) if isinstance(v, float) else str(v))
            return f'<td class="{"" if ok else "bad"}">{txt}</td>'
        rows.append(
            f'<tr><td class="{"pass" if r["passed"] else "fail"}">{"PASS" if r["passed"] else "FAIL"}</td><td>{name}</td>'
            + cell(m["refs_aligned"], c["refs_aligned"]) + f'<td>{m["refs"]}</td>'
            + cell(m["xrefs_found"], c["xrefs_found"]) + f'<td>{m["xrefs"]}</td>'
            + cell(m["labels_ok"], c["labels_ok"])
            + cell(m["headings_found"], c["headings_found"]) + cell(m["headings_in_order"], c["headings_in_order"])
            + cell(f'{m["unicode_map_errors"]}+{m["bad_glyphs"]} ({m.get("bad_glyphs_on_pages", "?")} on page)', c["unicode"], "{}")
            + "</tr>")
    page = INDEX.replace("__ROWS__", "\n".join(rows))
    path = RUNS_DIR / "overlay" / "index.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page, encoding="utf-8")
    return path


INDEX = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>cite-drill overlays</title>
<style>
body{font:14px/1.45 system-ui,-apple-system,sans-serif;margin:24px;color:#1d1d1f;background:#fafafa}
table{border-collapse:collapse;background:#fff}td,th{padding:6px 10px;border-bottom:1px solid #e5e5e5;text-align:left;
font-variant-numeric:tabular-nums}th{font-weight:600;font-size:12px;color:#555}.pass{color:#1a7f37;font-weight:600}
.fail{color:#cf222e;font-weight:600}.bad{background:#ffebe9;color:#cf222e}a{color:#0969da}
</style></head><body><h1 style="font-size:20px">cite-drill · P0 alignment</h1>
<table><tr><th></th><th>paper</th><th>refs aligned</th><th>n</th><th>xrefs found</th><th>n</th><th>labels</th>
<th>headings found</th><th>in order</th><th>unicode (scoped)</th></tr>
__ROWS__
</table></body></html>
"""

TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__ · overlay</title>
<style>
:root{--ref:#2563eb;--cit:#ea580c;--head:#16a34a;--block:#7c3aed;--sel:#db2777;--bg:#f4f4f5;--panel:#fff;--ink:#18181b;--mute:#71717a;--line:#e4e4e7}
*{box-sizing:border-box}body{margin:0;font:13px/1.45 system-ui,-apple-system,sans-serif;color:var(--ink);background:var(--bg)}
#side{position:fixed;inset:0 auto 0 0;width:340px;overflow:auto;background:var(--panel);border-right:1px solid var(--line);padding:14px 16px}
#main{margin-left:340px;padding:16px 24px}
h1{font-size:15px;margin:0 0 4px}h2{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--mute);margin:18px 0 6px}
.badge{display:inline-block;padding:1px 8px;border-radius:10px;font-weight:600;font-size:12px}.ok{background:#dcfce7;color:#166534}.no{background:#fee2e2;color:#991b1b}
table.m{width:100%;border-collapse:collapse}table.m td{padding:2px 0;font-variant-numeric:tabular-nums}table.m td:last-child{text-align:right}
td.bad{color:#b91c1c;font-weight:600}
label.l{display:flex;align-items:center;gap:6px;margin:3px 0;cursor:pointer}.sw{width:12px;height:12px;border-radius:2px;display:inline-block}
.page{position:relative;margin:0 auto 18px;background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.15)}
.page img{display:block;width:100%;height:auto}.page svg{position:absolute;inset:0;width:100%;height:100%}
.pno{position:absolute;left:-34px;top:0;color:var(--mute);font-size:11px}
rect{vector-effect:non-scaling-stroke;cursor:pointer}
rect.ref{fill:rgba(37,99,235,.10);stroke:var(--ref);stroke-width:1}
rect.cit{fill:rgba(234,88,12,.22);stroke:var(--cit);stroke-width:1}
rect.head{fill:rgba(22,163,74,.15);stroke:var(--head);stroke-width:1}
rect.block{fill:none;stroke:var(--block);stroke-width:1.5;stroke-dasharray:6 4;pointer-events:none}
rect.sel{stroke:var(--sel)!important;stroke-width:3!important;fill:rgba(219,39,119,.18)!important}
rect.dim{opacity:.25}
.hide-ref rect.ref,.hide-cit rect.cit,.hide-head rect.head,.hide-block rect.block{display:none}
#tip{position:fixed;pointer-events:none;background:#18181b;color:#fff;padding:6px 8px;border-radius:6px;max-width:460px;font-size:12px;display:none;z-index:9}
#info{border:1px solid var(--line);border-radius:6px;padding:8px;min-height:48px;background:#fafafa}
#info .t{font-family:ui-monospace,Menlo,monospace;font-size:12px}
.item{padding:4px 0;border-bottom:1px solid var(--line);font-size:12px}.item:last-child{border:0}
.item code{background:#f4f4f5;padding:0 3px;border-radius:3px}
a.j{color:#0969da;cursor:pointer;text-decoration:none}a.j:hover{text-decoration:underline}
button{font:inherit;padding:3px 10px;border:1px solid var(--line);border-radius:5px;background:#fff;cursor:pointer}
details summary{cursor:pointer;font-weight:600;margin:6px 0}
@media (max-width:800px){#side{position:static;width:auto;border-right:0;border-bottom:1px solid var(--line)}#main{margin:0;padding:12px}.pno{display:none}}
</style></head>
<body>
<aside id="side">
  <h1 id="title"></h1>
  <div id="sub" style="color:var(--mute);font-size:12px;margin-bottom:6px"></div>
  <div id="verdict"></div>
  <h2>Quality filter</h2><table class="m" id="checks"></table>
  <h2>Layers</h2>
  <label class="l"><input type="checkbox" data-l="ref" checked><span class="sw" style="background:var(--ref)"></span>References <span id="n-ref" style="color:var(--mute)"></span></label>
  <label class="l"><input type="checkbox" data-l="cit" checked><span class="sw" style="background:var(--cit)"></span>Citations <span id="n-cit" style="color:var(--mute)"></span></label>
  <label class="l"><input type="checkbox" data-l="head" checked><span class="sw" style="background:var(--head)"></span>Headings <span id="n-head" style="color:var(--mute)"></span></label>
  <label class="l"><input type="checkbox" data-l="block" checked><span class="sw" style="background:var(--block)"></span>Reference blocks</label>
  <h2>Selection</h2>
  <div style="display:flex;gap:6px;align-items:center;margin-bottom:6px"><button id="prev">◀</button><button id="next">▶</button><span style="color:var(--mute)">step through citations (j / k)</span></div>
  <div id="info"><span style="color:var(--mute)">Click a citation or reference.</span></div>
  <h2>Not placed (no positions)</h2><div id="fails"></div>
</aside>
<main id="main"></main>
<div id="tip"></div>
<script>
const D = __DATA__;
const G = D.gold, $ = s => document.querySelector(s);
const refs = Object.fromEntries(G.references.map(r => [r.id, r]));
const citesOf = {}; G.citations.forEach(c => c.targets.forEach(t => (citesOf[t] = citesOf[t] || []).push(c)));
const esc = s => String(s ?? "").replace(/[&<>"]/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[ch]));
$("#title").textContent = G.id;
$("#sub").textContent = [G.metadata.journal, G.metadata.lang, G.tags.style, G.tags.link_annotations ? "has links" : "no links"].filter(Boolean).join(" · ");
$("#verdict").innerHTML = D.report.passed ? '<span class="badge ok">passes §5.3</span>' : '<span class="badge no">fails §5.3</span>';
const m = D.report.metrics, ck = D.report.checks;
const rows = [["refs aligned", m.refs_aligned, ck.refs_aligned, m.refs], ["xrefs found", m.xrefs_found, ck.xrefs_found, m.xrefs],
  ["labels match", m.labels_ok, ck.labels_ok], ["headings found", m.headings_found, ck.headings_found, m.headings],
  ["headings in order", m.headings_in_order, ck.headings_in_order],
  ["unicode errors (scoped)", m.unicode_map_errors + m.bad_glyphs, ck.unicode], ["… on aligned pages", m.bad_glyphs_on_pages, true],
  ["paragraph score (median)", m.unit_score_median, true]];
$("#checks").innerHTML = rows.map(([k, v, ok, n]) => `<tr><td>${k}${n != null ? ` <span style="color:var(--mute)">(${n})</span>` : ""}</td><td class="${ok ? "" : "bad"}">${v == null ? "–" : typeof v === "number" && !Number.isInteger(v) ? v.toFixed(3) : v}</td></tr>`).join("");
$("#n-ref").textContent = G.references.length; $("#n-cit").textContent = G.citations.length; $("#n-head").textContent = G.outline.length;

// pages
const main = $("#main"), svgs = [];
G.pages.forEach((p, i) => {
  const div = document.createElement("div"); div.className = "page"; div.id = "page" + i;
  div.style.maxWidth = Math.round(p.w * 1.5) + "px"; div.style.aspectRatio = p.w + " / " + p.h;
  div.innerHTML = `<span class="pno">${i + 1}</span><img loading="lazy" src="pages/p${String(i + 1).padStart(3, "0")}.png" alt="page ${i + 1}">
    <svg viewBox="0 0 ${p.w} ${p.h}" preserveAspectRatio="none"></svg>`;
  main.appendChild(div); svgs.push(div.querySelector("svg"));
});
const NS = "http://www.w3.org/2000/svg", el = {};
function draw(kind, obj, regions) {
  (el[obj.id] = el[obj.id] || []);
  regions.forEach(r => {
    const [x0, y0, x1, y1] = r.box, rc = document.createElementNS(NS, "rect");
    rc.setAttribute("x", x0); rc.setAttribute("y", y0); rc.setAttribute("width", Math.max(x1 - x0, .5)); rc.setAttribute("height", Math.max(y1 - y0, .5));
    rc.setAttribute("class", kind); rc.dataset.id = obj.id; rc.dataset.kind = kind;
    svgs[r.page].appendChild(rc); el[obj.id].push(rc);
  });
}
G.blocks.forEach(b => draw("block", b, b.regions));
G.references.forEach(r => draw("ref", r, r.regions));
G.outline.forEach((h, i) => { h.id = "h" + (i + 1); draw("head", h, h.regions); });
G.citations.forEach(c => draw("cit", c, c.regions));

// layers
document.querySelectorAll("input[data-l]").forEach(cb => cb.onchange = () => main.classList.toggle("hide-" + cb.dataset.l, !cb.checked));

// tooltip
const tip = $("#tip");
main.addEventListener("mousemove", e => {
  const t = e.target; if (t.tagName !== "rect") { tip.style.display = "none"; return; }
  const id = t.dataset.id, k = t.dataset.kind; let s = "";
  if (k === "cit") { const c = G.citations.find(c => c.id === id); s = `<b>${id}</b> “${esc(c.text)}” → ${c.targets.join(", ")} · ${c.style}`; }
  else if (k === "ref") { const r = refs[id]; s = `<b>${id}</b>${r.label ? " [" + esc(r.label) + "]" : ""} ${esc(r.text.slice(0, 220))}`; }
  else if (k === "head") { const h = G.outline.find(h => h.id === id); s = `<b>H${h.level}</b> ${esc(h.title)}`; }
  tip.innerHTML = s; tip.style.display = "block";
  tip.style.left = Math.min(e.clientX + 14, innerWidth - 480) + "px"; tip.style.top = (e.clientY + 14) + "px";
});

// selection
function clear() { document.querySelectorAll("rect.sel,rect.dim").forEach(r => r.classList.remove("sel", "dim")); }
function mark(ids) { ids.forEach(id => (el[id] || []).forEach(r => r.classList.add("sel"))); }
function jump(id) { const r = (el[id] || [])[0]; if (r) r.scrollIntoView({block: "center", behavior: "smooth"}); }
window.jump = jump;
let cur = -1;
function selectCit(i) {
  const c = G.citations[i]; if (!c) return; cur = i; clear(); mark([c.id, ...c.targets]);
  $("#info").innerHTML = `<div><b>${c.id}</b> <span class="t">“${esc(c.text)}”</span> · ${c.style} · p.${c.regions[0].page + 1}</div>` +
    c.targets.map(t => refs[t] ? `<div class="item"><a class="j" onclick="jump('${t}')">${t}</a> ${esc(refs[t].text.slice(0, 200))}</div>` : `<div class="item">${t}: not placed</div>`).join("");
  jump(c.id);
}
function selectRef(id) {
  const r = refs[id]; clear(); const cs = citesOf[id] || []; mark([id, ...cs.map(c => c.id)]);
  $("#info").innerHTML = `<div><b>${id}</b>${r.label ? " [" + esc(r.label) + "]" : ""} <span style="color:var(--mute)">(${r.xml_id})</span></div><div class="item">${esc(r.text)}</div>` +
    `<div class="item">fields: ${Object.entries(r.fields).map(([k, v]) => `${k}: <code>${esc(v)}</code>`).join(" · ")}</div>` +
    `<div class="item">cited ${cs.length}×: ${cs.map(c => `<a class="j" onclick="jump('${c.id}')">${esc(c.text)}</a>`).join(", ") || "—"}</div>`;
}
main.addEventListener("click", e => {
  const t = e.target; if (t.tagName !== "rect") return;
  if (t.dataset.kind === "cit") selectCit(G.citations.findIndex(c => c.id === t.dataset.id));
  else if (t.dataset.kind === "ref") selectRef(t.dataset.id);
});
$("#next").onclick = () => selectCit(Math.min(cur + 1, G.citations.length - 1));
$("#prev").onclick = () => selectCit(Math.max(cur - 1, 0));
addEventListener("keydown", e => { if (e.key === "j") $("#next").click(); if (e.key === "k") $("#prev").click(); });

// failures (items without positions)
const F = D.failures, parts = [];
if (F.references.length) parts.push(`<details open><summary>References (${F.references.length})</summary>` + F.references.map(r =>
  `<div class="item"><code>${esc(r.xml_id)}</code> score ${r.score} ${Object.entries(r.checks).map(([k, v]) => k + "=" + v).join(" ")}<br>${esc(r.xml_text.slice(0, 220))}</div>`).join("") + "</details>");
if (F.citations.length) parts.push(`<details open><summary>Citations (${F.citations.length})</summary>` + F.citations.map(c =>
  `<div class="item"><code>${esc(c.xml_text)}</code> ${c.status}${c.unit_score != null ? " (paragraph " + c.unit_score + ")" : ""}<br><span style="color:var(--mute)">${esc((c.unit_text || "").slice(0, 160))}</span></div>`).join("") + "</details>");
if (F.headings.length) parts.push(`<details><summary>Headings (${F.headings.length})</summary>` + F.headings.map(h =>
  `<div class="item">L${h.level} ${esc(h.title)}</div>`).join("") + "</details>");
$("#fails").innerHTML = parts.join("") || '<span style="color:var(--mute)">Everything in the XML was placed.</span>';
</script>
</body></html>
"""
