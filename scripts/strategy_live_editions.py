#!/usr/bin/env python3
"""Signals of the live-published Cycle Monitor editions (after the last retro edition).

    python scripts/strategy_live_editions.py            # every live edition on the site

The retro editions (data/retro/<date>/) keep their inputs, so strategy_extract.py
re-runs the model on them. The editions the weekly job published live since then
kept only their page. This script reads what each page published, as published:

* FX engines - the page's FX scorecard chart is the only place the full 23-currency
  table appears. Each bar is read off the PNG embedded in the page: the five
  stacked engines (carry, cycle, valuation, momentum, penalty) and the total
  diamond, against the chart's own zero line and grid spacing. Precision is
  about +-0.01 for the total and +-0.02 for an engine (a segment thinner than
  the bar edge reads as 0). The currency order under the bars is in
  data/strategy/live/fx_chart_labels.json. For a new edition it is read off the chart's
  tick labels by matching them against the labels of the charts already read (same
  renderer and font, so a label repeats pixel for pixel), and saved there. The read is
  rejected unless every label matches clearly and the totals fall in that order.
* Curve calls and context verdicts - the page's HTML tables.
* Crosses and play text - the page text, used to check the chart read.

Output: data/strategy/live/{fx,curves,crosses,clock,context,plays}.csv and the charts under
data/strategy/live/charts/ for audit.
"""
from __future__ import annotations

import base64
import html
import io
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from cycle_analyzer.universe import COUNTRIES  # noqa: E402

OUT = ROOT / "data" / "strategy" / "live"
SITE = "https://zembihf.xyz/research/cycle"
LAST_RETRO = "2026-09-13"
NAME2CC = {c.name: cc for cc, c in COUNTRIES.items()}
CCY2CC = {c.ccy: cc for cc, c in COUNTRIES.items()}

# ----------------------------------------------------------------------------- chart reader
ENGINES = {"carry": "#2a78d6", "cycle": "#eb6834", "valuation": "#1baf7a",
           "momentum": "#eda100", "penalty": "#e87ba4"}          # cycle_analyzer/charts.py
EDGE_PX = 0.8 / 72 * 150                                           # bar edge: 0.8pt at 150 dpi


def _rgb(h: str) -> np.ndarray:
    return np.array([int(h[i:i + 2], 16) for i in (1, 3, 5)], float)


ENG_RGB = {k: _rgb(v) for k, v in ENGINES.items()}
INK, GRID, BASE = _rgb("#0b0b0b"), _rgb("#e1e0d9"), _rgb("#c3c2b7")


def _near(a, c, tol):
    return np.sqrt(((a - c) ** 2).sum(-1)) < tol


def _runs(idx):
    out = []
    for r in idx:
        if out and r - out[-1][-1] <= 1:
            out[-1].append(r)
        else:
            out.append([r])
    return out


def _slots(a: np.ndarray, n: int) -> tuple[np.ndarray, float]:
    """x centre of each bar slot, from the vertical gridlines (a bar can hide its gridline)."""
    H, W, _ = a.shape
    gr = _near(a, GRID, 6)
    vx = np.array([np.mean(r) + .5 for r in _runs([x for x in range(W) if gr[:, x].sum() > .25 * H])])
    sp = float(np.median(np.diff(vx)))
    k = np.round((vx - vx[0]) / sp)
    x0, sp = np.polyfit(k, vx, 1)[::-1]
    return x0 + sp * np.arange(n), float(sp)


def read_fx_chart(png: bytes, n: int) -> list[dict]:
    a = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(float)
    H, W, _ = a.shape
    br = _near(a, BASE, 12).sum(1)
    z = int(np.argmax(br))
    zr = [r for r in range(z - 3, z + 4) if br[r] > 0.5 * br[z]]
    zero = (min(zr) + max(zr) + 1) / 2
    gr = _near(a, GRID, 6)
    hy = np.array([np.mean(r) + .5 for r in _runs([r for r in range(H) if gr[r].sum() > .35 * W])])
    ppu = float(np.median(np.diff(hy)))                    # pixels per score unit (grid step 1)
    xs, sp = _slots(a, n)
    lab = np.zeros((H, W), int)
    for i, c in enumerate(ENG_RGB.values(), 1):
        lab[_near(a, c, 30)] = i
    names = list(ENG_RGB)
    bars = []
    for xc in xs:
        reads, ends = [], []
        for x in (int(round(xc - 0.245 * sp)), int(round(xc + 0.245 * sp))):   # clear of the diamond
            col, seg = lab[:, x], dict.fromkeys(names, 0.0)
            for step in (-1, +1):
                r = int(zero - 0.5) if step < 0 else int(zero + 0.5)
                gap, end, pieces = 0, r, []
                while 0 <= r < H:
                    v = col[r]
                    if v:
                        if not pieces or pieces[-1][0] != v or gap:
                            pieces.append([v, 0])
                        pieces[-1][1] += 1
                        gap, end = 0, r
                    else:
                        gap += 1
                        if gap > 4:
                            break
                    r += step
                for v, cnt in pieces:
                    seg[names[v - 1]] += -step * (cnt + EDGE_PX) / ppu
                ends.append(end)
            reads.append(seg)
        eng = {e: float(np.mean([s[e] for s in reads])) for e in names}
        lo, hi = min(ends + [int(zero)]) - 12, max(ends + [int(zero)]) + 12
        rows = np.where(_near(a[lo:hi, int(xc) - 5:int(xc) + 6, :], INK, 60).any(1))[0] + lo
        total = (zero - (rows.min() + rows.max() + 1) / 2) / ppu if len(rows) else float("nan")
        bars.append(dict(total=round(float(total), 3), **{e: round(v, 3) for e, v in eng.items()}))
    return bars


# ----------------------------------------------------------------------------- tick labels
def label_crops(png: bytes, n: int) -> list[np.ndarray]:
    """The tick label under each bar slot, as ink intensity (the bottom text band of the chart)."""
    a = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(float)
    g = a.mean(2)
    bg = np.median(g)
    band = _runs([r for r in range(g.shape[0]) if (g[r] < bg - 60).sum() > 20])[-1]
    top, bot = band[0] - 3, band[-1] + 4
    xs, sp = _slots(a, n)
    return [(bg - g[top:bot, int(round(x - sp / 2)):int(round(x + sp / 2))]).clip(0) for x in xs]


def _match(c: np.ndarray, t: np.ndarray) -> float:
    h, w = min(c.shape[0], t.shape[0]), min(c.shape[1], t.shape[1])
    best = -1.0
    for dy in range(-2, 3):
        for dx in range(-4, 5):
            A = np.roll(np.roll(c, dy, 0), dx, 1)[:h, :w]
            B = t[:h, :w]
            den = np.sqrt((A * A).sum() * (B * B).sum())
            if den:
                best = max(best, float((A * B).sum() / den))
    return best


def read_labels(png: bytes, known: dict[str, str], n: int = 23) -> list[str]:
    """Currency order of a new chart, by matching its tick labels against the labels of the
    charts already read (same renderer, font and size, so a label's pixels repeat exactly).
    Raises unless every label matches one currency clearly and all are distinct."""
    T: dict[str, list[np.ndarray]] = {}
    for d, lab in known.items():
        f = OUT / "charts" / f"fx_{d}.png"
        if f.exists():
            for ccy, c in zip(lab.split(), label_crops(f.read_bytes(), n)):
                T.setdefault(ccy, []).append(c)
    if len(T) < n:
        raise RuntimeError(f"label templates cover {len(T)} currencies, need {n}")
    out = []
    for i, c in enumerate(label_crops(png, n)):
        sc = sorted(((max(_match(c, t) for t in v), k) for k, v in T.items()), reverse=True)
        (s1, k1), (s2, _) = sc[0], sc[1]
        if s1 < 0.80 or s1 - s2 < 0.05:
            raise RuntimeError(f"tick label {i + 1} unclear: {k1} {s1:.2f}, next {s2:.2f}")
        out.append(k1)
    if len(set(out)) != n:
        raise RuntimeError(f"tick labels not distinct: {out}")
    return out


def chart_png(page: str) -> bytes:
    for m in re.finditer(r'<img[^>]*src="data:image/png;base64,([^"]+)"[^>]*>', page):
        if 'alt="FX scorecard"' in m.group(0):
            return base64.b64decode(m.group(1))
    raise RuntimeError("no FX scorecard chart on the page")


# ----------------------------------------------------------------------------- page parsing
def fetch(d: str) -> str:
    cache = OUT / "pages" / f"{d}.html"
    if cache.exists():
        return cache.read_text()
    for url in (f"{SITE}/archive/{d}.html", f"{SITE}/latest.html"):   # the newest is not archived yet
        r = subprocess.run(["curl", "-sS", "--fail", "-m", "120", url], capture_output=True)
        t = r.stdout.decode()
        m = re.search(r'name="report-date" content="([^"]+)"', t)
        if not r.returncode and m and m.group(1) == d:
            return t
    raise RuntimeError(f"no live page for {d}")


def live_dates() -> list[str]:
    t = subprocess.run(["curl", "-sS", "--fail", "-m", "60", f"{SITE}/index.html"],
                       capture_output=True).stdout.decode()
    ds = set(re.findall(r"(20\d\d-\d\d-\d\d)\.html", t))
    t2 = subprocess.run(["curl", "-sS", "--fail", "-m", "120", f"{SITE}/latest.html"],
                        capture_output=True).stdout.decode()
    m = re.search(r'name="report-date" content="([^"]+)"', t2)
    if m:
        ds.add(m.group(1))
    return sorted(d for d in ds if d > LAST_RETRO)


def tables(page: str) -> list[list[list[str]]]:
    s = re.sub(r'src="data:image[^"]+"', "", page)
    out = []
    for m in re.finditer(r"<table.*?</table>", s, flags=re.S):
        out.append([[html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
                     for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, flags=re.S)]
                    for r in re.findall(r"<tr.*?</tr>", m.group(0), flags=re.S)])
    return out


def text(page: str) -> str:
    s = re.sub(r'src="data:image[^"]+"', "", page)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s)))


def num(s: str) -> float:
    return float(s.replace("−", "-").replace("pp", "").replace("σ", "").replace("m", "").replace("+", ""))


def one(d: str, labels: list[str]) -> dict:
    page = fetch(d)
    png = chart_png(page)
    (OUT / "charts").mkdir(parents=True, exist_ok=True)
    (OUT / "charts" / f"fx_{d}.png").write_bytes(png)
    bars = read_fx_chart(png, len(labels))
    fx = pd.DataFrame(bars)
    fx.insert(0, "ccy", labels)
    fx.insert(0, "rank", range(1, len(labels) + 1))
    fx.insert(0, "edition", d)
    fx["cc"] = fx.ccy.map(CCY2CC)
    tot = fx.total.values
    if not np.all(np.diff(tot) <= 0.012):
        raise RuntimeError(f"{d}: chart totals not in label order: {tot.round(2)}")
    fx["engines_sum"] = fx[list(ENGINES)].sum(axis=1).round(3)

    t = text(page)
    crosses = [(d, m[1], m[2], float(m[3])) for m in
               re.finditer(r"Long ([A-Z]{3}) / short ([A-Z]{3}) — edge ([+-][\d.]+)\.", t)][:3]
    checks = []
    for m in re.finditer(r"([A-Z]{3}): carry ([+-][\d.]+), cycle ([+-][\d.]+)", t):
        r = fx[fx.ccy == m[1]]
        if len(r):
            checks.append((d, m[1], "carry", float(m[2]), float(r.carry.iloc[0])))
            checks.append((d, m[1], "cycle", float(m[3]), float(r.cycle.iloc[0])))
    m = re.search(r"Worked example — ([A-Z]{3}), this month's top score \(([+-][\d.]+)\)", t)
    if m:
        checks.append((d, m[1], "total", float(m[2]), float(fx[fx.ccy == m[1]].total.iloc[0])))

    verdict = {}
    curves, clock, context = [], [], []
    for tb in tables(page):
        h = tb[0]
        if h[:5] == ["Economy", "Bloc", "Growth z", "Infl z", "Phase"]:
            for r in tb[1:]:
                clock.append(dict(edition=d, cc=NAME2CC.get(r[0], r[0]), bloc=r[1], growth_z=num(r[2]),
                                  infl_z=num(r[3]), phase=r[4], heading=r[5], eta=r[6]))
        if h[:2] == ["Economy", "Variable"]:
            for r in tb[1:]:
                context.append(dict(edition=d, cc=NAME2CC.get(r[0], r[0]), variable=r[1], stretch=r[2],
                                    turning=r[3], retraced=r[4], context=r[5], verdict=r[6]))
                if r[1] == "curve slope" and r[0] in NAME2CC:
                    verdict[NAME2CC[r[0]]] = r[6].upper().replace(" ", "_")
        if h[:2] == ["Economy", "Slope"]:
            for r in tb[1:]:
                call, stars = (r[5].split(" ") + [""])[:2]
                curves.append(dict(edition=d, cc=NAME2CC[r[0]], slope=num(r[1]), slope_z=num(r[2]),
                                   half_life=num(r[3]), phase=r[4], call=call, stars=stars.count("★")))
    for c in curves:
        c["verdict"] = verdict.get(c["cc"], "NONE")
    plays = [html.unescape(m) for m in re.findall(r'<div class="rank">PLAY \d</div><h3>(.*?)</h3>', page)]
    return dict(fx=fx, curves=curves, crosses=crosses, checks=checks, clock=clock, context=context,
                plays=[dict(edition=d, n=i + 1, play=x) for i, x in enumerate(plays)])


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    lf = OUT / "fx_chart_labels.json"
    meta = json.loads(lf.read_text())
    labels = meta["labels"]
    dates = [d for d in (sys.argv[1:] or live_dates())]
    fx, cv, cr, ck, cl, cx, pl = [], [], [], [], [], [], []
    for d in dates:
        if d not in labels:                    # a new edition: read its tick labels off the chart
            png = chart_png(fetch(d))
            (OUT / "charts").mkdir(parents=True, exist_ok=True)
            (OUT / "charts" / f"fx_{d}.png").write_bytes(png)      # kept for a manual check if the read fails
            lab = read_labels(png, labels)
            labels[d] = " ".join(lab)
            meta.setdefault("auto_read", []).append(d)
            lf.write_text(json.dumps(meta, indent=1) + "\n")
            print(f"{d}: tick labels read from the chart: {labels[d]}")
        r = one(d, labels[d].split())
        fx.append(r["fx"]); cv += r["curves"]; cr += r["crosses"]; ck += r["checks"]
        cl += r["clock"]; cx += r["context"]; pl += r["plays"]
        print(d, "top", r["fx"].ccy.head(6).tolist(), "| crosses", [f"{a}/{b}" for _, a, b, _ in r["crosses"]])
    pd.concat(fx).to_csv(OUT / "fx.csv", index=False)
    pd.DataFrame(cv).to_csv(OUT / "curves.csv", index=False)
    pd.DataFrame(cr, columns=["edition", "long", "short", "edge"]).to_csv(OUT / "crosses.csv", index=False)
    pd.DataFrame(cl).to_csv(OUT / "clock.csv", index=False)
    pd.DataFrame(cx).to_csv(OUT / "context.csv", index=False)
    pd.DataFrame(pl).to_csv(OUT / "plays.csv", index=False)
    ck = pd.DataFrame(ck, columns=["edition", "ccy", "engine", "page_text", "chart_read"])
    ck["diff"] = (ck.chart_read - ck.page_text).round(3)
    ck.to_csv(OUT / "chart_checks.csv", index=False)
    print(f"chart vs page text: {len(ck)} checks, max |diff| {ck['diff'].abs().max():.3f}")


if __name__ == "__main__":
    main()
