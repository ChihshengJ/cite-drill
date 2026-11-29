"""Local review app: the gold data over the rendered pages, plus human annotations.

``cite-drill review`` serves on localhost (standard library only). Annotations are
corrections to the generated gold, never edits of it, and live in
``annotations/<id>.json`` in the repository:

* ``add``      – an item the gold lacks (citation / reference / heading), drawn as a box
  that the server snaps to the characters inside it; a citation also names its targets;
* ``retarget`` – a citation that links to the wrong reference(s);
* ``flag``     – a gold item that is wrong (place, extent, target, not an item at all).

Each annotation stores an anchor (gold id, text, regions, XML ids of targets) rather
than the gold id alone, because ids like ``c12`` shift when the aligner improves, and
records which gold build and PDF it was made against.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import pypdfium2 as pdfium

from . import manifest
from .align import pdfchars
from .align.regions import char_regions, visible
from .fetch import cached
from .paths import ANN_DIR, RUNS_DIR

PAGES_DIR = RUNS_DIR / "pages"
APP_HTML = Path(__file__).with_name("review.html")
SCALE = 1.5
ID_RE = re.compile(r"^[a-z]+-[A-Za-z0-9._-]+$")

ITEM_TYPES = {"citation", "reference", "heading"}
PROBLEMS = {"wrong-place", "wrong-extent", "wrong-target", "not-an-item", "other"}

_pdfium_lock = threading.Lock()  # pdfium is not thread-safe
_file_lock = threading.Lock()
_pdf_cache: dict[str, pdfchars.PdfText] = {}


class BadRequest(ValueError):
    pass


# ---------------------------------------------------------------- data access


def entries() -> dict[str, dict]:
    return {e["id"]: e for e in manifest.load()}


def _entry(pid: str) -> dict:
    if not ID_RE.match(pid):
        raise BadRequest("bad paper id")
    e = entries().get(pid)
    if e is None:
        raise BadRequest(f"unknown paper {pid}")
    return e


def _gold(pid: str) -> dict:
    path = RUNS_DIR / "align" / f"{pid}.gold.json"
    if not path.exists():
        raise BadRequest(f"{pid}: not aligned yet; run `cite-drill align {pid}`")
    return json.loads(path.read_text())


def pdf_text(pid: str) -> pdfchars.PdfText:
    with _pdfium_lock:
        if pid not in _pdf_cache:
            _pdf_cache[pid] = pdfchars.load(cached(_entry(pid)).pdf)
        return _pdf_cache[pid]


def page_png(pid: str, n: int) -> Path:
    """1-based page number → rendered PNG (rendered on first request)."""
    path = PAGES_DIR / pid / f"p{n:03d}.png"
    if path.exists():
        return path
    with _pdfium_lock:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            doc = pdfium.PdfDocument(str(cached(_entry(pid)).pdf))
            try:
                if not 1 <= n <= len(doc):
                    raise BadRequest("no such page")
                tmp = path.with_suffix(".part.png")
                doc[n - 1].render(scale=SCALE).to_pil().save(tmp, optimize=True)
                tmp.replace(path)
            finally:
                doc.close()
    return path


def load_annotations(pid: str) -> dict:
    path = ANN_DIR / f"{pid}.json"
    if path.exists():
        return json.loads(path.read_text())
    return {"paper": pid, "annotations": []}


def _save_annotations(pid: str, doc: dict) -> None:
    ANN_DIR.mkdir(exist_ok=True)
    path = ANN_DIR / f"{pid}.json"
    tmp = path.with_suffix(".json.part")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------- operations


def snap(pid: str, page: int, box: list[float], item_type: str) -> dict:
    """Characters whose centre lies inside ``box`` on ``page`` → regions and text."""
    pdf = pdf_text(pid)
    if not 0 <= page < len(pdf.pages):
        raise BadRequest("no such page")
    x0, y0, x1, y1 = min(box[0], box[2]), min(box[1], box[3]), max(box[0], box[2]), max(box[1], box[3])
    start = pdf.page_start[page]
    end = pdf.page_start[page + 1] if page + 1 < len(pdf.page_start) else len(pdf)
    idx = []
    for i in range(start, end):
        if not visible(pdf, i):
            continue
        b = pdf.box[i]
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        if x0 <= cx <= x1 and y0 <= cy <= y1:
            idx.append(i)
    if not idx:
        return {"regions": [], "text": ""}
    regions = char_regions(pdf, idx, merge=item_type != "citation")
    out, prev = [], None
    for i in idx:
        if prev is not None and i != prev + 1:
            out.append(" ")
        out.append(pdf.chars[i])
        prev = i
    return {"regions": regions, "text": re.sub(r"\s+", " ", "".join(out)).strip()}


def _ref_anchor(gold: dict, rid: str) -> dict:
    r = next((r for r in gold["references"] if r["id"] == rid), None)
    if r is None:
        raise BadRequest(f"unknown reference {rid}")
    return {"id": rid, "xml_id": r.get("xml_id"), "text": r["text"][:200]}


def _item_anchor(gold: dict, item_type: str, item_id: str) -> dict:
    if item_type == "citation":
        c = next((c for c in gold["citations"] if c["id"] == item_id), None)
        if c is None:
            raise BadRequest(f"unknown citation {item_id}")
        return {"type": "citation", "id": item_id, "text": c["text"], "regions": c["regions"],
                "targets": [_ref_anchor(gold, t) for t in c["targets"] if any(r["id"] == t for r in gold["references"])]}
    if item_type == "reference":
        a = _ref_anchor(gold, item_id)
        r = next(r for r in gold["references"] if r["id"] == item_id)
        return {"type": "reference", **a, "regions": r["regions"]}
    if item_type == "heading":
        m = re.fullmatch(r"h(\d+)", item_id or "")
        if not m or not 1 <= int(m.group(1)) <= len(gold["outline"]):
            raise BadRequest(f"unknown heading {item_id}")
        h = gold["outline"][int(m.group(1)) - 1]
        return {"type": "heading", "id": item_id, "text": h["title"], "level": h["level"], "regions": h.get("regions", [])}
    raise BadRequest(f"bad item type {item_type}")


def _regions(v) -> list[dict]:
    if not isinstance(v, list) or not v:
        raise BadRequest("regions required")
    out = []
    for r in v:
        try:
            out.append({"page": int(r["page"]), "box": [round(float(x), 2) for x in r["box"]][:4]})
        except (KeyError, TypeError, ValueError) as e:
            raise BadRequest("bad region") from e
    return out


def add_annotation(pid: str, body: dict) -> dict:
    gold = _gold(pid)
    kind = body.get("kind")
    note = str(body.get("note") or "").strip()[:2000]
    ann: dict = {"kind": kind}
    if kind == "add":
        t = body.get("type")
        if t not in ITEM_TYPES:
            raise BadRequest("type must be citation, reference or heading")
        ann.update(type=t, regions=_regions(body.get("regions")), text=str(body.get("text") or "")[:2000])
        if t == "citation":
            ann["targets"] = [_ref_anchor(gold, r) for r in body.get("targets") or []]
            if not ann["targets"] and not note:
                raise BadRequest("a citation needs its target reference(s), or a note saying why not")
        if t == "heading":
            ann["level"] = max(1, min(6, int(body.get("level") or 1)))
    elif kind == "retarget":
        item = _item_anchor(gold, "citation", body.get("id"))
        new = [_ref_anchor(gold, r) for r in body.get("targets") or []]
        if not new and not note:
            raise BadRequest("pick the correct reference(s), or explain in a note")
        ann.update(item=item, targets=new)
    elif kind == "flag":
        problem = body.get("problem")
        if problem not in PROBLEMS:
            raise BadRequest(f"problem must be one of {sorted(PROBLEMS)}")
        ann.update(item=_item_anchor(gold, body.get("type"), body.get("id")), problem=problem)
    else:
        raise BadRequest("kind must be add, retarget or flag")
    if note:
        ann["note"] = note
    with _file_lock:
        doc = load_annotations(pid)
        n = max((int(a["id"][1:]) for a in doc["annotations"] if re.fullmatch(r"a\d+", a.get("id", ""))), default=0)
        ann = {"id": f"a{n + 1}", **ann,
               "created": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
               "against": {"gold_builder": gold["provenance"].get("builder"),
                           "pdf_sha256": (gold["provenance"].get("sha256") or {}).get("pdf")}}
        doc["annotations"].append(ann)
        _save_annotations(pid, doc)
    return ann


def delete_annotation(pid: str, aid: str) -> None:
    with _file_lock:
        doc = load_annotations(pid)
        before = len(doc["annotations"])
        doc["annotations"] = [a for a in doc["annotations"] if a.get("id") != aid]
        if len(doc["annotations"]) == before:
            raise BadRequest(f"no annotation {aid}")
        _save_annotations(pid, doc)


def paper_payload(pid: str) -> dict:
    e = _entry(pid)
    report = json.loads((RUNS_DIR / "align" / f"{pid}.report.json").read_text())
    return {
        "gold": _gold(pid),
        "report": {k: report[k] for k in ("passed", "checks", "metrics")},
        "failures": {
            "references": [r for r in report["references"] if not r["ok"]],
            "citations": [c for c in report["citations"] if c["status"] != "ok"],
            "headings": [h for h in report["headings"] if h["status"] != "ok"],
        },
        "entry": {k: e.get(k) for k in ("id", "source", "pdf_url", "xml_url", "lang", "tags")},
        "annotations": load_annotations(pid)["annotations"],
        "annotation_status": report.get("annotations", []),
    }


def papers_payload() -> list[dict]:
    out = []
    for pid in entries():
        rp = RUNS_DIR / "align" / f"{pid}.report.json"
        if not rp.exists():
            out.append({"id": pid, "aligned": False})
            continue
        r = json.loads(rp.read_text())
        anns = load_annotations(pid)["annotations"]
        out.append({"id": pid, "aligned": True, "passed": r["passed"], "metrics": r["metrics"],
                    "annotations": len(anns)})
    return out


# ---------------------------------------------------------------- HTTP


class Handler(BaseHTTPRequestHandler):
    server_version = "cite-drill-review"

    def log_message(self, fmt, *args):  # quiet: one line per write only
        if self.command != "GET":
            super().log_message(fmt, *args)

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store" if ctype.startswith("application/json") else "max-age=3600")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status: int = 200) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1_000_000:
            raise BadRequest("body too large")
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError as e:
            raise BadRequest("invalid JSON") from e

    def _route(self, method: str) -> None:
        parts = [unquote(p) for p in urlparse(self.path).path.strip("/").split("/") if p]
        try:
            if method == "GET" and not parts:
                return self._send(200, APP_HTML.read_bytes(), "text/html; charset=utf-8")
            if method == "GET" and parts == ["api", "papers"]:
                return self._json(papers_payload())
            if method == "GET" and len(parts) == 3 and parts[:2] == ["api", "paper"]:
                return self._json(paper_payload(parts[2]))
            if method == "GET" and len(parts) == 3 and parts[0] == "pages":
                m = re.fullmatch(r"(\d+)\.png", parts[2])
                if not m:
                    raise BadRequest("bad page")
                _entry(parts[1])
                return self._send(200, page_png(parts[1], int(m.group(1))).read_bytes(), "image/png")
            if method == "POST" and len(parts) == 4 and parts[:2] == ["api", "paper"] and parts[3] == "snap":
                b = self._body()
                return self._json(snap(parts[2], int(b["page"]), [float(x) for x in b["box"]], b.get("type", "")))
            if method == "POST" and len(parts) == 4 and parts[:2] == ["api", "paper"] and parts[3] == "annotations":
                return self._json(add_annotation(parts[2], self._body()), 201)
            if method == "DELETE" and len(parts) == 5 and parts[:2] == ["api", "paper"] and parts[3] == "annotations":
                _entry(parts[2])
                delete_annotation(parts[2], parts[4])
                return self._json({"deleted": parts[4]})
            self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        except (BadRequest, KeyError, TypeError, ValueError) as e:
            self._json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
        except Exception as e:  # keep the server alive, show the error in the UI
            self._json({"error": f"{type(e).__name__}: {e}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_DELETE(self):
        self._route("DELETE")


def serve(port: int = 8765) -> None:
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"cite-drill review: http://127.0.0.1:{port}/  (annotations → {ANN_DIR})  Ctrl-C to stop")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
