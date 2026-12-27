#!/usr/bin/env python3
"""CycleCarry trading journal - the record as it was seen, never rewritten.

    python scripts/strategy_journal.py        # after strategy_live.py

strategy_live.py re-runs the whole book from 2008 on every refresh, so its numbers
can move when data are revised (BIS replacing the ECB splice, a corrected yield,
a re-read chart). The journal keeps what each refresh showed:

    data/strategy/live/journal/
      nav.csv          daily returns (% of capital) for the mix, FX and curves since live
                       signals began. A day is final two business days after it; final days
                       are never changed. Newer days are provisional and refreshed each run.
      trades.csv       every trade opened, or still open, since live signals began. Entry
                       terms are frozen when first recorded and exit terms when first seen
                       closed; open trades carry their latest mark.
      editions.csv     the decision at each edition: dollar filter, crosses opened or
                       blocked, exits, curve calls. Frozen when first recorded.
      snapshots/       the full "what is on now" state at the first refresh after each
                       edition (<edition>.json).
      revisions.csv    every place where a later run of the model disagreed with the
                       record (the record is kept; the difference is logged here).
      runs.csv         one line per refresh: when, data through, edition, headline returns.

Rows recorded on the journal's first run (27 Dec 2026), for 28 Sep - 26 Dec 2026, are
marked source=backfill: they were rebuilt from the model, not recorded at the time.

It then rewrites the performance periods in state.json from the recorded track record
(the model's series before live signals, the journal's from then on) and adds a
"journal" section that the site reads.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
LIVE = ROOT / "data" / "strategy" / "live"
J = LIVE / "journal"
FX_W = 0.65
FINAL_LAG = 2            # business days after which a day's return is final
TOL_NAV = 0.005          # pp of capital: a final day recomputed further away is logged
TOL_RET = 0.05           # pp: a closed trade's return recomputed further away is logged
NAV_COLS = ["date", "mix", "fx", "curves", "status", "source", "recorded"]
TRADE_COLS = ["id", "book", "edition", "instrument", "long", "short", "direction", "entry_date", "entry_level",
              "notional_entry_pct", "cross_vol_pct", "stop_pct", "status", "mark_date", "days", "ret",
              "ret_unit", "contrib_pct", "mix_contrib_pct", "exit_date", "exit_level", "exit_reason", "source",
              "first_recorded", "closed_recorded", "note"]
ED_COLS = ["edition", "entry", "usd_3m", "blocked", "decision", "opened", "candidates", "closed", "open_after",
           "leverage", "curve_calls", "curve_opened", "long_list", "funding_list", "source", "first_recorded"]
REV_COLS = ["run", "kind", "key", "field", "recorded", "recomputed"]


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def load(name: str, cols: list[str]) -> pd.DataFrame:
    f = J / name
    if f.exists():
        return pd.read_csv(f, dtype=str, keep_default_na=False)
    return pd.DataFrame(columns=cols, dtype=str)


def fnum(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return float("nan")


# ----------------------------------------------------------------------------- track record
def update_nav(daily: pd.DataFrame, start: str, asof: pd.Timestamp, run: str, revs: list) -> pd.DataFrame:
    nav = load("nav.csv", NAV_COLS)
    first = nav.empty
    cutoff = asof - pd.offsets.BDay(FINAL_LAG)
    rec = nav.set_index("date").to_dict("index")
    for dt, r in daily.loc[start:].iterrows():
        k = str(dt.date())
        vals = {c: f"{r[c]:.6f}" for c in ("mix", "fx", "curves")}
        status = "final" if dt <= cutoff else "provisional"
        old = rec.get(k)
        if old is not None and old["status"] == "final":
            for c in ("mix", "fx", "curves"):
                if abs(fnum(old[c]) - r[c]) > TOL_NAV:
                    revs.append(dict(run=run, kind="nav", key=k, field=c, recorded=old[c], recomputed=vals[c]))
            continue
        src = old["source"] if old is not None else ("backfill" if first else "live")
        rec[k] = dict(**vals, status=status, source=src, recorded=run[:10])
    out = pd.DataFrame([dict(date=k, **v) for k, v in sorted(rec.items())], columns=NAV_COLS)
    return out


def recorded_series(daily: pd.DataFrame, nav: pd.DataFrame) -> pd.DataFrame:
    """The model's daily returns before live signals, the journal's from then on."""
    n = nav.set_index(pd.to_datetime(nav.date))[["mix", "fx", "curves"]].astype(float)
    out = daily.copy()
    out.loc[n.index.intersection(out.index)] = n.loc[n.index.intersection(out.index)]
    return out


def periods(ser: pd.DataFrame, model: pd.DataFrame, asof: pd.Timestamp, live_from: str,
            model_periods: list[dict]) -> list[dict]:
    q0 = pd.Timestamp(asof.year, 3 * ((asof.month - 1) // 3) + 1, 1)
    spec = {"MTD": pd.Timestamp(asof.year, asof.month, 1), "QTD": q0, "YTD": pd.Timestamp(asof.year, 1, 1),
            "Last 12 months": asof - pd.DateOffset(years=1) + pd.Timedelta(days=1),
            "Since live signals": pd.Timestamp(live_from)}
    out = []
    for r in model_periods:
        row = dict(r)
        a = spec.get(r["label"])
        if a is not None and a >= ser.index[0]:
            for k in ("mix", "fx", "curves"):
                row[k] = round(float(ser[k].loc[a:asof].sum()), 2)
        elif r["label"] == "Since inception":      # model total, corrected by the journal's live window
            lw = pd.Timestamp(live_from)
            for k in ("mix", "fx", "curves"):
                adj = float(ser[k].loc[lw:asof].sum()) - float(model[k].loc[lw:asof].sum())
                row[k] = round(r[k] + adj, 2)
                yrs = (asof - pd.Timestamp(r["start"])).days / 365.25
                row[f"{k}_ann"] = round(row[k] / yrs, 2)
        out.append(row)
    return out


# ----------------------------------------------------------------------------- trades
def cross_level(fx: pd.DataFrame, lo: str, sh: str, dt: str) -> str:
    """Units of the short currency per one unit of the long currency on that day."""
    if not dt:
        return ""
    r = fx.loc[:dt].ffill().iloc[-1]
    v = r[lo] / r[sh]
    return np.format_float_positional(v, precision=6, unique=False, fractional=False, trim="-")


def update_trades(S: dict, fx: pd.DataFrame, start: str, asof: str, run: str, revs: list) -> pd.DataFrame:
    led = load("trades.csv", TRADE_COLS)
    first = led.empty
    rec = {r["id"]: dict(r) for r in led.to_dict("records")}
    ft = pd.read_csv(LIVE / "fx_trades.csv", dtype={"exit": str}).fillna("")
    ct = pd.read_csv(LIVE / "curve_trades.csv", dtype={"exit_date": str}).fillna("")
    seen = set()
    rows = []
    for r in ft.itertuples():
        if r.exit and r.exit < start:
            continue
        rows.append(dict(id=f"FX|{r.edition}|{r.long}/{r.short}", book="FX", edition=r.edition,
                         instrument=f"{r.long}/{r.short}", long=r.long, short=r.short, direction="long/short",
                         entry_date=r.entry, entry_level=cross_level(fx, r.long, r.short, r.entry),
                         notional_entry_pct=f"{r.notional_entry_pct:.2f}", cross_vol_pct=f"{r.cross_vol_pct:.1f}",
                         stop_pct=f"{r.stop_pct:.1f}", closed=bool(r.exit), days=str(r.days), ret=f"{r.ret_pct:.2f}",
                         ret_unit="%", contrib_pct=f"{r.contrib_pct:.3f}",
                         mix_contrib_pct=f"{FX_W * r.contrib_pct:.3f}", exit_date=r.exit,
                         exit_level=cross_level(fx, r.long, r.short, r.exit) if r.exit else "",
                         exit_reason=r.exit_reason if r.exit else ""))
    for r in ct.itertuples():
        if r.exit_date and r.exit_date < start:
            continue
        rows.append(dict(id=f"CV|{r.edition}|{r.cc}", book="Curve", edition=r.edition,
                         instrument=f"{r.cc} 2s10s {r.call}", long="", short="", direction=r.call,
                         entry_date=r.entry, entry_level="", notional_entry_pct=f"{r.weight:.4f}",
                         cross_vol_pct=f"{r.spread_vol_bp_month}", stop_pct="-75bp", closed=bool(r.exit_date),
                         days=str(r.days), ret=str(r.gain_bp), ret_unit="bp", contrib_pct="", mix_contrib_pct="",
                         exit_date=r.exit_date, exit_level="", exit_reason=r.exit if r.exit_date else ""))
    frozen_entry = ["edition", "instrument", "entry_date", "entry_level", "notional_entry_pct", "cross_vol_pct",
                    "stop_pct"]
    for n in rows:
        k = n["id"]
        seen.add(k)
        old = rec.get(k)
        if old is None:
            src = "backfill" if first else "live"
            late = (not first) and (pd.Timestamp(run[:10]) - pd.Timestamp(n["entry_date"])).days > 7
            rec[k] = {c: n.get(c, "") for c in TRADE_COLS}
            rec[k].update(source=src, first_recorded=run[:10], note="recorded late (model revision)" if late else "")
            old = rec[k]
            if n["closed"]:
                old["closed_recorded"] = run[:10]
        else:
            for c in frozen_entry:
                if str(old[c]) != str(n[c]):
                    revs.append(dict(run=run, kind="trade", key=k, field=c, recorded=old[c], recomputed=n[c]))
        if old["status"] == "closed":
            for c in ("exit_date", "exit_reason"):
                if str(old[c]) != str(n[c]):
                    revs.append(dict(run=run, kind="trade", key=k, field=c, recorded=old[c], recomputed=n[c] or "open"))
            if abs(fnum(old["ret"]) - fnum(n["ret"])) > (TOL_RET if n["ret_unit"] == "%" else 1):
                revs.append(dict(run=run, kind="trade", key=k, field="ret", recorded=old["ret"], recomputed=n["ret"]))
            continue
        # open in the record: take the latest mark, close it if the model closed it
        old.update(days=n["days"], ret=n["ret"], contrib_pct=n["contrib_pct"], mix_contrib_pct=n["mix_contrib_pct"],
                   mark_date=n["exit_date"] or asof)
        if n["closed"]:
            old.update(status="closed", exit_date=n["exit_date"], exit_level=n["exit_level"],
                       exit_reason=n["exit_reason"], closed_recorded=old.get("closed_recorded") or run[:10])
        else:
            old["status"] = "open"
    for k, old in rec.items():
        if k not in seen and old["status"] == "open":
            revs.append(dict(run=run, kind="trade", key=k, field="exists", recorded="open", recomputed="not in model"))
            old.update(status="withdrawn", note="no longer produced by the model; see revisions.csv")
    out = pd.DataFrame(list(rec.values()), columns=TRADE_COLS)
    return out.sort_values(["entry_date", "id"]).reset_index(drop=True)


# ----------------------------------------------------------------------------- editions
def update_editions(S: dict, run: str, revs: list) -> pd.DataFrame:
    eds = load("editions.csv", ED_COLS)
    first = eds.empty
    rec = {r["edition"]: dict(r) for r in eds.to_dict("records")}
    snap_dir = J / "snapshots"
    snap_dir.mkdir(parents=True, exist_ok=True)
    for x in S["signals"].get("edition_log", []):
        if x["blocked"]:
            dec = "blocked by the dollar filter"
        elif x["opened"]:
            dec = "opened " + ", ".join(x["opened"])
        else:
            dec = "no new cross"
        new = dict(edition=x["edition"], entry=x["entry"], usd_3m=f"{x['usd_3m']:.2f}", blocked=str(x["blocked"]),
                   decision=dec, opened=" ".join(x["opened"]), candidates=" ".join(x["candidates"]),
                   closed="; ".join(f"{c['cross']} {c['reason']} {c['ret']:+.1f}%" for c in x["closed"]),
                   open_after=str(x["open_after"]), leverage=f"{x['leverage']:.2f}",
                   curve_calls=" | ".join(x["curve_calls"]), curve_opened=" | ".join(x["curve_opened"]),
                   long_list=" ".join(x["long_list"]), funding_list=" ".join(x["funding_list"]))
        old = rec.get(x["edition"])
        if old is None:
            rec[x["edition"]] = dict(new, source="backfill" if first else "live", first_recorded=run[:10])
        else:
            for c in ("blocked", "opened", "candidates", "closed", "curve_opened"):
                if str(old[c]) != str(new[c]):
                    revs.append(dict(run=run, kind="edition", key=x["edition"], field=c, recorded=old[c],
                                     recomputed=new[c]))
    # snapshot of the whole state at the first refresh that saw the latest edition
    last = S["asof"]["edition"]
    f = snap_dir / f"{last}.json"
    if not f.exists():
        keep = {k: v for k, v in S.items() if k not in ("performance", "journal")}
        keep["signals"] = {k: v for k, v in S["signals"].items() if k not in ("edition_log",)}
        keep["signals"]["dollar"] = {k: v for k, v in S["signals"]["dollar"].items() if k != "history"}
        keep["performance"] = {k: S["performance"][k] for k in ("periods", "drawdown_now")}
        keep["recorded"] = run
        f.write_text(json.dumps(keep, indent=1, default=str))
    return pd.DataFrame(list(rec.values()), columns=ED_COLS).sort_values("edition").reset_index(drop=True)


# ----------------------------------------------------------------------------- main
def main() -> None:
    J.mkdir(parents=True, exist_ok=True)
    run = now()
    S = json.loads((LIVE / "state.json").read_text())
    A = S["asof"]
    asof = pd.Timestamp(A["market"])
    start = S["performance"]["periods"][[p["label"] for p in S["performance"]["periods"]].index(
        "Since live signals")]["start"]
    daily = pd.read_csv(LIVE / "daily.csv", index_col=0, parse_dates=True)
    fx = pd.read_csv(ROOT / "data" / "strategy" / "fx_daily.csv", index_col=0, parse_dates=True)
    revs: list = []

    nav = update_nav(daily, start, asof, run, revs)
    trades = update_trades(S, fx, start, A["market"], run, revs)
    eds = update_editions(S, run, revs)

    rv = load("revisions.csv", REV_COLS)
    if revs:
        rv = pd.concat([rv, pd.DataFrame(revs, columns=REV_COLS)], ignore_index=True)
    nav.to_csv(J / "nav.csv", index=False)
    trades.to_csv(J / "trades.csv", index=False)
    eds.to_csv(J / "editions.csv", index=False)
    rv.to_csv(J / "revisions.csv", index=False)

    ser = recorded_series(daily, nav)
    model_p = S["performance"]["periods"]
    S["performance"]["periods_model"] = model_p
    S["performance"]["periods"] = periods(ser, daily, asof, start, model_p)
    fin = nav[nav.status == "final"]
    eq = ser.loc[start:].cumsum()
    S["journal"] = dict(
        start=start, nav_days=int(len(nav)), final_through=fin.date.iloc[-1] if len(fin) else None,
        backfill_through=nav[nav.source == "backfill"].date.max() if (nav.source == "backfill").any() else None,
        live_from=nav[nav.source == "live"].date.min() if (nav.source == "live").any() else None,
        trades=int(len(trades)), trades_open=int((trades.status == "open").sum()),
        trades_closed=int((trades.status == "closed").sum()), editions=int(len(eds)),
        revisions=int(len(rv)), revisions_this_run=len(revs), updated=run,
        equity=[dict(date=str(i.date()), mix=round(float(v), 3)) for i, v in eq["mix"].items()])
    (LIVE / "state.json").write_text(json.dumps(S, indent=1, default=str))

    per = {p["label"]: p for p in S["performance"]["periods"]}
    line = dict(run=run, market=A["market"], edition=A["edition"], mtd=per["MTD"]["mix"], qtd=per["QTD"]["mix"],
                ytd=per["YTD"]["mix"], since_live=per["Since live signals"]["mix"],
                open_fx=sum(1 for t in S["positions"]["fx"]), dollar_blocked=S["signals"]["dollar"]["blocked"],
                revisions=len(revs))
    runs = load("runs.csv", list(line))
    pd.concat([runs, pd.DataFrame([line]).astype(str)], ignore_index=True).to_csv(J / "runs.csv", index=False)
    print(f"journal: {len(nav)} days ({len(fin)} final, through {S['journal']['final_through']}), "
          f"{len(trades)} trades ({S['journal']['trades_open']} open), {len(eds)} editions, "
          f"{len(revs)} new revisions")
    if revs:
        for r in revs[:20]:
            print("  revision:", r)


if __name__ == "__main__":
    main()
