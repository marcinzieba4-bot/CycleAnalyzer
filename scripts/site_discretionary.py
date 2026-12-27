#!/usr/bin/env python3
"""Build (and optionally deploy) the Discretionary AI Strategies section of zembihf.xyz.

    python scripts/site_discretionary.py            # build into reports/site_discretionary/
    python scripts/site_discretionary.py --deploy   # build, back up what it replaces, upload, invalidate

Layout on the site (planned for several strategies):

    /discretionary-ai/                         hub: strategy picker, cards, comparison table
    /data/discretionary-ai/registry.json       one entry per strategy; the hub renders from it, so a
                                               new strategy is added by upserting its entry and
                                               uploading its pages - the hub needs no rebuild
    /data/discretionary-ai/<id>.json           that strategy's live state
    /discretionary-ai/<id>/now/index.html      What is on now: signals, positions, performance, indicators
    /discretionary-ai/<id>/strategy/index.html the strategy document
    /discretionary-ai/<id>/backtest/index.html backtest statistics and charts
    /discretionary-ai/<id>/trades/index.html   full trade logs
    /discretionary-ai/<id>/data/*              CSV / JSON downloads

The hub keeps the site's own header and footer: at deploy it is rebuilt from the page currently
on the site, with only <main> replaced. This script builds CycleCarry's pages from
data/strategy/live/state.json (scripts/strategy_live.py) and reports/strategy/CYCLECARRY.md.
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import markdown
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
LIVE = ROOT / "data" / "strategy" / "live"
BUILD = ROOT / "reports" / "site_discretionary"
DOC = ROOT / "reports" / "strategy" / "CYCLECARRY.md"
BUCKET, PREFIX, DIST = "s3bucketmz", "veerock-site/static", "E15IJW4438D21G"
HTML_H = {"ContentType": "text/html; charset=utf-8", "CacheControl": "public, max-age=60, must-revalidate"}
SID = "cyclecarry"
BASE = f"/discretionary-ai/{SID}"
TABS = [("now", "What is on now"), ("strategy", "Strategy"), ("backtest", "Backtest"), ("trades", "Trades")]
MINUS = "−"


# ----------------------------------------------------------------------------- formatting
def e(x) -> str:
    return html.escape(str(x), quote=True)


def sg(x, nd=2, unit="%"):
    if x is None or (isinstance(x, float) and x != x):
        return "—"
    s = f"{abs(x):.{nd}f}{unit}"
    if round(abs(x), nd) == 0:
        return s
    return ("+" if x > 0 else MINUS) + s


def cls(x):
    return "" if x is None else ("pos" if x > 0 else ("neg" if x < 0 else ""))


def num(x, nd=2):
    return "—" if x is None else f"{x:.{nd}f}".replace("-", MINUS)


def day(s: str, year=True) -> str:
    d = pd.Timestamp(s)
    return d.strftime("%-d %b %Y") if year else d.strftime("%-d %b")


def dow(s: str) -> str:
    return pd.Timestamp(s).strftime("%a %-d %b")


CCY_NAME = {"USD": "US dollar", "EUR": "euro", "JPY": "yen", "GBP": "sterling", "CAD": "Canadian dollar",
            "AUD": "Australian dollar", "CHF": "Swiss franc", "SEK": "Swedish krona", "NOK": "Norwegian krone",
            "NZD": "NZ dollar", "CNY": "renminbi", "INR": "rupee", "BRL": "real", "MXN": "Mexican peso",
            "ZAR": "rand", "TRY": "lira", "PLN": "zloty", "HUF": "forint", "CZK": "koruna", "IDR": "rupiah",
            "KRW": "won", "CLP": "Chilean peso", "COP": "Colombian peso", "THB": "baht"}
CC_NAME = {"US": "United States", "XM": "Euro area", "JP": "Japan", "GB": "United Kingdom", "CA": "Canada",
           "AU": "Australia", "CH": "Switzerland", "SE": "Sweden", "NO": "Norway", "NZ": "New Zealand",
           "CN": "China", "IN": "India", "BR": "Brazil", "MX": "Mexico", "ZA": "South Africa", "TR": "Türkiye",
           "PL": "Poland", "HU": "Hungary", "CZ": "Czechia", "ID": "Indonesia", "KR": "Korea", "CL": "Chile",
           "CO": "Colombia", "TH": "Thailand"}


# ----------------------------------------------------------------------------- shared page shell
CSS = """
:root{color-scheme:light;--bg:#ffffff;--panel:#fbfbf8;--ink:#12122a;--ink2:#565b78;--faint:#8b90ab;--line:#e5e5ee;
--gold:#9a6f12;--gold2:#c9a961;--fx:#2a78d6;--cv:#1baf7a;--pos:#15803d;--neg:#dc2626;--warn:#b45309;
--sans:'Inter',system-ui,-apple-system,sans-serif;--serif:'Playfair Display',Georgia,serif;--mono:ui-monospace,SFMono-Regular,Menlo,monospace}
*{box-sizing:border-box}
html,body{background:var(--bg)}
body{color:var(--ink);font-family:var(--sans);line-height:1.55;margin:0;font-size:15px;-webkit-text-size-adjust:100%}
.wrap{max-width:1120px;margin:0 auto;padding:22px max(16px,env(safe-area-inset-left,0px)) 56px}
.topnav{border-bottom:1px solid var(--line);background:#fff;position:sticky;top:0;z-index:5}
.topnav .in{max-width:1120px;margin:0 auto;padding:10px 16px;display:flex;gap:14px;align-items:center;flex-wrap:wrap}
.topnav a{color:var(--ink2);text-decoration:none;font-size:13.5px;font-weight:600;padding:5px 11px;border-radius:999px;border:1px solid transparent}
.topnav a:hover{border-color:var(--line);color:var(--ink)}
.topnav a.on{background:var(--gold);color:#fff}
.topnav .brand{font-family:var(--serif);font-weight:700;font-size:16px;color:var(--ink);padding:0;margin-right:6px}
.topnav .brand span{color:var(--gold)}
html.embedded .topnav{display:none}
html.embedded .wrap{max-width:none;padding:6px 0 40px}
h1,h2,h3{line-height:1.2;margin:0;text-wrap:balance}
h1{font-family:var(--serif);font-size:30px;font-weight:700}
h2{font-family:var(--serif);font-size:22px;font-weight:700;margin:40px 0 6px}
h3{font-size:15px;font-weight:700;margin:22px 0 8px}
p{margin:8px 0;max-width:78ch}
.eyebrow{font-size:11.5px;letter-spacing:.12em;text-transform:uppercase;color:var(--gold);font-weight:700;margin-bottom:6px;display:flex;align-items:center;gap:8px}
.eyebrow:before{content:"";width:22px;height:1px;background:var(--gold)}
.sub{color:var(--ink2);font-size:14px}
.note{color:var(--faint);font-size:12.5px}
.grid{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
.grid2{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(320px,1fr))}
.tile{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px;min-width:0}
.tile .k{font-size:11px;letter-spacing:.07em;text-transform:uppercase;color:var(--ink2);font-weight:600}
.tile .v{font-family:var(--serif);font-size:25px;font-weight:700;font-variant-numeric:tabular-nums;margin-top:2px}
.tile .s{font-size:12px;color:var(--ink2);font-variant-numeric:tabular-nums}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:12px 0;min-width:0}
.action{border:1px solid var(--gold2);background:linear-gradient(180deg,#fffdf6,#fff);border-radius:12px;padding:16px 18px;margin:18px 0}
.action h3{margin:0 0 8px;font-family:var(--serif);font-size:18px}
.action ul{margin:0;padding-left:18px}.action li{margin:6px 0;max-width:none}
.chart{position:relative;height:300px;max-width:100%}.chart.sm{height:230px}.chart.xs{height:200px}
.tscroll{overflow-x:auto;max-width:100%;-webkit-overflow-scrolling:touch}
table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}
th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
th{color:var(--ink2);font-weight:600;font-size:11px;text-transform:uppercase;letter-spacing:.05em;background:#fff;position:sticky;top:0}
td.l,th.l{text-align:left}
tr.hl td{background:#fffaeb}
.pos{color:var(--pos)}.neg{color:var(--neg)}.muted{color:var(--faint)}
.pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11.5px;font-weight:600;border:1px solid var(--line);color:var(--ink2);background:#fff;white-space:nowrap}
.pill.on{color:var(--pos);border-color:var(--pos);background:#f0fdf4}
.pill.off{color:var(--neg);border-color:#f3b4b4;background:#fef2f2}
.pill.warn{color:var(--warn);border-color:#f5cf8e;background:#fffbeb}
.pill.gold{color:var(--gold);border-color:var(--gold2);background:#fffdf6}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12.5px;color:var(--ink2);margin:4px 0 6px}
.legend i{display:inline-block;width:14px;height:3px;border-radius:2px;margin-right:6px;vertical-align:middle}
details{margin:8px 0}summary{cursor:pointer;color:var(--gold);font-weight:600;font-size:13.5px}
.bar{height:8px;border-radius:4px;background:var(--line);position:relative;min-width:80px}
.bar>b{position:absolute;top:0;bottom:0;border-radius:4px}
.doc{max-width:820px}
.doc h1{font-size:34px;margin-bottom:6px}.doc h2{margin-top:34px}.doc h3{font-size:16px}
.doc table{margin:12px 0 16px;font-size:13px}.doc td,.doc th{white-space:normal}
.doc ol,.doc ul{padding-left:22px}.doc li{margin:5px 0;max-width:78ch}
.doc code{font-family:var(--mono);font-size:12.5px;background:#f6f6f9;border-radius:4px;padding:1px 4px}
.doc pre{background:#f6f6f9;border:1px solid var(--line);border-radius:8px;padding:12px;overflow-x:auto}
.doc pre code{background:none;padding:0}
.doc blockquote{border-left:3px solid var(--gold2);margin:12px 0;padding:4px 14px;color:var(--ink2)}
input.filter{font:inherit;font-size:13px;padding:7px 10px;border:1px solid var(--line);border-radius:8px;min-width:220px;max-width:100%}
.dl{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:baseline}.dl a{color:var(--gold);font-weight:600;text-decoration:none;font-size:13.5px}
.heat td{font-size:12px;min-width:44px}
footer.pg{margin-top:44px;border-top:1px solid var(--line);padding-top:12px;color:var(--faint);font-size:12px}
@media (max-width:640px){h1{font-size:24px}h2{font-size:19px}.tile .v{font-size:21px}.chart{height:240px}}
"""

FRAME_JS = """
(function(){
  var inFrame=false;try{inFrame=window.self!==window.top}catch(e){inFrame=true}
  if(inFrame)document.documentElement.classList.add('embedded');
  function post(){if(!inFrame)return;try{parent.postMessage({daiHeight:document.documentElement.scrollHeight,daiPage:location.pathname},location.origin)}catch(e){}}
  window.addEventListener('load',post);
  document.addEventListener('DOMContentLoaded',function(){
    if(window.ResizeObserver){new ResizeObserver(post).observe(document.body)}else{setInterval(post,1000)}
    post();
  });
  document.addEventListener('toggle',post,true);
})();
"""


def shell(title: str, active: str, body: str, data: dict | None = None, charts: str = "") -> str:
    nav = "".join(f'<a href="{BASE}/{k}/index.html" class="{"on" if k == active else ""}">{e(v)}</a>' for k, v in TABS)
    js_data = f"<script>window.D={json.dumps(data, separators=(',', ':'))};</script>" if data is not None else ""
    chart_js = ('<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>'
                f"<script>{CHART_HELPERS}{charts}</script>") if charts else ""
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)} — ZembiHF</title><meta name="description" content="CycleCarry, a Discretionary AI strategy on ZembiHF: {e(title)}.">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&family=Playfair+Display:wght@700&display=swap">
<style>{CSS}</style><script>{FRAME_JS}</script></head><body>
<nav class="topnav"><div class="in"><a class="brand" href="/discretionary-ai/#{SID}/{active}">ZembiHF <span>·</span> CycleCarry</a>{nav}<a href="/discretionary-ai/">All strategies</a></div></nav>
<div class="wrap">{body}
<footer class="pg">CycleCarry is model output from AI-written research, tracked on paper; it is not investment advice. Past and simulated performance is not indicative of future results.</footer>
</div>{js_data}{chart_js}</body></html>"""


CHART_HELPERS = r"""
function C(id,cfg){var el=document.getElementById(id);if(!el||!window.Chart)return;return new Chart(el,cfg)}
var GRID='#eeeef3',TICK='#8b90ab';
function base(yfmt){return{responsive:true,maintainAspectRatio:false,animation:false,interaction:{mode:'index',intersect:false},
 plugins:{legend:{display:false},tooltip:{callbacks:{label:function(c){return ' '+c.dataset.label+': '+(c.parsed.y>0?'+':'')+c.parsed.y.toFixed(2)+(yfmt||'%')}}}},
 scales:{x:{grid:{display:false},ticks:{color:TICK,maxTicksLimit:8,autoSkip:true,maxRotation:0}},y:{grid:{color:GRID},ticks:{color:TICK,callback:function(v){return v+(yfmt||'%')}}}}}}
function line(label,data,color,w,dash){return{label:label,data:data,borderColor:color,backgroundColor:color,borderWidth:w||2,pointRadius:0,tension:0,borderDash:dash||[]}}
"""


def legend(items):
    return '<div class="legend">' + "".join(f'<span><i style="background:{c}"></i>{e(t)}</span>' for t, c in items) + "</div>"


# ----------------------------------------------------------------------------- What is on now
def page_now(S: dict) -> str:
    A, P, POS, SIG, IND = S["asof"], S["performance"], S["positions"], S["signals"], S["indicators"]
    per = {r["label"]: r for r in P["periods"]}
    fx = POS["fx"]
    dol = SIG["dollar"]
    first_live = A["first_live"]

    # --- group open FX tranches by cross
    groups = {}
    for p in fx:
        groups.setdefault((p["long"], p["short"]), []).append(p)
    rows_g = []
    for (lo, sh), ps in groups.items():
        rows_g.append(dict(lo=lo, sh=sh, n=len(ps), first=min(p["entry"] for p in ps), last=max(p["entry"] for p in ps),
                           avg=sum(p["ret"] for p in ps) / len(ps), lo_r=min(p["ret"] for p in ps), hi_r=max(p["ret"] for p in ps),
                           contrib=sum(p["contrib"] for p in ps), notional=sum(p["notional"] for p in ps),
                           to_stop=min(p["to_stop"] for p in ps), lr=ps[0]["long_rank"], sr=ps[0]["short_rank_from_bottom"],
                           keep=all(p["keep"] for p in ps), ps=ps))
    rows_g.sort(key=lambda r: -r["notional"])
    flagged = [r for r in rows_g if not r["keep"]]
    near = min(fx, key=lambda p: p["to_stop"]) if fx else None
    n_tr = len(fx)

    def rank_txt(r, which):
        v = r["lr"] if which == "l" else r["sr"]
        if v is None:
            return '<span class="muted">out</span>'
        ok = v <= 6
        return f'<span class="{"pos" if ok else "neg"}">#{v}</span>'

    tbl = []
    for r in rows_g:
        ft_ = min((p["first_test_entry"] for p in r["ps"] if p["first_test_entry"]), default=None)
        status = ('<span class="pill on">hold</span>' if r["keep"] else
                  f'<span class="pill warn">fails · closes {dow(ft_) if ft_ else "next test"}</span>')
        rng = f'<br><span class="note">{sg(r["lo_r"], 1)} to {sg(r["hi_r"], 1)}</span>' if r["n"] > 1 else ""
        ent = day(r["first"], False) + (f' – {day(r["last"], False)}' if r["last"] != r["first"] else "")
        tbl.append(f'<tr><td><b>{r["lo"]}</b> / {r["sh"]}</td><td>{r["n"]}</td><td>{ent}</td>'
                   f'<td class="{cls(r["avg"])}">{sg(r["avg"])}{rng}</td><td class="{cls(r["contrib"])}">{sg(r["contrib"])}</td>'
                   f'<td>{r["notional"]:.1f}%</td><td>{r["to_stop"]:.1f}pp</td><td>{rank_txt(r, "l")} · {rank_txt(r, "s")}</td><td>{status}</td></tr>')
    det = []
    for p in fx:
        det.append(f'<tr><td>{p["long"]} / {p["short"]}</td><td>{day(p["edition"])}</td><td>{day(p["entry"])}</td><td>{p["days"]}</td>'
                   f'<td class="{cls(p["ret"])}">{sg(p["ret"])}</td><td class="{cls(p["contrib"])}">{sg(p["contrib"], 3)}</td>'
                   f'<td>{p["cross_vol"]:.1f}%</td><td class="neg">{sg(p["stop"], 1)}</td><td>{p["to_stop"]:.1f}pp</td>'
                   f'<td>{day(p["min_hold"])}</td><td>{day(p["max_hold"])}</td><td>{p["notional"]:.1f}%</td></tr>')

    # --- action box
    cand = SIG["candidates"]
    cand_txt = ", ".join(f'{c["long"]}/{c["short"]}' for c in cand)
    longs = sorted({r["lo"] for r in rows_g}); shorts = sorted({r["sh"] for r in rows_g})
    trade_calls = [c for c in SIG["curve_calls"] if c["trade"]]
    setup_untested = [c for c in SIG["curve_calls"] if c["verdict"] in ("SETUP", "EARLY_TURN") and not c["tested"]]
    act = []
    if dol["blocked"]:
        act.append(f'<li><b>FX: no new tranche.</b> The dollar filter is on: the dollar rose <b>{sg(dol["edition_value"], 1)}</b> over '
                   f'{dol["days"]} business days to the edition (limit {sg(dol["limit"], 0)}). Without the filter the rules would open {e(cand_txt)}.</li>')
    else:
        act.append(f'<li><b>FX: new tranche</b> opened {dow(POS["tranches"][-1]["entry"])}: {e(cand_txt)} (see the candidates below).</li>')
    act.append(f'<li><b>Hold {n_tr} FX tranches in {len(rows_g)} crosses</b> — long {", ".join(longs)}; short {", ".join(shorts)}. '
               + (f'{len(flagged)} cross{"es" if len(flagged) != 1 else ""} ({", ".join(r["lo"] + "/" + r["sh"] for r in flagged)}) '
                  f'fail{"s" if len(flagged) == 1 else ""} the exit test and close at the first edition after their 3-month minimum.'
                  if flagged else "All pass the exit test.") + "</li>")
    if near:
        act.append(f'<li><b>Stops:</b> nearest is {near["long"]}/{near["short"]} (entered {day(near["entry"], False)}), '
                   f'{near["to_stop"]:.1f}pp above its catastrophe stop of {sg(near["stop"], 1)}.</li>')
    if trade_calls:
        act.append('<li><b>Curves: open</b> ' + ", ".join(f'{CC_NAME[c["cc"]]} {c["call"]}' for c in trade_calls) + " for six months.</li>")
    else:
        why = (" The only SETUP / EARLY TURN call, " + ", ".join(f'{CC_NAME[c["cc"]]} {c["call"]}' for c in setup_untested)
               + ", is in a market the curve book does not trade.") if setup_untested else ""
        act.append(f'<li><b>Curves: no position.</b>{why}</li>')
    act.append(f'<li><b>Next edition</b> {day(A["next_edition"])}; trades on {dow(A["next_entry"])}.</li>')

    JR = S.get("journal") or {}
    jnote = (f'Since {day(JR["start"], False)} the figures come from the <a href="{BASE}/trades/index.html">trading journal</a>: each day is recorded once and is final '
             f'two business days later (final through {day(JR["final_through"], False)}); a later run of the model never rewrites it.') if JR.get("final_through") else ""
    # --- performance tiles
    def tile(lbl, r, extra=""):
        sub = f'FX {sg(r["fx"])} · curves {sg(r["curves"])}'
        return (f'<div class="tile"><div class="k">{e(lbl)}</div><div class="v {cls(r["mix"])}">{sg(r["mix"])}</div>'
                f'<div class="s">{sub}</div><div class="s muted">{extra}</div></div>')
    inc = per["Since inception"]
    tiles = "".join([
        tile("Month to date", per["MTD"], f'since {day(per["MTD"]["start"], False)}'),
        tile("Quarter to date", per["QTD"], f'since {day(per["QTD"]["start"], False)}'),
        tile("Year to date", per["YTD"], f'since {day(per["YTD"]["start"], False)}'),
        tile("Last 12 months", per["Last 12 months"], ""),
        tile("Since live signals", per["Since live signals"], f'first live edition {day(first_live, False)}'),
        f'<div class="tile"><div class="k">Since inception</div><div class="v {cls(inc["mix"])}">{sg(inc["mix"], 1)}</div>'
        f'<div class="s">{sg(inc["mix_ann"], 1)} a year since {day(inc["start"])}</div><div class="s muted">drawdown now {sg(P["drawdown_now"])}</div></div>'])

    # --- tranche calendar
    dm_ed = {x["edition"]: x for x in dol["at_editions"]}
    tr_rows = "".join(
        f'<tr><td>{day(t["edition"])}{" <span class=\"pill gold\">live</span>" if t["edition"] in A["live_editions"] else ""}</td>'
        f'<td>{dow(t["entry"])}</td><td class="{"neg" if dm_ed[t["edition"]]["blocked"] else ""}">{sg(dm_ed[t["edition"]]["usd"], 1)}</td>'
        f'<td class="l">{", ".join(t["crosses"]) if t["crosses"] else ("<span class=\"neg\">none — dollar filter</span>" if "dollar" in t["status"] else "—")}</td></tr>'
        for t in reversed(POS["tranches"]))
    closed = "".join(
        f'<tr><td>{c["long"]} / {c["short"]}</td><td>{day(c["entry"])}</td><td>{day(c["exit"])}</td><td>{c["days"]}</td>'
        f'<td class="{cls(c["ret"])}">{sg(c["ret"])}</td><td class="{cls(c["contrib"])}">{sg(c["contrib"], 3)}</td><td class="l">{e(c["reason"])}</td></tr>'
        for c in POS["closed_recent"][:25])

    # --- ranking
    held_l, held_s = set(longs), set(shorts)
    rk = []
    for r in SIG["ranking"]:
        mark = " ◆" if r["ccy"] in held_l | held_s else ""
        zone = r["zone"]
        zc = "on" if zone == "long list" else ("off" if zone == "funding list" else ("warn" if zone.startswith("excluded") else ""))
        rk.append(f'<tr class="{"hl" if mark else ""}"><td>{r["rank"] or "—"}</td><td class="l"><b>{r["ccy"]}</b>{mark} <span class="muted">{e(CCY_NAME.get(r["ccy"], ""))}</span></td>'
                  f'<td class="{cls(r["score"])}"><b>{num(r["score"])}</b></td><td>{num(r["total"])}</td><td class="muted">{num(r["cycle"])}</td>'
                  f'<td>{num(r["carry"])}</td><td>{num(r["valuation"])}</td><td>{num(r["momentum"])}</td><td>{num(r["penalty"])}</td>'
                  f'<td>{r["vol"]:.1f}%</td><td>{"<span class=\"pill " + zc + "\">" + e(zone) + "</span>" if zone else ""}</td></tr>')
    cands = "".join(f'<tr><td><b>{c["long"]}</b> / {c["short"]}</td><td>{num(c["gap"])}</td><td>{c["cross_vol"]:.1f}%</td>'
                    f'<td class="neg">{sg(c["stop"], 1)}</td><td>{c["notional_per_unit"]:.1f}%</td></tr>' for c in cand)

    # --- macro, yields, curve calls, context
    book_ccy = held_l | held_s
    macro = sorted(IND["macro"], key=lambda m: (m["ccy"] not in book_ccy, m["name"]))
    mac = "".join(
        f'<tr class="{"hl" if m["ccy"] in book_ccy else ""}"><td>{e(m["name"])}</td><td>{m["ccy"]}</td><td class="l">{e(m["phase"])}</td><td class="l">{e(m["heading"])}</td>'
        f'<td>{e(m["eta"])}</td><td>{num(m["growth_z"], 1)}</td><td>{num(m["infl_z"], 1)}</td><td>{num(m["policy"])}%</td>'
        f'<td class="{cls(m["policy_6m"])}">{sg(m["policy_6m"], 2, "pp")}</td></tr>' for m in macro)
    yl = "".join(
        f'<tr><td>{e(CC_NAME[y["cc"]])}</td><td>{num(y["y2"])}%</td><td>{num(y["y10"])}%</td><td><b>{y["s2s10"]:+d}</b>bp</td>'
        f'<td class="{cls(y["chg3m"])}">{"—" if y["chg3m"] is None else f"{y["chg3m"]:+d}bp"}</td><td class="l">{e(y["call"] or "—")}</td>'
        f'<td class="l">{e((y["verdict"] or "").replace("_", " ").lower() or "—")}</td><td class="muted">{day(y["asof"], False)}</td></tr>'
        for y in IND["yields"])
    calls = "".join(
        f'<tr class="{"hl" if c["verdict"] in ("SETUP", "EARLY_TURN") else ""}"><td>{e(CC_NAME[c["cc"]])}</td><td class="l">{e(c["call"])} {"★" * c["stars"]}</td>'
        f'<td>{num(c["slope"])}pp</td><td>{num(c["z"], 1)}</td><td class="l">{e(c["phase"])}</td><td class="l">{e(c["verdict"].replace("_", " ").lower())}</td>'
        f'<td>{"yes" if c["tested"] else "<span class=\"muted\">no</span>"}</td>'
        f'<td>{"<span class=\"pill on\">trade</span>" if c["trade"] else "—"}</td></tr>' for c in SIG["curve_calls"])
    ctx = "".join(
        f'<tr><td>{e(CC_NAME.get(c["cc"], c["cc"]))}</td><td class="l">{e(c["variable"])}</td><td>{e(c["stretch"])}</td><td>{e(c["turning"])}</td>'
        f'<td>{e(c["retraced"])}</td><td>{e(c["context"])}</td><td class="l">{e(c["verdict"])}</td></tr>' for c in IND["context"])
    plays = "".join(f"<li>{e(p)}</li>" for p in SIG["plays"])
    expo_max = max(abs(x["net"]) for x in POS["exposure"]) if POS["exposure"] else 1
    expo = "".join(
        f'<tr><td><b>{x["ccy"]}</b> <span class="muted">{e(CCY_NAME.get(x["ccy"], ""))}</span></td><td class="{cls(x["net"])}">{sg(x["net"], 1)}</td>'
        f'<td style="width:55%"><div class="bar"><b style="background:{"var(--pos)" if x["net"] > 0 else "var(--neg)"};'
        f'{"left:50%" if x["net"] > 0 else "right:50%"};width:{50 * abs(x["net"]) / expo_max:.1f}%"></b></div></td></tr>'
        for x in POS["exposure"])
    cpos = ("".join(f'<tr><td>{e(CC_NAME[c["cc"]])}</td><td>{e(c["call"])}</td><td>{day(c["entry"])}</td><td>{c["gain_bp"]:+d}bp</td><td>{day(c["end"])}</td></tr>'
                    for c in POS["curves"]) or '<tr><td colspan="5" class="muted">No open curve position.</td></tr>')
    tail_note = (f'BIS daily FX to {day(A["fx_bis_last"])}; ECB reference rates for {", ".join(day(x, False) for x in A["fx_ecb_spliced"])} '
                 '(CLP and COP held flat until BIS publishes)' if A.get("fx_ecb_spliced") else "BIS daily FX")

    body = f"""
<div class="eyebrow">What is on now</div>
<h1>CycleCarry on {day(A["market"])}</h1>
<p class="sub">Signals from the Cycle Monitor of <b>{day(A["edition"])}</b> · next edition {day(A["next_edition"])} (trades {dow(A["next_entry"])}) ·
prices to {day(A["market"])} · paper-tracked; returns in % of capital, after costs.</p>

<div class="action"><h3>This fortnight</h3><ul>{"".join(act)}</ul></div>

<h2>Performance</h2>
<p class="sub">The 65 / 35 book (FX / curves) at about 7.5% volatility. Before {day(first_live)} the signals are the point-in-time history; from then on they are the editions as published live.
{jnote}</p>
<div class="grid">{tiles}</div>
<div class="panel">{legend([("CycleCarry", "#9a6f12"), ("FX book", "#2a78d6"), ("Curve book", "#1baf7a")])}
<div class="chart"><canvas id="c_1y"></canvas></div><p class="note">Cumulative return over the last 12 months, % of capital (each book at its own 10% volatility target; CycleCarry = 65% FX + 35% curves).
The two October jumps are the real (BRL) moves of 5 Oct (+4.8%) and 26 Oct (−10.1%) in the BIS / ECB reference rates, the Mondays after the two rounds of Brazil's election, while the book held BRL longs.</p></div>

<h2>Open positions — FX book</h2>
<p class="sub">{n_tr} tranches in {len(rows_g)} crosses · book leverage {POS["leverage"]:.2f}× (re-set each edition to a 10% volatility target).
"Since entry" is the cross's return including carry; "contribution" is its P&amp;L in % of capital at the book's leverage. Ranks are from the {day(A["edition"], False)} edition (short leg counted from the bottom): the long leg must stay in the top 6, the short leg in the bottom 6.</p>
<div class="tscroll"><table><thead><tr><th>Cross</th><th>Tranches</th><th>Entries</th><th>Since entry (avg, range)</th><th>Contribution</th><th>Notional now</th><th>To nearest stop</th><th>Ranks long · short</th><th>Status</th></tr></thead>
<tbody>{"".join(tbl)}</tbody></table></div>
<details><summary>Every open tranche ({n_tr})</summary><div class="tscroll"><table><thead><tr><th>Cross</th><th>Edition</th><th>Entry</th><th>Days</th><th>Since entry</th><th>Contribution</th><th>Cross vol</th><th>Stop</th><th>To stop</th><th>Min hold</th><th>Max hold</th><th>Notional</th></tr></thead>
<tbody>{"".join(det)}</tbody></table></div></details>

<div class="grid2">
<div><h3>Net currency exposure</h3><p class="note">Sum over open tranches, % of capital per currency at today's book leverage.</p>
<div class="tscroll"><table><tbody>{expo}</tbody></table></div></div>
<div><h3>Tranches by edition</h3><p class="note">USD = the dollar's 63-day move at the edition (limit +3%).</p>
<div class="tscroll"><table><thead><tr><th>Edition</th><th>Entry</th><th>USD</th><th class="l">Crosses opened</th></tr></thead><tbody>{tr_rows}</tbody></table></div></div>
</div>

<details><summary>Closed in the last six months ({len(POS["closed_recent"])})</summary><div class="tscroll"><table><thead><tr><th>Cross</th><th>Entry</th><th>Exit</th><th>Days</th><th>Return</th><th>Contribution</th><th class="l">Exit</th></tr></thead><tbody>{closed}</tbody></table></div></details>

<h2>Open positions — curve book</h2>
<div class="tscroll"><table><thead><tr><th>Market</th><th>Call</th><th>Entry</th><th>P&amp;L</th><th>Closes</th></tr></thead><tbody>{cpos}</tbody></table></div>

<h2>Indicators we are watching</h2>

<h3>1 · Dollar filter</h3>
<p class="sub">The dollar's move over 63 business days against an equal-weighted basket of the 23 currencies. Above <b>+3%</b>, no new FX tranche is opened.
At the edition: <b class="{"neg" if dol["blocked"] else "pos"}">{sg(dol["edition_value"])}</b> → <span class="pill {"off" if dol["blocked"] else "on"}">{"filter ON — no new tranche" if dol["blocked"] else "filter off — tranche opens"}</span> · today: {sg(dol["today"])}.</p>
<div class="panel">{legend([("Dollar, 63-day move", "#12122a"), ("+3% limit", "#dc2626")])}<div class="chart sm"><canvas id="c_usd"></canvas></div></div>

<h3>2 · Carry-to-risk ranking ({day(A["edition"], False)} edition)</h3>
<p class="sub">Score = (total − cycle engine) ÷ the currency's 63-day volatility vs USD (floor 4%), × 0.10. The top 6 are long candidates, the bottom 6 funders. ◆ = in the book now.
Engines as published on the edition's FX scorecard.</p>
<div class="tscroll"><table><thead><tr><th>#</th><th class="l">Currency</th><th>Score</th><th>Total</th><th>Cycle (removed)</th><th>Carry</th><th>Valuation</th><th>Momentum</th><th>Penalty</th><th>Vol</th><th>Zone</th></tr></thead><tbody>{"".join(rk)}</tbody></table></div>

<h3>3 · The tranche the rules would open</h3>
<p class="sub">Greedy pairing of the top 6 against the bottom 6 by score gap. {"<b>Not opened: the dollar filter is on.</b>" if dol["blocked"] else ""}
Notional is per tranche, before the book's leverage ({POS["leverage"]:.2f}× now).</p>
<div class="tscroll"><table><thead><tr><th>Cross</th><th>Score gap</th><th>Cross vol</th><th>Catastrophe stop</th><th>Notional per tranche</th></tr></thead><tbody>{cands}</tbody></table></div>

<h3>4 · Macro clock and policy</h3>
<p class="sub">Phase and heading of each economy's growth / inflation clock from the edition; policy rates from BIS (6-month change). Highlighted: currencies in the book.</p>
<div class="tscroll"><table><thead><tr><th>Economy</th><th>Ccy</th><th class="l">Phase</th><th class="l">Heading</th><th>ETA</th><th>Growth z</th><th>Inflation z</th><th>Policy rate</th><th>6m change</th></tr></thead><tbody>{mac}</tbody></table></div>

<h3>5 · Curve calls ({day(A["edition"], False)} edition)</h3>
<p class="sub">The curve book trades only SETUP / EARLY TURN calls in the 13 markets with official daily 2y and 10y yields, for six months with a 75bp stop.</p>
<div class="tscroll"><table><thead><tr><th>Market</th><th class="l">Call</th><th>Slope (10y − policy)</th><th>z</th><th class="l">Phase</th><th class="l">Context verdict</th><th>Tested market</th><th>Trade</th></tr></thead><tbody>{calls}</tbody></table></div>

<h3>6 · Real 2s10s in the 13 traded markets</h3>
<div class="tscroll"><table><thead><tr><th>Market</th><th>2y</th><th>10y</th><th>2s10s</th><th>3m change</th><th class="l">Edition call</th><th class="l">Verdict</th><th>As of</th></tr></thead><tbody>{yl}</tbody></table></div>

<h3>7 · Context filter ({day(A["edition"], False)} edition)</h3>
<p class="sub">Stretched indicators and whether their context argues for a turn (setup, early turn) or against it (trend intact).</p>
<div class="tscroll"><table><thead><tr><th>Economy</th><th class="l">Variable</th><th>Stretch</th><th>Turning?</th><th>Retraced</th><th>Context</th><th class="l">Verdict</th></tr></thead><tbody>{ctx}</tbody></table></div>

<h3>8 · The edition's published plays</h3>
<p class="sub">For reference: CycleCarry does not trade the plays as printed (as printed they made a Sharpe ratio of about 0.3); it uses the scores and verdicts behind them.</p>
<ul>{plays}</ul>

<p class="note">Data: {tail_note}; policy rates BIS; yields from official sources (US Treasury, ECB, Bank of Canada and ten others), latest date per market as shown.
Editions from {day(first_live)} are the pages published live at zembihf.xyz/research/cycle/; their FX engines are read from each page's FX scorecard chart (about ±0.02).
Generated {e(A["generated"])}.</p>
"""
    D = {"d1y": P["daily_1y"], "usd": dol["history"], "lim": dol["limit"]}
    charts = """
var d=D.d1y;C('c_1y',{type:'line',data:{labels:d.map(function(r){return r.date}),datasets:[line('CycleCarry',d.map(function(r){return r.mix}),'#9a6f12',2.4),line('FX book',d.map(function(r){return r.fx}),'#2a78d6',1.4),line('Curve book',d.map(function(r){return r.curves}),'#1baf7a',1.4)]},options:base()});
var u=D.usd;C('c_usd',{type:'line',data:{labels:u.map(function(r){return r.date}),datasets:[line('Dollar 63d',u.map(function(r){return r.usd}),'#12122a',1.8),line('Limit',u.map(function(){return D.lim}),'#dc2626',1.2,[5,4])]},options:base()});
"""
    return shell("CycleCarry — What is on now", "now", body, D, charts)


# ----------------------------------------------------------------------------- strategy document
def page_strategy() -> str:
    md = DOC.read_text()
    md = re.sub(r"\[STRATEGY\.md\]\(STRATEGY\.md\)", "STRATEGY.md in the CycleAnalyzer repository", md)
    body = markdown.markdown(md, extensions=["tables", "fenced_code", "sane_lists"])
    body = body.replace("<table>", '<div class="tscroll"><table>').replace("</table>", "</table></div>")
    body = re.sub(r"^<h1>", '<div class="eyebrow">Strategy document</div><h1>', body)
    return shell("CycleCarry — Strategy", "strategy", f'<div class="doc">{body}</div>')


# ----------------------------------------------------------------------------- backtest
VARIANTS = [  # reports/strategy/STRATEGY.md section 1 (Sharpe 2008-18 / 2019-26, all-period figures)
    ("CycleCarry: 65% FX-A (dollar filter) / 35% CV-R", "0.97", "1.21", "8.1% / 7.5%", "−9.5%", "18 / 19", True),
    ("Same mix without the dollar filter", "0.86", "1.15", "7.5% / 7.6%", "−10.3%", "17 / 19", False),
    ("FX-A with the dollar filter, alone", "0.81", "1.08", "9.8% / 10.5%", "−17.9%", "15 / 19", False),
    ("FX-A without the dollar filter", "0.68", "1.01", "8.9% / 10.8%", "−17.7%", "14 / 19", False),
    ("CV-R curve book, alone", "0.42", "0.28", "4.8% / 13.8%", "−44.3%", "14 / 19", False),
    ("Published top-3 crosses as printed, held 3 months", "0.30", "", "", "−39%", "13 / 19", False),
]


def page_backtest(S: dict) -> str:
    P = S["performance"]
    st = P["stats"]["mix"]
    tiles = "".join(f'<div class="tile"><div class="k">{k}</div><div class="v {c}">{v}</div><div class="s">{s}</div></div>' for k, v, s, c in [
        ("Return a year", sg(st["ann_ret"], 1), "simple average, after costs", "pos"),
        ("Volatility", f'{st["vol"]:.1f}%', "annualized, monthly", ""),
        ("Sharpe", num(st["sharpe"]), f'Sortino {num(st["sortino"])}', ""),
        ("Max drawdown", sg(st["max_dd"], 1), f'longest {st["longest_dd_months"]} months', "neg"),
        ("Positive years", st["up_years"], f'worst {sg(st["worst_year"], 1)} ({st["worst_year_date"]})', ""),
        ("Months up", f'{st["months_up"]:.0f}%', f'worst {sg(st["worst_month"], 1)} ({st["worst_month_date"]})', ""),
        ("Monthly VaR 95%", sg(st["var95_month"], 1), f'expected shortfall {sg(st["es95_month"], 1)}', ""),
        ("FX / curve correlation", num(P["fx_curve_corr"]), "monthly", "")])
    names = {"mix": "CycleCarry", "fx": "FX book", "curves": "Curve book"}
    tb = "".join(f'<tr class="{"hl" if r["book"] == "mix" else ""}"><td>{names[r["book"]]}</td><td>{r["era"]}</td><td class="{cls(r["ann_ret"])}">{sg(r["ann_ret"], 1)}</td>'
                 f'<td>{r["vol"]:.1f}%</td><td><b>{num(r["sharpe"])}</b></td><td>{num(r["sortino"])}</td><td class="neg">{sg(r["max_dd"], 1)}</td>'
                 f'<td>{r["longest_dd_months"]}</td><td>{r["up_years"]}</td><td class="{cls(r["worst_year"])}">{sg(r["worst_year"], 1)}</td>'
                 f'<td>{sg(r["worst_month"], 1)}</td></tr>' for r in P["table"])
    yr = "".join(f'<tr><td>{y["year"]}</td><td class="{cls(y["mix"])}"><b>{sg(y["mix"], 1)}</b></td><td class="{cls(y["fx"])}">{sg(y["fx"], 1)}</td>'
                 f'<td class="{cls(y["curves"])}">{sg(y["curves"], 1)}</td></tr>' for y in reversed(P["yearly"]))
    mon = pd.DataFrame(P["monthly"])
    mon["y"] = mon.month.str[:4].astype(int); mon["m"] = mon.month.str[5:].astype(int)
    hm = []
    for y, g in sorted(mon.groupby("y"), reverse=True):
        cells = {int(r.m): r.mix for r in g.itertuples()}
        tot = sum(cells.values())
        tds = "".join(_heat(cells.get(m)) for m in range(1, 13))
        hm.append(f"<tr><td>{y}</td>{tds}<td class='{cls(tot)}'><b>{sg(tot, 1)}</b></td></tr>")
    sp = P["stats_split"]
    live_row = ("CycleCarry: 65% FX-A (dollar filter) / 35% CV-R", num(sp["2008-18"]["sharpe"]), num(sp["2019-26"]["sharpe"]),
                f'{st["ann_ret"]:.1f}% / {st["vol"]:.1f}%', sg(st["max_dd"], 1), st["up_years"].replace("/", " / "), True)
    var = "".join(f'<tr class="{"hl" if h else ""}"><td class="l">{e(n)}</td><td>{a}</td><td>{b}</td><td>{c}</td><td>{d}</td><td>{y}</td></tr>'
                  for n, a, b, c, d, y, h in [live_row] + VARIANTS[1:])
    fxs, cvs = P["fx_trades"], P["curve_trades"]
    ex = "".join(f'<tr><td class="l">{e(r["exit"])}</td><td>{r["n"]}</td><td class="{cls(r["avg"])}">{sg(r["avg"], 1)}</td><td>{r["win"]:.0f}%</td></tr>' for r in fxs["by_exit"])
    era = "".join(f'<tr><td>{r["era"]}</td><td>{r["n"]}</td><td class="{cls(r["avg"])}">{sg(r["avg"], 1)}</td><td>{r["win"]:.0f}%</td><td>{r["days"]}</td></tr>' for r in fxs["by_era"])
    cera = "".join(f'<tr><td>{r["era"]}</td><td>{r["n"]}</td><td class="{cls(r["avg"])}">{r["avg"]:+d}bp</td><td>{r["win"]:.0f}%</td></tr>' for r in cvs["by_era"])
    body = f"""
<div class="eyebrow">Backtest</div>
<h1>CycleCarry, 2008 – {day(S["asof"]["market"])}</h1>
<p class="sub">Every Cycle Monitor edition since January 2008 ({fxs["editions"]} editions), traded with fixed rules chosen on 2008–18 and checked on 2019–26.
Monthly returns after costs; statistics through {pd.Period(P["stats_through"]).strftime("%B %Y")}. Simple (non-compounded) returns in % of capital.</p>
<div class="grid">{tiles}</div>

<div class="panel">{legend([("CycleCarry (65 / 35)", "#9a6f12"), ("FX book", "#2a78d6"), ("Curve book", "#1baf7a")])}
<div class="chart"><canvas id="c_eq"></canvas></div><p class="note">Cumulative return, % of capital. Each book runs at a 10% volatility target; CycleCarry holds 65% of the FX book's risk and 35% of the curve book's.</p></div>
<div class="panel"><h3 style="margin-top:0">Drawdown — CycleCarry</h3><div class="chart xs"><canvas id="c_dd"></canvas></div></div>

<h2>By period</h2>
<div class="tscroll"><table><thead><tr><th>Book</th><th>Period</th><th>Return / yr</th><th>Vol</th><th>Sharpe</th><th>Sortino</th><th>Max DD</th><th>Longest DD (m)</th><th>Positive years</th><th>Worst year</th><th>Worst month</th></tr></thead><tbody>{tb}</tbody></table></div>

<h2>Calendar years</h2>
<div class="grid2"><div class="panel"><div class="chart sm"><canvas id="c_yr"></canvas></div></div>
<div class="tscroll"><table><thead><tr><th>Year</th><th>CycleCarry</th><th>FX book</th><th>Curve book</th></tr></thead><tbody>{yr}</tbody></table></div></div>

<h2>Monthly returns — CycleCarry</h2>
<div class="tscroll"><table class="heat"><thead><tr><th>Year</th>{"".join(f"<th>{m}</th>" for m in ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"])}<th>Year</th></tr></thead><tbody>{"".join(hm)}</tbody></table></div>

<h2>What the alternatives made</h2>
<p class="sub">CycleCarry through {pd.Period(P["stats_through"]).strftime("%B %Y")}; the alternatives from the rulebook's tests through October 2026 (each book at 10% volatility; mixes at their own volatility).</p>
<div class="tscroll"><table><thead><tr><th class="l">Version</th><th>Sharpe 2008–18</th><th>Sharpe 2019–26</th><th>Return / vol</th><th>Max DD</th><th>Positive years</th></tr></thead><tbody>{var}</tbody></table></div>

<h2>Trades</h2>
<div class="grid2">
<div><h3>FX book — {fxs["n"]} trades ({fxs["editions_blocked"]} editions skipped by the dollar filter)</h3>
<div class="tscroll"><table><thead><tr><th>Period</th><th>Trades</th><th>Average</th><th>Winners</th><th>Avg days</th></tr></thead><tbody>{era}</tbody></table></div>
<div class="tscroll"><table><thead><tr><th class="l">Exit</th><th>Trades</th><th>Average</th><th>Winners</th></tr></thead><tbody>{ex}</tbody></table></div></div>
<div><h3>Curve book — {cvs["n"]} calls on real 2s10s</h3>
<div class="tscroll"><table><thead><tr><th>Period</th><th>Calls</th><th>Average (incl. carry)</th><th>Winners</th></tr></thead><tbody>{cera}</tbody></table></div>
<p class="note">Before costs of 1bp (G10) or 3bp (EM) per side, which the book's returns include.</p></div>
</div>
<p class="note">Full trade logs on the <a href="{BASE}/trades/index.html">Trades</a> tab. Rules and the evidence for each are in the <a href="{BASE}/strategy/index.html">strategy document</a>.</p>
"""
    D = {"m": [[r["month"], r["mix"], r["fx"], r["curves"]] for r in P["monthly"]],
         "y": [[r["year"], r["mix"], r["fx"], r["curves"]] for r in P["yearly"]]}
    charts = """
var m=D.m,cm=0,cf=0,cc=0,pk=0,L=[],A=[],F=[],V=[],DD=[];m.forEach(function(r){cm+=r[1];cf+=r[2];cc+=r[3];pk=Math.max(pk,cm);L.push(r[0]);A.push(+cm.toFixed(2));F.push(+cf.toFixed(2));V.push(+cc.toFixed(2));DD.push(+(cm-pk).toFixed(2))});
C('c_eq',{type:'line',data:{labels:L,datasets:[line('CycleCarry',A,'#9a6f12',2.4),line('FX book',F,'#2a78d6',1.3),line('Curve book',V,'#1baf7a',1.3)]},options:base()});
var o=base();C('c_dd',{type:'line',data:{labels:L,datasets:[Object.assign(line('Drawdown',DD,'#dc2626',1.4),{fill:true,backgroundColor:'rgba(220,38,38,.12)'})]},options:o});
var y=D.y;C('c_yr',{type:'bar',data:{labels:y.map(function(r){return r[0]}),datasets:[{label:'CycleCarry',data:y.map(function(r){return r[1]}),backgroundColor:y.map(function(r){return r[1]>=0?'#9a6f12':'#dc2626'})}]},options:base()});
"""
    return shell("CycleCarry — Backtest", "backtest", body, D, charts)


def _heat(v):
    if v is None:
        return "<td></td>"
    a = min(abs(v) / 4.0, 1.0)
    bg = f"rgba(21,128,61,{0.08 + 0.45 * a:.2f})" if v > 0 else f"rgba(220,38,38,{0.08 + 0.45 * a:.2f})"
    return f'<td style="background:{bg}">{sg(v, 1, "")}</td>'


# ----------------------------------------------------------------------------- trades
JFILES = ["trades.csv", "editions.csv", "nav.csv", "revisions.csv", "runs.csv"]


def journal_section(S: dict) -> tuple[str, dict, str]:
    JR = S.get("journal")
    jd = LIVE / "journal"
    if not JR or not (jd / "trades.csv").exists():
        return "", {}, ""
    tr = pd.read_csv(jd / "trades.csv", dtype=str, keep_default_na=False)
    ed = pd.read_csv(jd / "editions.csv", dtype=str, keep_default_na=False)
    rv = pd.read_csv(jd / "revisions.csv", dtype=str, keep_default_na=False)
    src = lambda x: '<span class="muted" title="rebuilt from the model on the journal\'s first run">backfill</span>' if x == "backfill" else "live"  # noqa: E731

    erows = []
    for r in ed.iloc[::-1].itertuples():
        blocked = r.blocked == "True"
        dec = (f'<span class="neg">blocked</span> <span class="muted">(would have: {e(r.candidates.replace(" ", ", "))})</span>'
               if blocked else (f'<span class="pos">opened</span> {e(r.opened.replace(" ", ", "))}' if r.opened else "no new cross"))
        closed = r.closed.split("; ") if r.closed else []
        ctext = (f'<details><summary>{len(closed)} closed</summary><div class="muted">{"<br>".join(e(c) for c in closed)}</div></details>'
                 if len(closed) > 2 else e(", ".join(closed)) or '<span class="muted">—</span>')
        erows.append(f'<tr><td>{day(r.edition)}</td><td>{dow(r.entry)}</td><td class="{"neg" if blocked else ""}">{sg(float(r.usd_3m))}</td>'
                     f'<td class="l" style="white-space:normal;min-width:210px">{dec}</td><td class="l" style="white-space:normal;min-width:200px">{ctext}</td><td>{r.open_after}</td><td>{float(r.leverage):.2f}×</td>'
                     f'<td class="l">{e(r.curve_calls.replace(" | ", ", ")) or "—"}</td><td>{src(r.source)}</td></tr>')

    def ret(r):
        if r.ret == "":
            return "<td></td>"
        v = float(r.ret)
        return f'<td class="{cls(v)}">{sg(v)}</td>' if r.ret_unit == "%" else f'<td class="{cls(v)}">{v:+.0f}bp</td>'

    trows = []
    for r in tr.sort_values(["status", "entry_date"], ascending=[False, False]).itertuples():
        st = {"open": '<span class="pos">open</span>', "closed": "closed", "withdrawn": '<span class="neg">withdrawn</span>'}.get(r.status, e(r.status))
        mc = float(r.mix_contrib_pct) if r.mix_contrib_pct else None
        trows.append(f'<tr><td class="l"><b>{e(r.instrument)}</b></td><td>{day(r.edition, False)}</td><td>{r.entry_date}</td><td>{e(r.entry_level)}</td>'
                     f'<td>{e(r.notional_entry_pct) + "%" if r.book == "FX" else ""}</td><td>{e(r.stop_pct)}{"%" if r.book == "FX" else ""}</td>'
                     f'<td>{st}</td><td>{r.exit_date or r.mark_date}</td><td class="l">{e(r.exit_reason) if r.status != "open" else "<span class=muted>marked</span>"}</td>'
                     f'{ret(r)}<td class="{cls(mc)}">{sg(mc, 3) if mc is not None else ""}</td><td>{src(r.source)}</td></tr>')
    n_open = int((tr.status == "open").sum())
    closed = tr[tr.status == "closed"]
    fxc = closed[closed.book == "FX"]
    win = (fxc.ret.astype(float) > 0).mean() * 100 if len(fxc) else float("nan")
    rv_html = ('<p class="note">No revisions: every recorded number still matches the model.</p>' if rv.empty else
               '<details><summary>Revisions (' + str(len(rv)) + ')</summary><div class="tscroll"><table><thead><tr><th>Run</th><th class="l">What</th><th class="l">Key</th><th>Field</th><th>Recorded (kept)</th><th>Model now</th></tr></thead><tbody>'
               + "".join(f'<tr><td>{e(r.run)}</td><td class="l">{e(r.kind)}</td><td class="l">{e(r.key)}</td><td>{e(r.field)}</td><td>{e(r.recorded)}</td><td>{e(r.recomputed)}</td></tr>' for r in rv.iloc[::-1].itertuples())
               + "</tbody></table></div></details>")
    live_from = JR.get("live_from")
    rec_txt = (f"recorded live by the daily refresh since {day(live_from)}" if live_from else
               f"recorded by the daily refresh from {day(JR['updated'][:10])}")
    body = f"""
<h2>Trading journal — since {day(JR["start"])}</h2>
<p class="sub">What the rules did, as the refresh saw it — {rec_txt}. Entry terms are frozen when a trade is first recorded and exit terms when it is first seen closed;
a day's return is final two business days later (final through {day(JR["final_through"])}). If a later run of the model disagrees (revised data, a re-read chart) the record is kept and the difference is listed under revisions.
Rows marked <span class="muted">backfill</span> were rebuilt from the model on the journal's first run ({day(JR["updated"][:10])}), not recorded at the time.</p>
<div class="grid">
<div class="tile"><div class="k">Recorded since live</div><div class="v {cls(JR["equity"][-1]["mix"] if JR["equity"] else None)}">{sg(JR["equity"][-1]["mix"] if JR["equity"] else None)}</div><div class="s">{JR["nav_days"]} trading days</div></div>
<div class="tile"><div class="k">Trades in the journal</div><div class="v">{len(tr)}</div><div class="s">{n_open} open · {len(closed)} closed</div></div>
<div class="tile"><div class="k">Closed FX winners</div><div class="v">{win:.0f}%</div><div class="s">of {len(fxc)} closed crosses</div></div>
<div class="tile"><div class="k">Revisions</div><div class="v">{len(rv)}</div><div class="s">model vs record</div></div></div>
<div class="panel"><div class="chart" style="height:220px"><canvas id="c_j"></canvas></div><p class="note">Recorded cumulative return of CycleCarry since {day(JR["start"])}, % of capital.</p></div>
<p class="dl">Download the journal: {"".join(f'<a href="{BASE}/data/journal/{f}">{f}</a>' for f in JFILES)}</p>
<h3>Edition log</h3>
<div class="tscroll"><table><thead><tr><th>Edition</th><th>Trades</th><th>Dollar 3m</th><th class="l">Decision</th><th class="l">Closed in the fortnight</th><th>Open after</th><th>Leverage</th><th class="l">Curve calls traded</th><th>Source</th></tr></thead><tbody>{"".join(erows)}</tbody></table></div>
<h3>Trade ledger</h3>
<input class="filter" placeholder="Filter, e.g. open, IDR, stop" oninput="flt(this,'tjr')">
<div class="tscroll" style="max-height:560px;overflow:auto"><table id="tjr"><thead><tr><th class="l">Trade</th><th>Edition</th><th>Entry</th><th>Entry level</th><th>Size</th><th>Stop</th><th>Status</th><th>Exit / mark</th><th class="l">Exit reason</th><th>Return</th><th>Contribution (mix)</th><th>Source</th></tr></thead><tbody>{"".join(trows)}</tbody></table></div>
<p class="note">Entry level: units of the short currency per unit of the long one (FX) on the entry day. Size: notional per unit of capital at entry, after the FX book's leverage. Contribution: the trade's P&amp;L in % of CycleCarry's capital (65% weight included).</p>
{rv_html}
"""
    data = {"j": [[x["date"], x["mix"]] for x in JR["equity"]]}
    charts = """
var j=D.j;C('c_j',{type:'line',data:{labels:j.map(function(r){return r[0]}),datasets:[line('CycleCarry',j.map(function(r){return r[1]}),'#9a6f12',2)]},options:base()});
"""
    return body, data, charts


def page_trades(S: dict) -> str:
    jbody, jdata, jcharts = journal_section(S)
    ft = pd.read_csv(LIVE / "fx_trades.csv").fillna("")
    ct = pd.read_csv(LIVE / "curve_trades.csv").fillna("")
    fr = "".join(f'<tr><td>{r.edition}</td><td><b>{r.long}</b> / {r.short}</td><td>{r.entry}</td><td>{r.exit or "open"}</td><td>{r.days}</td>'
                 f'<td class="{cls(r.ret_pct)}">{sg(r.ret_pct)}</td><td>{r.cross_vol_pct:.1f}%</td><td>{sg(r.stop_pct, 1)}</td>'
                 f'<td class="{cls(r.contrib_pct if r.contrib_pct != "" else None)}">{sg(r.contrib_pct if r.contrib_pct != "" else None, 3)}</td><td class="l">{e(r.exit_reason)}</td></tr>'
                 for r in ft.iloc[::-1].itertuples())
    cr = "".join(f'<tr><td>{r.edition}</td><td>{e(CC_NAME.get(r.cc, r.cc))}</td><td class="l">{r.call}</td><td class="l">{r.verdict.replace("_", " ").lower()}</td>'
                 f'<td>{r.entry}</td><td>{r.days}</td><td class="{cls(r.gain_bp)}">{r.gain_bp:+d}bp</td><td>{r.spread_move_bp:+d}bp</td>'
                 f'<td>{r.spread_vol_bp_month}bp</td><td class="l">{r.exit}</td></tr>' for r in ct.iloc[::-1].itertuples())
    body = f"""
<div class="eyebrow">Trades</div>
<h1>CycleCarry trades</h1>
{jbody}
<h2>Every trade since 2008</h2>
<p class="sub">The full model history: {len(ft)} FX crosses and {len(ct)} curve calls, newest first, re-run on every refresh. FX returns are the cross's return including carry; "contribution" is the trade's P&amp;L in % of capital
at the FX book's leverage (before the 65% weight). Curve gains are in basis points of 2s10s including carry. Open trades are marked to {day(S["asof"]["market"])}.</p>
<p class="dl">Download: <a href="{BASE}/data/fx_trades.csv">FX trades (CSV)</a><a href="{BASE}/data/curve_trades.csv">Curve trades (CSV)</a><a href="{BASE}/data/monthly.csv">Monthly returns (CSV)</a><a href="/data/discretionary-ai/{SID}.json">Live state (JSON)</a></p>
<h3>FX book</h3>
<input class="filter" placeholder="Filter, e.g. IDR, 2026, stop" oninput="flt(this,'tfx')">
<div class="tscroll" style="max-height:640px;overflow:auto"><table id="tfx"><thead><tr><th>Edition</th><th>Cross</th><th>Entry</th><th>Exit</th><th>Days</th><th>Return</th><th>Cross vol</th><th>Stop</th><th>Contribution</th><th class="l">Exit reason</th></tr></thead><tbody>{fr}</tbody></table></div>
<h3>Curve book</h3>
<input class="filter" placeholder="Filter, e.g. United States, flattener" oninput="flt(this,'tcv')">
<div class="tscroll" style="max-height:640px;overflow:auto"><table id="tcv"><thead><tr><th>Edition</th><th>Market</th><th class="l">Call</th><th class="l">Verdict</th><th>Entry</th><th>Days</th><th>Gain</th><th>Spread move</th><th>Spread vol / month</th><th class="l">Exit</th></tr></thead><tbody>{cr}</tbody></table></div>
<script>function flt(i,id){{var q=i.value.toLowerCase();document.querySelectorAll('#'+id+' tbody tr').forEach(function(r){{r.style.display=r.textContent.toLowerCase().indexOf(q)<0?'none':''}})}}</script>
"""
    return shell("CycleCarry — Trades", "trades", body, jdata or None, jcharts)


# ----------------------------------------------------------------------------- registry + hub
def registry_entry(S: dict) -> dict:
    per = {r["label"]: r for r in S["performance"]["periods"]}
    st = S["performance"]["stats"]["mix"]
    pos = S["positions"]
    longs = sorted({p["long"] for p in pos["fx"]}); shorts = sorted({p["short"] for p in pos["fx"]})
    dol = S["signals"]["dollar"]
    sig = (("Dollar filter on: no new FX tranche. " if dol["blocked"] else "New FX tranche opens. ")
           + f'{len(pos["fx"])} tranches open — long {", ".join(longs)} / short {", ".join(shorts)}; '
           + ("curve book flat." if not pos["curves"] else f'{len(pos["curves"])} curve trades open.'))
    return dict(
        id=SID, name="CycleCarry", group="Macro", eyebrow="Macro · FX & rates",
        tagline="Long the best carry-to-risk currencies against the worst, plus 2s10s curve calls in 13 bond markets — "
                "all taken from the AI-written Cycle Monitor and run with fixed sizing, holding and stop rules.",
        assets=["FX forwards", "Government curves"], horizon="3–12 months", rebalance="Every second Sunday",
        status="Paper-tracked", live_since=S["asof"]["first_live"], asof=S["asof"]["market"],
        stats=[dict(label="YTD", value=per["YTD"]["mix"], unit="%"),
               dict(label="Since live signals", value=per["Since live signals"]["mix"], unit="%"),
               dict(label="Backtest Sharpe", value=st["sharpe"], unit=""),
               dict(label="Max drawdown", value=st["max_dd"], unit="%")],
        compare=dict(ytd=per["YTD"]["mix"], since_live=per["Since live signals"]["mix"], ann=st["ann_ret"], vol=st["vol"],
                     sharpe=st["sharpe"], maxdd=st["max_dd"]),
        signal=sig, signal_asof=S["asof"]["edition"],
        tabs=[dict(id=k, label=v, url=f"{BASE}/{k}/index.html") for k, v in TABS],
        feed=f"/data/discretionary-ai/{SID}.json", research="/research/cycle/latest.html",
        updated=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"))


HUB_CSS = """
.dai-bar{position:sticky;top:64px;z-index:40;border-bottom:1px solid #e5e5ee;background:rgba(255,255,255,.95);-webkit-backdrop-filter:blur(8px);backdrop-filter:blur(8px)}
.dai-bar .in{max-width:80rem;margin:0 auto;padding:14px 24px;display:flex;gap:22px;flex-wrap:wrap;justify-content:center;align-items:flex-start}
.dai-grp{display:flex;flex-direction:column;align-items:center}
.dai-grp>span{font-size:10px;font-weight:600;letter-spacing:.12em;text-transform:uppercase;color:#8b90ab;margin-bottom:8px}
.dai-grp>div{display:flex;gap:6px;flex-wrap:wrap;justify-content:center}
.dai-pill{font:inherit;font-size:13px;font-weight:500;padding:6px 14px;border-radius:999px;border:1px solid transparent;color:#565b78;background:none;cursor:pointer;white-space:nowrap}
.dai-pill:hover{border-color:#e5e5ee;color:#12122a}
.dai-pill.on{background:#9a6f12;border-color:#9a6f12;color:#fff}
.dai-pill.soon{color:#b9bccd;cursor:default}.dai-pill.soon:hover{border-color:transparent;color:#b9bccd}
.dai-cards{display:grid;gap:20px;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));margin-top:8px}
@media (max-width:420px){.dai-cards{grid-template-columns:1fr}}
.dai-card{border:1px solid #e5e5ee;border-radius:16px;background:#fff;padding:22px;display:flex;flex-direction:column;gap:12px;min-width:0}
.dai-card.ghost{border-style:dashed;background:#fbfbf8;color:#8b90ab;justify-content:center;align-items:flex-start;align-self:start;min-height:220px}
.dai-chips{display:flex;gap:6px;flex-wrap:wrap}
.dai-chip{font-size:11px;font-weight:600;letter-spacing:.04em;padding:3px 9px;border-radius:999px;border:1px solid #e5e5ee;color:#565b78;background:#fff}
.dai-chip.gold{color:#9a6f12;border-color:#c9a961;background:#fffdf6}
.dai-chip.live{color:#15803d;border-color:#86efac;background:#f0fdf4}
.dai-card h3{font-family:var(--font-playfair),Georgia,serif;font-size:26px;font-weight:700;color:#12122a;margin:0}
.dai-card p{color:#565b78;font-size:14.5px;line-height:1.55;margin:0}
.dai-stats{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.dai-stat{border:1px solid #efeff4;border-radius:10px;padding:8px 10px;background:#fbfbf8;min-width:0}
.dai-stat b{display:block;font-family:var(--font-playfair),Georgia,serif;font-size:19px;color:#12122a;font-variant-numeric:tabular-nums}
.dai-stat span{font-size:10.5px;color:#8b90ab;text-transform:uppercase;letter-spacing:.05em}
.dai-sig{display:flex;gap:8px;align-items:flex-start;font-size:13.5px;color:#565b78;background:#fffdf6;border:1px solid #f1e5c4;border-radius:10px;padding:9px 11px}
.dai-sig i{width:7px;height:7px;border-radius:50%;background:#9a6f12;flex:none;margin-top:7px}
.dai-links{display:flex;gap:8px;flex-wrap:wrap;margin-top:auto}
.dai-links a{font-size:13px;font-weight:600;padding:7px 13px;border-radius:999px;border:1px solid #e5e5ee;color:#12122a;text-decoration:none}
.dai-links a:first-child{background:#9a6f12;border-color:#9a6f12;color:#fff}
.dai-links a:hover{border-color:#9a6f12}
.dai-tabs{display:flex;gap:6px;flex-wrap:wrap;border-bottom:1px solid #e5e5ee;margin:26px 0 0;padding-bottom:0}
.dai-tabs a{font-size:14px;font-weight:600;color:#565b78;text-decoration:none;padding:10px 14px;border-bottom:2px solid transparent;margin-bottom:-1px}
.dai-tabs a.on{color:#9a6f12;border-bottom-color:#9a6f12}
.dai-frame{width:100%;height:1600px;border:0;display:block;background:#fff;margin-top:8px}
.dai-how{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));margin:28px 0 8px}
.dai-how div{border-left:2px solid #c9a961;padding:2px 12px}
.dai-how b{display:block;color:#12122a;font-size:14px}.dai-how span{color:#565b78;font-size:13px}
.dai-cmp{width:100%;border-collapse:collapse;font-size:13.5px;font-variant-numeric:tabular-nums}
.dai-cmp th,.dai-cmp td{padding:9px 10px;border-bottom:1px solid #e5e5ee;text-align:right;white-space:nowrap}
.dai-cmp th:first-child,.dai-cmp td:first-child{text-align:left}
.dai-cmp th{font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:#8b90ab;font-weight:600}
.dai-pos{color:#15803d}.dai-neg{color:#dc2626}
"""

HUB_JS = r"""
(function(){
  var REG='/data/discretionary-ai/registry.json', reg=window.__DAI__||{strategies:[]};
  var M='−';
  function fmt(v,u,nd){if(v===null||v===undefined)return '—';nd=(nd===undefined)?(u==='%'?1:2):nd;var s=Math.abs(v).toFixed(nd)+(u||'');return (u==='%'&&v>0?'+':'')+(v<0?M:'')+s}
  function cl(v){return v>0?'dai-pos':(v<0?'dai-neg':'')}
  function esc(s){return String(s).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
  var MO=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  function day(s){var m=/^(\d{4})-(\d{2})-(\d{2})/.exec(s||'');return m?(+m[3])+' '+MO[+m[2]-1]+' '+m[1]:s}
  function card(s){
    var st=s.stats.map(function(x){return '<div class="dai-stat"><b class="'+(x.unit==='%'?cl(x.value):'')+'">'+fmt(x.value,x.unit)+'</b><span>'+esc(x.label)+'</span></div>'}).join('');
    var links=s.tabs.map(function(t){return '<a href="#'+s.id+'/'+t.id+'">'+esc(t.label)+'</a>'}).join('');
    return '<article class="dai-card card-hover"><div class="dai-chips"><span class="dai-chip gold">'+esc(s.eyebrow)+'</span><span class="dai-chip live">'+esc(s.status)+' · signals live since '+day(s.live_since)+'</span></div>'+
      '<h3>'+esc(s.name)+'</h3><p>'+esc(s.tagline)+'</p><div class="dai-chips">'+s.assets.map(function(a){return '<span class="dai-chip">'+esc(a)+'</span>'}).join('')+
      '<span class="dai-chip">Hold '+esc(s.horizon)+'</span><span class="dai-chip">'+esc(s.rebalance)+'</span></div><div class="dai-stats">'+st+'</div>'+
      '<div class="dai-sig"><i></i><span>'+esc(s.signal)+' <span style="color:#8b90ab">· edition of '+day(s.signal_asof)+'</span></span></div><div class="dai-links">'+links+'</div></article>';
  }
  function groups(){var g={},o=[];reg.strategies.forEach(function(s){if(!g[s.group]){g[s.group]=[];o.push(s.group)}g[s.group].push(s)});return o.map(function(k){return[k,g[k]]})}
  function bar(cur){
    var h=groups().map(function(x){return '<div class="dai-grp"><span>'+esc(x[0])+' strategies</span><div>'+x[1].map(function(s){return '<button class="dai-pill'+(s.id===cur?' on':'')+'" data-id="'+s.id+'">'+esc(s.name)+'</button>'}).join('')+'</div></div>'}).join('');
    var el=document.getElementById('dai-bar');el.innerHTML='<div class="in">'+h+'</div>';
    el.querySelectorAll('.dai-pill[data-id]').forEach(function(b){b.onclick=function(){location.hash=(cur===b.dataset.id)?'':b.dataset.id+'/now'}});
  }
  function overview(){
    var cards=reg.strategies.map(card).join('');
    if(reg.strategies.length<3)cards+='<article class="dai-card ghost"><div class="dai-chips"><span class="dai-chip">In preparation</span></div><p style="color:#8b90ab">More Discretionary AI strategies are being prepared. Each one appears here with the same four views: what is on now, the strategy document, the backtest and every trade.</p></article>';
    var rows=reg.strategies.map(function(s){var c=s.compare;return '<tr><td><a href="#'+s.id+'/now" style="color:#9a6f12;font-weight:600;text-decoration:none">'+esc(s.name)+'</a></td><td>'+esc(s.assets.join(', '))+'</td><td class="'+cl(c.ytd)+'">'+fmt(c.ytd,'%')+'</td><td class="'+cl(c.since_live)+'">'+fmt(c.since_live,'%')+'</td><td>'+fmt(c.ann,'%')+'</td><td>'+fmt(c.vol,'%').replace('+','')+'</td><td>'+fmt(c.sharpe,'')+'</td><td class="dai-neg">'+fmt(c.maxdd,'%')+'</td><td>'+day(s.asof)+'</td></tr>'}).join('');
    document.getElementById('dai-view').innerHTML=document.getElementById('dai-intro').innerHTML+
      '<div class="dai-cards">'+cards+'</div>'+
      '<h2 class="font-serif text-2xl font-bold text-vr-text" style="margin:56px 0 6px">Side by side</h2><p class="text-vr-muted" style="font-size:14px;margin:0 0 12px">Paper returns since the first live signal and this year; backtest statistics over each strategy\'s full history.</p>'+
      '<div style="overflow-x:auto"><table class="dai-cmp"><thead><tr><th>Strategy</th><th>Instruments</th><th>YTD</th><th>Since live signals</th><th>Backtest return / yr</th><th>Vol</th><th>Sharpe</th><th>Max DD</th><th>As of</th></tr></thead><tbody>'+rows+'</tbody></table></div>';
  }
  var frame=null;
  function strategy(s,tab){
    var t=s.tabs.filter(function(x){return x.id===tab})[0]||s.tabs[0];
    var tabs=s.tabs.map(function(x){return '<a href="#'+s.id+'/'+x.id+'" class="'+(x.id===t.id?'on':'')+'">'+esc(x.label)+'</a>'}).join('');
    document.getElementById('dai-view').innerHTML='<div class="flex items-center gap-2 mb-4"><span class="w-6 h-px bg-vr-gold"></span><span class="text-vr-gold text-xs font-semibold tracking-widest uppercase">'+esc(s.eyebrow)+'</span></div>'+
      '<h1 class="font-serif text-4xl md:text-5xl font-bold text-vr-text mb-4">'+esc(s.name)+'</h1><p class="text-vr-muted text-lg leading-relaxed max-w-3xl">'+esc(s.tagline)+'</p>'+
      '<div class="dai-tabs">'+tabs+'<a href="'+esc(t.url)+'" target="_blank" rel="noopener" style="margin-left:auto;font-weight:500;font-size:13px">Open full page ↗</a></div>'+
      '<iframe class="dai-frame" id="dai-frame" title="'+esc(s.name+' — '+t.label)+'" src="'+esc(t.url)+'"></iframe>';
    frame=document.getElementById('dai-frame');
  }
  function route(){
    var h=decodeURIComponent(location.hash.replace(/^#/,'')).split('/'),s=reg.strategies.filter(function(x){return x.id===h[0]})[0];
    bar(s?s.id:null);
    if(s){strategy(s,h[1]||'now');var v=document.getElementById('dai-anchor');if(v&&window.scrollY>v.offsetTop)window.scrollTo({top:v.offsetTop-90})}else{overview()}
  }
  window.addEventListener('message',function(ev){if(ev.origin!==location.origin||!ev.data||!ev.data.daiHeight||!frame)return;frame.style.height=Math.max(600,ev.data.daiHeight+24)+'px'});
  window.addEventListener('hashchange',route);
  route();
  fetch(REG,{cache:'no-store'}).then(function(r){if(!r.ok)throw 0;return r.json()}).then(function(d){if(d&&d.strategies&&d.strategies.length){var same=JSON.stringify(d)===JSON.stringify(reg);reg=d;if(!same&&!frame)route();else bar((location.hash.slice(1).split('/')[0])||null)}}).catch(function(){});
})();
"""

HUB_LEDE = ("Strategies built on AI-written research. An AI analyst reads the macro data, central-bank decisions, company "
            "filings and news, and publishes its views; each strategy here turns those views into positions with stated "
            "sizing, holding and risk rules, and shows what it holds now. Purely rule-based strategies stay under "
            '<a href="/strategies/" class="text-vr-gold">Systematic Strategies</a>.')


def hub_main(reg: dict) -> str:
    intro = f"""<div class="mb-12"><div class="flex items-center gap-2 mb-4"><span class="w-6 h-px bg-vr-gold"></span>
<span class="text-vr-gold text-xs font-semibold tracking-widest uppercase">Discretionary AI</span></div>
<h1 class="font-serif text-4xl md:text-5xl font-bold text-vr-text mb-4">Discretionary AI Strategies</h1>
<p class="text-vr-muted text-lg leading-relaxed max-w-3xl">{HUB_LEDE}</p>
<div class="dai-how"><div><b>What is on now</b><span>current signals, open positions, MTD / QTD / YTD and since-entry P&amp;L, the indicators being watched</span></div>
<div><b>Strategy</b><span>the strategy document: signal source, rules, sizing, risk</span></div>
<div><b>Backtest</b><span>history, risk statistics, calendar returns, alternatives tested</span></div>
<div><b>Trades</b><span>every trade, open and closed, with downloads</span></div></div></div>"""
    return f"""<main class="relative z-10 min-h-screen">
<style>{HUB_CSS}</style>
<div class="pt-16">
<div class="dai-bar" id="dai-bar"></div>
<div class="max-w-7xl mx-auto px-6 pt-12 pb-24" id="dai-anchor">
<template id="dai-intro">{intro}</template>
<div id="dai-view">{intro}<noscript><p class="text-vr-muted">Strategies: {" · ".join(f'<a class="text-vr-gold" href="{s["tabs"][0]["url"]}">{e(s["name"])}</a>' for s in reg["strategies"])}</p></noscript></div>
</div></div>
<script>window.__DAI__={json.dumps(reg, separators=(",", ":")).replace("</", "<\\/")};</script>
<script>{HUB_JS}</script>
</main>"""


def hub_page(current: str, reg: dict) -> str:
    h = re.sub(r"<main[\s\S]*?</main>", lambda m: hub_main(reg), current, count=1)
    h = re.sub(r'<meta name="description" content="[^"]*"/>',
               '<meta name="description" content="Discretionary AI strategies on ZembiHF: AI-written research turned into positions with stated rules, with live signals, positions and performance."/>', h, count=1)
    return h


def redirect_page() -> str:
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>CycleCarry — ZembiHF</title>'
            f'<meta http-equiv="refresh" content="0;url=/discretionary-ai/#{SID}/now"><link rel="canonical" href="/discretionary-ai/#{SID}/now">'
            f'</head><body><a href="/discretionary-ai/#{SID}/now">CycleCarry</a></body></html>')


# ----------------------------------------------------------------------------- build / deploy
def build() -> tuple[dict, dict]:
    S = json.loads((LIVE / "state.json").read_text())
    if (BUILD / "discretionary-ai" / SID).exists():       # the hub and registry are rebuilt only by deploy()
        shutil.rmtree(BUILD / "discretionary-ai" / SID)
    pages = {f"discretionary-ai/{SID}/now/index.html": page_now(S),
             f"discretionary-ai/{SID}/strategy/index.html": page_strategy(),
             f"discretionary-ai/{SID}/backtest/index.html": page_backtest(S),
             f"discretionary-ai/{SID}/trades/index.html": page_trades(S),
             f"discretionary-ai/{SID}/index.html": redirect_page()}
    files = {f"discretionary-ai/{SID}/data/fx_trades.csv": (LIVE / "fx_trades.csv").read_bytes(),
             f"discretionary-ai/{SID}/data/curve_trades.csv": (LIVE / "curve_trades.csv").read_bytes(),
             f"discretionary-ai/{SID}/data/monthly.csv": (LIVE / "monthly.csv").read_bytes(),
             f"data/discretionary-ai/{SID}.json": (LIVE / "state.json").read_bytes()}
    for f in JFILES:
        if (LIVE / "journal" / f).exists():
            files[f"discretionary-ai/{SID}/data/journal/{f}"] = (LIVE / "journal" / f).read_bytes()
    for f in sorted((LIVE / "journal" / "snapshots").glob("*.json")):   # also the journal's off-git copy
        files[f"discretionary-ai/{SID}/data/journal/snapshots/{f.name}"] = f.read_bytes()
    for k, v in pages.items():
        p = BUILD / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(v)
    for k, v in files.items():
        p = BUILD / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(v)
    return S, {**{k: v.encode() for k, v in pages.items()}, **files}


def s3():
    import boto3
    sess = boto3.Session(aws_access_key_id=os.environ.get("AWS_Key") or os.environ.get("AWS_ACCESS_KEY_ID"),
                         aws_secret_access_key=os.environ.get("AWS_Pass") or os.environ.get("AWS_SECRET_ACCESS_KEY"))
    return sess.client("s3"), sess.client("cloudfront")


def ctype(k: str) -> dict:
    if k.endswith(".html"):
        return HTML_H
    if k.endswith(".json"):
        return {"ContentType": "application/json", "CacheControl": "public, max-age=60, must-revalidate"}
    if k.endswith(".csv"):
        return {"ContentType": "text/csv; charset=utf-8", "CacheControl": "public, max-age=300"}
    return {}


def deploy(S: dict, files: dict) -> None:
    c, cf = s3()
    get = lambda k: c.get_object(Bucket=BUCKET, Key=f"{PREFIX}/{k}")["Body"].read()  # noqa: E731
    stamp = time.strftime("%Y%m%d-%H%M%S")
    # registry: upsert this strategy, keep any other strategy's entry
    try:
        reg = json.loads(get("data/discretionary-ai/registry.json"))
    except c.exceptions.NoSuchKey:
        reg = {"strategies": []}
    reg["strategies"] = [x for x in reg.get("strategies", []) if x.get("id") != SID] + [registry_entry(S)]
    reg["updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    files["data/discretionary-ai/registry.json"] = json.dumps(reg, indent=1).encode()
    # hub: the live page with <main> rebuilt
    cur = get("discretionary-ai/index.html").decode()
    files["discretionary-ai/index.html"] = hub_page(cur, reg).encode()
    (BUILD / "discretionary-ai").mkdir(parents=True, exist_ok=True)
    (BUILD / "discretionary-ai" / "index.html").write_bytes(files["discretionary-ai/index.html"])
    (BUILD / "data" / "discretionary-ai").mkdir(parents=True, exist_ok=True)
    (BUILD / "data" / "discretionary-ai" / "registry.json").write_bytes(files["data/discretionary-ai/registry.json"])
    # back up every object this deploy replaces
    for k in files:
        try:
            old = get(k)
        except c.exceptions.NoSuchKey:
            continue
        c.put_object(Bucket=BUCKET, Key=f"{PREFIX}/backups/{stamp}-discretionary/{k}", Body=old, **ctype(k))
    for k, v in files.items():
        c.put_object(Bucket=BUCKET, Key=f"{PREFIX}/{k}", Body=v, **ctype(k))
        print("put", k, len(v))
    inv = cf.create_invalidation(DistributionId=DIST, InvalidationBatch={
        "Paths": {"Quantity": 2, "Items": ["/discretionary-ai/*", "/data/discretionary-ai/*"]},
        "CallerReference": f"dai-{stamp}"})
    print("backups under", f"backups/{stamp}-discretionary/", "| invalidation", inv["Invalidation"]["Id"])


def main() -> None:
    S, files = build()
    print("built", len(files), "files into", BUILD.relative_to(ROOT))
    if "--deploy" in sys.argv:
        deploy(S, files)


if __name__ == "__main__":
    main()
