"""Fuzzy local alignment of a short normalised string (a paragraph, a reference) to a
long one (the whole PDF).

Seed and chain, in the spirit of ScienceBeam's Smith-Waterman alignment but fast
enough for whole papers in Python:

1. exact k-mer seeds between the unit and the PDF stream (k-mer index on the PDF);
2. seeds on one diagonal form runs (a substitution keeps the run, an insertion or
   deletion starts a new one); the longest run is the anchor;
3. the parts of the unit left of / right of the anchor are aligned recursively in the
   PDF stretches before / after it, trying the anchor's neighbourhood first: this keeps
   the result monotone and is how a paragraph split by a page break, a figure caption
   or a footnote block is followed across the insertion;
4. small gaps between runs are filled with a Levenshtein alignment.

The result maps every unit character to a PDF stream position (or -1).
"""

from __future__ import annotations

import bisect
from collections import defaultdict
from dataclasses import dataclass

from rapidfuzz.distance import Levenshtein


@dataclass
class Alignment:
    mapping: list[int]  # unit index → stream index, -1 when unmatched
    score: float  # fraction of unit chars mapped to an equal stream char
    seed_score: float = 0.0  # fraction covered by exact k-mer seeds alone (before gap filling)

    @property
    def span(self) -> tuple[int, int] | None:
        js = [j for j in self.mapping if j >= 0]
        return (min(js), max(js) + 1) if js else None


class Matcher:
    def __init__(self, stream: str, k: int = 10, max_occ: int = 40) -> None:
        self.s = stream
        self.k = k
        self.max_occ = max_occ
        idx: dict[str, list[int]] = defaultdict(list)
        for j in range(len(stream) - k + 1):
            idx[stream[j:j + k]].append(j)
        self.idx = idx

    # ------------------------------------------------------------ public
    def align(self, u: str, lo: int = 0, hi: int | None = None, reach: int = 20000,
              ragged: bool = True) -> Alignment:
        """``ragged``: also align short unseeded ends of the unit (off for references,
        where a ragged end would spill into the neighbouring entry)."""
        hi = len(self.s) if hi is None else hi
        m = [-1] * len(u)
        if not u:
            return Alignment(m, 0.0)
        if len(u) < self.k * 2:
            self._short(u, lo, hi, m)
            seeded = sum(1 for j in m if j >= 0)
        else:
            self._chain(u, 0, len(u), lo, hi, m, reach, depth=0)
            seeded = sum(1 for j in m if j >= 0)
            self._fill(u, m, lo, hi, ragged)
        score = sum(1 for i, j in enumerate(m) if j >= 0 and self.s[j] == u[i]) / len(u)
        return Alignment(m, score, seeded / len(u))

    def find_all(self, u: str, lo: int = 0, hi: int | None = None) -> list[int]:
        hi = len(self.s) if hi is None else hi
        out, j = [], self.s.find(u, lo, hi)
        while j >= 0:
            out.append(j)
            j = self.s.find(u, j + 1, hi)
        return out

    def seed_coverage(self, u: str, lo: int, hi: int) -> float:
        """Cheap similarity: fraction of the unit's k-mers found in [lo, hi)."""
        k = self.k
        if len(u) < k or hi <= lo:
            return 0.0
        hits = 0
        for i in range(len(u) - k + 1):
            ps = self.idx.get(u[i:i + k])
            if ps:
                a = bisect.bisect_left(ps, lo)
                if a < len(ps) and ps[a] < hi - k + 1:
                    hits += 1
        return hits / (len(u) - k + 1)

    # ------------------------------------------------------------ internals
    def _short(self, u: str, lo: int, hi: int, m: list[int]) -> None:
        hits = self.find_all(u, lo, hi)
        if hits:
            j = hits[0]
            for t in range(len(u)):
                m[t] = j + t

    def _seeds(self, u: str, i0: int, i1: int, lo: int, hi: int) -> list[tuple[int, int, bool]]:
        """(i, j, unique): ``unique`` when the k-mer occurs once in the window."""
        k, out = self.k, []
        for i in range(i0, i1 - k + 1):
            ps = self.idx.get(u[i:i + k])
            if not ps or len(ps) > self.max_occ:
                continue
            a = bisect.bisect_left(ps, lo)
            b = bisect.bisect_left(ps, hi - k + 1)
            for j in ps[a:b]:
                out.append((i, j, b - a == 1))
        return out

    def _runs(self, seeds: list[tuple[int, int, bool]]) -> list[tuple[int, int, int, int]]:
        """Group seeds into runs on one diagonal: (first_i, last_i, diagonal, n_unique).

        A gap of up to k+1 on the same diagonal is a substitution and stays in the run;
        an insertion or deletion shifts the diagonal and starts a new run."""
        k = self.k
        runs = []
        for d, i, uq in sorted((j - i, i, uq) for i, j, uq in seeds):
            if runs and runs[-1][2] == d and i - runs[-1][1] <= k + 1:
                runs[-1][1] = i
                runs[-1][3] += uq
            else:
                runs.append([i, i, d, int(uq)])
        return [tuple(r) for r in runs]

    def _chain(self, u: str, i0: int, i1: int, lo: int, hi: int, m: list[int], reach: int,
               depth: int, anchor: int | None = None) -> None:
        k = self.k
        if i1 - i0 < k or hi - lo < k or depth > 400:
            return
        piece = i1 - i0
        best = self._best_run(self._seeds(u, i0, i1, lo, hi), piece)
        if anchor is not None and best is not None:
            # prefer the continuation near the neighbouring run's diagonal, unless the
            # wider window holds a clearly better match (a short echo of the text, e.g. a
            # figure title, can sit right next to the anchor)
            span = 2 * piece + 64
            llo, lhi = max(lo, i0 + anchor - span), min(hi, i1 + anchor + span)
            local = self._best_run(self._seeds(u, i0, i1, llo, lhi), piece)
            if local is not None and local[3] * 1.5 >= best[3]:
                best = local
        if best is None:
            return
        fi, li, d, _ = best
        for i in range(fi, li + k):
            if m[i] == -1:
                m[i] = i + d
        self._chain(u, i0, fi, max(lo, fi + d - reach), fi + d, m, reach, depth + 1, d)
        self._chain(u, li + k, i1, li + k + d, min(hi, li + k + d + reach), m, reach, depth + 1, d)

    def _best_run(self, seeds: list[tuple[int, int, bool]], piece: int):
        if not seeds:
            return None
        runs = self._runs(seeds)
        # 1. where is the unit? vote over diagonals with the distinctive (unique) seeds of
        #    all runs, so one long run in a paragraph that repeats a sentence of this one
        #    cannot outvote the place where most of the unit actually is
        bucket = 256
        votes: dict[int, float] = defaultdict(float)
        for fi, li, d, uq in runs:
            votes[d // bucket] += uq + 0.01 * (li - fi + 1)
        best_b = max(votes, key=lambda b: (votes[b] + 0.5 * (votes.get(b - 1, 0) + votes.get(b + 1, 0)), -b))
        near = [r for r in runs if abs(r[2] // bucket - best_b) <= 1]
        # 2. the anchor: the most distinctive run there (text repeated nearby — a shared
        #    publisher line, a corporate author, the same edited volume — must not win)
        fi, li, d, uq = max(near, key=lambda r: (r[3], r[1] - r[0], -r[0]))
        covered = li - fi + self.k
        # a real anchor, not a stray k-mer: ≥ 3 seeds' worth, or most of a short piece
        if covered < self.k + 2 and covered < 0.6 * piece:
            return None
        # strength of the located region (for comparing two windows)
        strength = sum(r[3] + 0.01 * (r[1] - r[0] + 1) for r in near)
        return fi, li, d, strength

    def _fill(self, u: str, m: list[int], lo: int, hi: int, ragged: bool = True) -> None:
        n = len(u)
        anchors = [i for i in range(n) if m[i] >= 0]
        if not anchors:
            return
        # interior gaps
        for a, b in zip(anchors, anchors[1:]):
            if b - a <= 1:
                continue
            ja, jb = m[a], m[b]
            gu, gn = u[a + 1:b], self.s[ja + 1:jb]
            # only local repairs: Levenshtein over long unrelated stretches matches by chance
            if gn and len(gu) <= 60 and len(gn) <= 1.5 * len(gu) + 12:
                self._opcodes(gu, gn, a + 1, ja + 1, m)
        if not ragged:
            return
        # ragged ends (only short ones: long ones would have been seeded)
        first, last = anchors[0], anchors[-1]
        if 0 < first <= 40:
            j0 = m[first]
            w0 = max(lo, j0 - first - 8)
            self._opcodes(u[:first], self.s[w0:j0], 0, w0, m)
        if 0 < n - 1 - last <= 40:
            j1 = m[last] + 1
            w1 = min(hi, j1 + (n - 1 - last) + 8)
            self._opcodes(u[last + 1:], self.s[j1:w1], last + 1, j1, m)

    @staticmethod
    def _opcodes(gu: str, gn: str, ou: int, on: int, m: list[int]) -> None:
        if not gu or not gn:
            return
        for tag, a0, a1, b0, _b1 in Levenshtein.opcodes(gu, gn):
            if tag == "equal":
                for t in range(a1 - a0):
                    if m[ou + a0 + t] == -1:
                        m[ou + a0 + t] = on + b0 + t
