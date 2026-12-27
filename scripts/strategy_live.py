#!/usr/bin/env python3
"""CycleCarry - the live book: positions, performance and the indicators behind them.

    python scripts/strategy_live.py          # writes data/strategy/live/state.json

CycleCarry is the best-mix backtest of reports/strategy/STRATEGY.md run forward to
the last market day: 65% of risk in FX-A with the dollar filter, 35% in the CV-R
curve book (real 2s10s), each book at a 10% volatility target. The signals are
every Cycle Monitor edition - the retro editions through 2026-09-13 and, after
that, the editions published live (scripts/strategy_live_editions.py).

Same engine as the backtest (strategy_backtest.py, strategy_curves_real.py), with
one difference: positions still open are marked to market, not charged the exit
cost the backtest books on its last day.

Returns are simple sums of daily returns in % of capital, as in the backtest.
"""
from __future__ import annotations

import json
import sys
import warnings
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import strategy_backtest as B          # noqa: E402
import strategy_curves_real as CR      # noqa: E402

OUT = ROOT / "data" / "strategy" / "live"
FX_W = CR.FX_WEIGHT
TARGET = 0.10
NAME = "CycleCarry"
START = "2008-02"
TESTED = ["US", "XM", "JP", "GB", "CA", "AU", "CH", "SE", "NO", "HU", "PL", "MX", "CL"]


def pct(x, nd=2):
    return None if x is None or not np.isfinite(x) else round(100 * float(x), nd)


def d(i):
    return str(B.IDX[min(i, B.LAST)].date())


# ----------------------------------------------------------------------------- FX book, marked to market
def fx_book():
    s_bt, log = B.fx_final(usd_max=B.USD_MAX, log=True)
    T = B.LAST_FX_TRADES
    n, k = len(B.IDX), len(B.CCYS)
    W = np.zeros((n + 1, k))                       # one row past the data: open trades stay on
    for t in T:
        end = n if t["exit_reason"] == "open" else t["i1"]
        if end > t["i0"]:
            W[t["i0"]:end, B.CI[t["lo"]]] += t["w"]
            W[t["i0"]:end, B.CI[t["sh"]]] -= t["w"]
    gross = np.r_[0.0, (W[:n - 1] * B.RET[1:]).sum(1)]
    turn = (np.abs(np.diff(np.vstack([np.zeros(k), W[:n]]), axis=0)) * B.COST).sum(1)
    roll = (np.abs(W[:n]) * B.COST).sum(1) / 63
    raw = pd.Series(gross - np.r_[0.0, turn[1:]] - np.r_[0.0, roll[:-1]], index=B.IDX)
    rv = raw.rolling(63, min_periods=21).std().shift(1) * np.sqrt(252)
    lev = (TARGET / rv).clip(upper=4.0)
    lv = pd.Series(np.nan, index=B.IDX)
    for e in B.EDS:
        lv.iloc[B.E0[e]] = lev.iloc[B.E0[e]]
    lv = lv.ffill().fillna(0.0)
    s = raw * lv
    # identical to the backtest except the backtest's last day (exit costs of the open book)
    assert np.allclose(s.values[:-1], s_bt.values[:-1], atol=1e-12)
    L = lv.values
    for t in T:
        lo, sh, i0 = B.CI[t["lo"]], B.CI[t["sh"]], t["i0"]
        i1 = B.LAST if t["exit_reason"] == "open" else t["i1"]
        c = B.COST[lo] + B.COST[sh]
        dd = (B.RET[i0 + 1:i1 + 1, lo] - B.RET[i0 + 1:i1 + 1, sh])
        contrib = t["w"] * (dd * L[i0 + 1:i1 + 1]).sum()
        contrib -= t["w"] * c * (L[i0] + (L[i1] if t["exit_reason"] != "open" else 0.0))
        contrib -= t["w"] * c / 63 * L[i0 + 1:i1 + 1].sum()
        t["contrib"] = contrib
        t["path"] = B.path(t["lo"], t["sh"], i0, i1)
        t["lev_now"] = L[B.LAST]
    return s, lv, T, log


# ----------------------------------------------------------------------------- curve book (CV-R), daily
def curve_book():
    Y = CR.load_yields()
    tr = CR.real_calls(Y)
    pnl = np.zeros(len(B.IDX))
    for t in tr:
        w = 1.0 / t["vm"] / 12
        pnl[t["i0"] + 1:t["i0"] + 1 + len(t["dP"])] += w * t["dP"]
        c = CR.COST_EM.get(t["cc"], CR.COST_G10)
        pnl[t["i0"] + 1] -= w * c
        if t["exit"] != "open":
            pnl[min(t["i0"] + len(t["dP"]), B.LAST)] -= w * c
    daily = pd.Series(pnl, index=B.IDX)
    m = daily.groupby(daily.index.to_period("M")).sum().loc[START:]
    rv = m.expanding(12).std().shift(1)
    rv = rv.fillna(m.iloc[:12].std()) * np.sqrt(12)
    f = (TARGET / rv)
    scaled = daily.loc[str(pd.Period(START).start_time.date()):] * daily.loc[
        str(pd.Period(START).start_time.date()):].index.to_period("M").map(f).values
    return scaled, tr, Y


# ----------------------------------------------------------------------------- statistics
def monthly_stats(x: pd.Series) -> dict:
    ann, vol = x.mean() * 12, x.std() * np.sqrt(12)
    dn = x[x < 0].std() * np.sqrt(12)
    eq = x.cumsum()
    dd = eq - eq.cummax()
    under = (dd < 0).astype(int)
    longest = int(under.groupby((under != under.shift()).cumsum()).sum().max())
    yr = x.groupby(x.index.year).sum()
    q = x.quantile(0.05)
    return dict(ann_ret=pct(ann, 1), vol=pct(vol, 1), sharpe=round(ann / vol, 2), sortino=round(ann / dn, 2),
                max_dd=pct(dd.min(), 1), longest_dd_months=longest, months_up=pct((x > 0).mean(), 0),
                worst_month=pct(x.min(), 1), worst_month_date=str(x.idxmin()), best_month=pct(x.max(), 1),
                var95_month=pct(q, 1), es95_month=pct(x[x <= q].mean(), 1),
                up_years=f"{int((yr > 0).sum())}/{len(yr)}", worst_year=pct(yr.min(), 1),
                worst_year_date=int(yr.idxmin()), best_year=pct(yr.max(), 1), best_year_date=int(yr.idxmax()))


def periods(series: dict[str, pd.Series], asof: pd.Timestamp, live_from: str) -> list[dict]:
    q0 = pd.Timestamp(asof.year, 3 * ((asof.month - 1) // 3) + 1, 1)
    spec = [("MTD", pd.Timestamp(asof.year, asof.month, 1)), ("QTD", q0), ("YTD", pd.Timestamp(asof.year, 1, 1)),
            ("Last 12 months", asof - pd.DateOffset(years=1) + pd.Timedelta(days=1)),
            ("Since live signals", pd.Timestamp(live_from)), ("Since inception", pd.Period(START).start_time)]
    out = []
    for lab, a in spec:
        row = dict(label=lab, start=str(a.date()))
        for k, s in series.items():
            row[k] = pct(s.loc[a:asof].sum())
        if lab == "Since inception":
            yrs = (asof - a).days / 365.25
            row.update({f"{k}_ann": pct(s.loc[a:asof].sum() / yrs) for k, s in series.items()})
        out.append(row)
    return out


# ----------------------------------------------------------------------------- main
def main() -> None:
    fx_s, lv, T, fx_log = fx_book()
    cv_s, ctr, Y = curve_book()
    t0 = pd.Period(START).start_time
    fx_s = fx_s.loc[t0:]
    cv_s = cv_s.reindex(fx_s.index).fillna(0.0)
    mix = FX_W * fx_s + (1 - FX_W) * cv_s
    asof = B.IDX[B.LAST]
    ser = {"mix": mix, "fx": fx_s, "curves": cv_s}
    last_ed = B.EDS[-1]
    live_eds = B.LIVE_EDS
    first_live = live_eds[0] if live_eds else last_ed

    # monthly + yearly
    mon = pd.DataFrame({k: v.groupby(v.index.to_period("M")).sum() for k, v in ser.items()})
    full = mon.loc[:str((asof.to_period("M") - 1))] if asof.day < 25 else mon
    yearly = pd.DataFrame({k: v.groupby(v.index.year).sum() for k, v in ser.items()})
    stats = {k: monthly_stats(full[k]) for k in ser}
    stats_split = {e: monthly_stats(full["mix"].loc[a:b]) for e, a, b in
                   [("2008-18", "2008-01", "2018-12"), ("2019-26", "2019-01", "2026-12")]}
    corr = round(float(full.fx.corr(full.curves)), 2)
    eq = mix.cumsum()
    dd_now = float(eq.iloc[-1] - eq.max())

    # ---------------------------------------------------------------- signals at the last edition
    def edition_table(x):
        i = B.E0[x]
        g = B.FXT[B.FXT.edition == x].copy()
        g["vol"] = [B._RV.values[min(i, B.LAST), B.CI[c]] for c in g.ccy]
        g["score"] = B.score_final(g.assign(vol=g.vol))
        return g, g[g.fund].sort_values("score", ascending=False).reset_index(drop=True)

    e = last_ed
    i_e = B.E0[e]
    g, cred = edition_table(e)
    rank_now = cred.ccy.tolist()
    ranking = []
    for i, r in cred.iterrows():
        zone = "long list" if i < 6 else ("funding list" if i >= len(cred) - 6 else "")
        ranking.append(dict(rank=i + 1, ccy=r.ccy, score=round(float(r.score), 2), total=round(float(r.total), 2),
                            cycle=round(float(r.cycle), 2), carry=round(float(r.carry), 2),
                            valuation=round(float(r.valuation), 2), momentum=round(float(r.momentum), 2),
                            penalty=round(float(r.penalty), 2), vol=pct(r.vol, 1), zone=zone))
    for r in g[~g.fund].itertuples():
        ranking.append(dict(rank=None, ccy=r.ccy, score=None, total=round(float(r.total), 2), cycle=round(float(r.cycle), 2),
                            carry=round(float(r.carry), 2), valuation=round(float(r.valuation), 2),
                            momentum=round(float(r.momentum), 2), penalty=round(float(r.penalty), 2),
                            vol=pct(r.vol, 1), zone="excluded (penalty <= -1)"))
    um_now = B.usd_momentum(i_e)
    filt = bool(um_now > B.USD_MAX)
    picks = B.pick_crosses(B.score_final)
    cands = []
    for lo, sh in picks[e]:
        v = B.xvol(lo, sh, min(i_e, B.LAST))
        cands.append(dict(long=lo, short=sh, gap=round(float(cred.set_index("ccy").score[lo] - cred.set_index("ccy").score[sh]), 2),
                          cross_vol=pct(v, 1), stop=round(-2 * v * 50, 1),
                          notional_per_unit=round(0.10 / v / (3 * 12.6) * 100, 1)))
    next_ed = (pd.Timestamp(e) + pd.Timedelta(days=14)).date()
    ed_dates = [pd.Timestamp(e) + pd.Timedelta(days=14 * k) for k in range(1, 30)]

    def entry_of(ed):
        return pd.bdate_range(ed + pd.Timedelta(days=1), periods=1)[0]

    # dollar momentum history (daily, two years) and at each edition since the last retro one
    dm_hist = [dict(date=d(i), usd=pct(B.usd_momentum(i), 2)) for i in range(max(0, B.LAST - 520), B.LAST + 1)]
    dm_eds = [dict(edition=x, usd=pct(B.usd_momentum(B.E0[x]), 2), blocked=bool(B.usd_momentum(B.E0[x]) > B.USD_MAX))
              for x in B.EDS[-14:]]
    um_today = B.usd_momentum(B.LAST)

    # ---------------------------------------------------------------- open FX positions
    pos = []
    for t in T:
        if t["exit_reason"] != "open":
            continue
        i0 = t["i0"]
        p = t["path"]
        v = t["cross_vol_pct"] / 100
        stop = -2 * v * 0.5
        mh = pd.bdate_range(B.IDX[i0], periods=64)[-1]
        xh = pd.bdate_range(B.IDX[i0], periods=253)[-1]
        first_test = next((ed for ed in ed_dates if entry_of(ed) >= mh), None)
        rl = rank_now.index(t["lo"]) + 1 if t["lo"] in rank_now else None
        rs = len(rank_now) - rank_now.index(t["sh"]) if t["sh"] in rank_now else None
        keep = (rl is not None and rl <= 6) and (rs is not None and rs <= 6)
        if keep:
            status = "hold - both legs still in the lists"
        elif first_test is not None:
            status = f"signal faded - closes at the first edition after the minimum hold ({first_test.date()}) unless it returns"
        else:
            status = "signal faded"
        pos.append(dict(edition=t["edition"], entry=str(t["entry"]), long=t["lo"], short=t["sh"],
                        days=int(B.LAST - i0), ret=pct(p[-1]), cross_vol=t["cross_vol_pct"], stop=round(100 * stop, 1),
                        to_stop=round(100 * (p[-1] - stop), 1), contrib=pct(t["contrib"], 3),
                        notional=round(100 * t["w"] * t["lev_now"], 1), min_hold=str(mh.date()), max_hold=str(xh.date()),
                        long_rank=rl, short_rank_from_bottom=rs, keep=keep, status=status,
                        first_test=str(first_test.date()) if first_test is not None else None,
                        first_test_entry=str(entry_of(first_test).date()) if first_test is not None else None))
    pos.sort(key=lambda r: (r["entry"], r["long"]))
    expo = {}
    for t in T:
        if t["exit_reason"] == "open":
            expo[t["lo"]] = expo.get(t["lo"], 0) + t["w"] * t["lev_now"]
            expo[t["sh"]] = expo.get(t["sh"], 0) - t["w"] * t["lev_now"]
    exposure = sorted([dict(ccy=c, net=round(100 * x, 1)) for c, x in expo.items() if abs(x) > 1e-6],
                      key=lambda r: -r["net"])
    closed = [dict(edition=t["edition"], long=t["lo"], short=t["sh"], entry=str(t["entry"]), exit=str(t["exit"]),
                   days=int(t["days"]), ret=t["ret_pct"], contrib=pct(t["contrib"], 3), reason=t["exit_reason"])
              for t in T if t["exit_reason"] != "open" and pd.Timestamp(t["exit"]) >= asof - pd.Timedelta(days=200)]
    closed.sort(key=lambda r: r["exit"], reverse=True)
    tranches = []
    for x in B.EDS[-14:]:
        tr_ = [t for t in T if t["edition"] == x]
        tranches.append(dict(edition=x, entry=str(entry_of(pd.Timestamp(x)).date()),
                             crosses=[f"{t['lo']}/{t['sh']}" for t in tr_],
                             status="opened" if tr_ else ("blocked by the dollar filter" if B.usd_momentum(B.E0[x]) > B.USD_MAX
                                                          else "none")))

    # ---------------------------------------------------------------- decision log of every live edition
    # what the rules decided at each edition, frozen by strategy_journal.py on first sight
    edition_log = []
    for k, x in enumerate(live_eds):
        ent = entry_of(pd.Timestamp(x))
        prev = entry_of(pd.Timestamp(live_eds[k - 1])) if k else ent - pd.Timedelta(days=14)
        _, cr_x = edition_table(x)
        um = B.usd_momentum(B.E0[x])
        edition_log.append(dict(
            edition=x, entry=str(ent.date()), usd_3m=pct(um, 2), blocked=bool(um > B.USD_MAX),
            leverage=round(float(lv.iloc[min(B.E0[x], B.LAST)]), 2),
            long_list=cr_x.ccy.head(6).tolist(), funding_list=cr_x.ccy.tail(6).tolist()[::-1],
            candidates=[f"{lo}/{sh}" for lo, sh in picks.get(x, [])],
            opened=[f"{t['lo']}/{t['sh']}" for t in T if t["edition"] == x],
            closed=[dict(cross=f"{t['lo']}/{t['sh']}", edition=t["edition"], exit=str(t["exit"]), reason=(
                "signal faded" if str(t["exit_reason"]).startswith("signal faded") else t["exit_reason"]),
                ret=t["ret_pct"]) for t in T if t["exit_reason"] != "open" and prev < pd.Timestamp(t["exit"]) <= ent],
            open_after=sum(1 for t in T if pd.Timestamp(t["entry"]) <= ent and
                           (t["exit_reason"] == "open" or pd.Timestamp(t["exit"]) > ent)),
            curve_calls=[f"{r.cc} {r.call}" for r in B.CRV[B.CRV.edition == x].itertuples()
                         if r.cc in TESTED and r.verdict in ("SETUP", "EARLY_TURN") and r.call != "neutral"],
            curve_opened=[f"{t['cc']} {t['call']}" for t in ctr if t["edition"] == x]))

    # ---------------------------------------------------------------- curves
    cpos = []
    for t in ctr:
        if t["exit"] == "open":
            cpos.append(dict(edition=t["edition"], cc=t["cc"], call=t["call"], entry=d(t["i0"]),
                             gain_bp=t["gain_bp"], stop_bp=-75,
                             end=str(pd.bdate_range(B.IDX[t["i0"]], periods=127)[-1].date())))
    crecent = [dict(edition=t["edition"], cc=t["cc"], call=t["call"], gain_bp=t["gain_bp"], exit=t["exit"])
               for t in ctr if t["edition"] >= str((asof - pd.Timedelta(days=400)).date())]
    cl = B.CRV[B.CRV.edition == e]
    calls = [dict(cc=r.cc, call=r.call, stars=int(r.stars), slope=float(r.slope), z=float(r.slope_z),
                  phase=r.phase, verdict=r.verdict, tested=r.cc in TESTED,
                  trade=bool(r.cc in TESTED and r.verdict in ("SETUP", "EARLY_TURN") and r.call != "neutral"))
             for r in cl.itertuples()]
    ylev = []
    for cc in TESTED:
        y = Y[cc].dropna()
        if not len(y):
            continue
        last = y.index[-1]
        prev = y.loc[:last - pd.Timedelta(days=91)]
        sp = (y.y10 - y.y2) * 100
        call = next((c for c in calls if c["cc"] == cc), None)
        ylev.append(dict(cc=cc, asof=str(last.date()), y2=round(float(y.y2.iloc[-1]), 2), y10=round(float(y.y10.iloc[-1]), 2),
                         s2s10=round(float(sp.iloc[-1])), chg3m=round(float(sp.iloc[-1] - sp.loc[prev.index[-1]])) if len(prev) else None,
                         call=call["call"] if call else None, verdict=call["verdict"] if call else None))

    # ---------------------------------------------------------------- macro context from the last edition
    clock = pd.read_csv(OUT / "clock.csv")
    clock = clock[clock.edition == clock.edition.max()]
    pol = pd.read_csv(B.D / "policy_daily.csv", index_col=0, parse_dates=True).ffill()
    from cycle_analyzer.universe import COUNTRIES
    macro = []
    for r in clock.itertuples():
        c = COUNTRIES.get(r.cc)
        if c is None:
            continue
        p = pol[r.cc].dropna() if r.cc in pol else pd.Series(dtype=float)
        p6 = p.loc[:p.index[-1] - pd.Timedelta(days=182)] if len(p) else p
        macro.append(dict(cc=r.cc, ccy=c.ccy, name=c.name, phase=r.phase, heading=r.heading, eta=r.eta,
                          growth_z=r.growth_z, infl_z=r.infl_z,
                          policy=round(float(p.iloc[-1]), 2) if len(p) else None,
                          policy_6m=round(float(p.iloc[-1] - p6.iloc[-1]), 2) if len(p6) else None))
    plays = pd.read_csv(OUT / "plays.csv")
    plays = plays[plays.edition == plays.edition.max()].play.tolist()
    ctx = pd.read_csv(OUT / "context.csv")
    ctx = ctx[ctx.edition == ctx.edition.max()].drop(columns="edition").to_dict("records")

    # ---------------------------------------------------------------- full tables for the backtest / trades pages
    L_ = lv.values
    eras = [("2008-18", "2008-01", "2018-12"), ("2019-26", "2019-01", "2026-12"), ("All", "2008-01", "2026-12")]
    table = [dict(book=k, era=nm, **monthly_stats(full[k].loc[a:b])) for k in ser for nm, a, b in eras]
    ft = pd.DataFrame([dict(edition=t["edition"], long=t["lo"], short=t["sh"], entry=str(t["entry"]),
                            exit=str(t["exit"]) if t["exit_reason"] != "open" else "", days=int(t["days"]),
                            ret_pct=t["ret_pct"], cross_vol_pct=t["cross_vol_pct"], stop_pct=t["stop_pct"],
                            contrib_pct=pct(t["contrib"], 3), notional_entry_pct=round(100 * t["w"] * L_[t["i0"]], 2),
                            exit_reason=("signal faded" if str(t["exit_reason"]).startswith("signal faded")
                                         else t["exit_reason"])) for t in T])
    ct = pd.DataFrame([dict(edition=t["edition"], cc=t["cc"], call=t["call"], verdict=t["verdict"], entry=d(t["i0"]),
                            days=int(t["end"]), gain_bp=t["gain_bp"], spread_move_bp=t["price_bp"],
                            spread_vol_bp_month=round(100 * t["vm"]), exit=t["exit"],
                            exit_date="" if t["exit"] == "open" else d(t["i0"] + int(t["end"])),
                            weight=round(1.0 / t["vm"] / 12, 4)) for t in ctr])
    ft.to_csv(OUT / "fx_trades.csv", index=False)
    ct.to_csv(OUT / "curve_trades.csv", index=False)
    mon.round(6).to_csv(OUT / "monthly.csv", index_label="month")
    # daily returns (% of capital) for the journal's recorded track record
    dl = pd.DataFrame(ser).loc[str(asof.year - 1) + "-01-01":] * 100
    dl.round(6).to_csv(OUT / "daily.csv", index_label="date")
    fx_ex = [dict(exit=k, n=int(len(g)), avg=round(float(g.ret_pct.mean()), 1), win=pct((g.ret_pct > 0).mean(), 0))
             for k, g in ft.groupby("exit_reason")]
    fx_era = [dict(era=nm, n=int(len(g)), avg=round(float(g.ret_pct.mean()), 1), win=pct((g.ret_pct > 0).mean(), 0),
                   days=int(g.days.mean())) for nm, g in ft.groupby(ft.edition.str[:4].astype(int) > 2018)]
    for r, nm in zip(fx_era, ["2008-18", "2019-26"]):
        r["era"] = nm
    cv_era = [dict(era=nm, n=int(len(g)), avg=round(float(g.gain_bp.mean())), win=pct((g.gain_bp > 0).mean(), 0))
              for nm, g in zip(["2008-18", "2019-26"], [ct[ct.edition < "2019"], ct[ct.edition >= "2019"]])]
    skipped = sum(1 for x in B.EDS if B.usd_momentum(B.E0[x]) > B.USD_MAX)

    tail = json.loads((B.D / "fx_daily_tail.json").read_text()) if (B.D / "fx_daily_tail.json").exists() else {}
    win = mix.loc[asof - pd.DateOffset(years=1):]
    state = dict(
        strategy=dict(id="cyclecarry", name=NAME, fx_weight=FX_W, vol_target=TARGET),
        asof=dict(market=str(asof.date()), edition=last_ed, next_edition=str(next_ed),
                  next_entry=str(entry_of(pd.Timestamp(next_ed)).date()), live_editions=live_eds,
                  first_live=first_live, fx_bis_last=tail.get("bis_last"), fx_ecb_spliced=tail.get("ecb_spliced", []),
                  generated=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")),
        performance=dict(
            periods=periods(ser, asof, str(entry_of(pd.Timestamp(first_live)).date())),
            stats=stats, stats_split=stats_split, fx_curve_corr=corr, drawdown_now=pct(dd_now),
            stats_through=str(full.index[-1]), table=table,
            fx_trades=dict(by_exit=fx_ex, by_era=fx_era, n=int(len(ft)), editions=len(B.EDS),
                           editions_blocked=skipped),
            curve_trades=dict(by_era=cv_era, n=int(len(ct))),
            yearly=[dict(year=int(y), **{k: pct(v) for k, v in r.items()}) for y, r in yearly.iterrows()],
            monthly=[dict(month=str(m), **{k: pct(v) for k, v in r.items()}) for m, r in mon.iterrows()],
            equity=[dict(month=str(m), mix=pct(v)) for m, v in mon["mix"].cumsum().items()],
            daily_1y=[dict(date=str(i.date()), mix=pct(v, 3), fx=pct(f, 3), curves=pct(c, 3)) for i, v, f, c in
                      zip(win.index, win.cumsum(), fx_s.loc[win.index].cumsum(), cv_s.loc[win.index].cumsum())]),
        positions=dict(fx=pos, curves=cpos, exposure=exposure, leverage=round(float(lv.iloc[-1]), 2),
                       closed_recent=closed, tranches=tranches, curve_recent=crecent),
        signals=dict(dollar=dict(edition_value=pct(um_now, 2), today=pct(um_today, 2), limit=pct(B.USD_MAX, 1),
                                 days=B.USD_DAYS, blocked=filt, history=dm_hist, at_editions=dm_eds),
                     ranking=ranking, candidates=cands, new_tranche="blocked by the dollar filter" if filt else "opened",
                     curve_calls=calls, plays=plays, edition_log=edition_log),
        indicators=dict(macro=macro, yields=ylev, context=ctx),
    )
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "state.json").write_text(json.dumps(state, indent=1, default=str))
    P = state["performance"]["periods"]
    print(f"{NAME} as of {asof.date()} (edition {last_ed}); dollar {pct(um_now)}% -> {'BLOCKED' if filt else 'open'}")
    for r in P:
        print(f"  {r['label']:<20} mix {r['mix']:+6.2f}%  fx {r['fx']:+6.2f}%  curves {r['curves']:+6.2f}%")
    print("  stats", stats["mix"])
    print("  open FX:", [(p['long'] + '/' + p['short'], p['ret'], p['keep']) for p in pos])
    print("  open curves:", cpos)


if __name__ == "__main__":
    main()
