"""Download a paper's source XML and PDF into the cache and check their sha256.

Files land in ``<cache>/papers/<id>/source.xml`` and ``paper.pdf``. When the manifest
entry carries ``sha256`` the downloaded bytes must match; otherwise the hashes are
returned so the caller can record them.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import httpx

from ..manifest import Entry
from ..paths import paper_cache

USER_AGENT = "cite-drill/0.1 (citation benchmark; +https://github.com/ChihshengJ/cite-drill)"


class FetchError(RuntimeError):
    pass


@dataclass
class PaperFiles:
    xml: Path
    pdf: Path
    sha256: dict[str, str]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _check_kind(kind: str, data: bytes, url: str) -> None:
    head = data[:1024].lstrip()
    if kind == "pdf" and not data.startswith(b"%PDF"):
        raise FetchError(f"{url}: expected a PDF, got {head[:60]!r}")
    if kind == "xml" and not (head.startswith(b"<?xml") or head.startswith(b"<!DOCTYPE article") or head.startswith(b"<article")):
        raise FetchError(f"{url}: expected JATS XML, got {head[:60]!r}")


def _download(client: httpx.Client, url: str, dest: Path, kind: str) -> None:
    try:
        r = client.get(url)
    except httpx.HTTPError as e:
        raise FetchError(f"{url}: {type(e).__name__}: {e}") from e
    if r.status_code != 200:
        raise FetchError(f"{url}: HTTP {r.status_code}")
    _check_kind(kind, r.content, url)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(r.content)
    tmp.replace(dest)


def fetch(entry: Entry, client: httpx.Client | None = None, force: bool = False) -> PaperFiles:
    d = paper_cache(entry["id"])
    d.mkdir(parents=True, exist_ok=True)
    targets = {"xml": d / "source.xml", "pdf": d / "paper.pdf"}
    own = client is None
    client = client or httpx.Client(follow_redirects=True, timeout=120, headers={"User-Agent": USER_AGENT})
    try:
        for kind, dest in targets.items():
            if force or not dest.exists():
                _download(client, entry[f"{kind}_url"], dest, kind)
    finally:
        if own:
            client.close()
    hashes = {k: sha256_file(p) for k, p in targets.items()}
    expected = entry.get("sha256") or {}
    for k, want in expected.items():
        if want and hashes[k] != want:
            raise FetchError(f"{entry['id']}: {k} sha256 mismatch (manifest {want[:12]}…, got {hashes[k][:12]}…)")
    return PaperFiles(xml=targets["xml"], pdf=targets["pdf"], sha256=hashes)


def cached(entry: Entry) -> PaperFiles:
    """Files already in the cache (no network)."""
    d = paper_cache(entry["id"])
    xml, pdf = d / "source.xml", d / "paper.pdf"
    if not (xml.exists() and pdf.exists()):
        raise FetchError(f"{entry['id']}: not in cache; run `cite-drill fetch {entry['id']}` first")
    return PaperFiles(xml=xml, pdf=pdf, sha256={"xml": sha256_file(xml), "pdf": sha256_file(pdf)})
