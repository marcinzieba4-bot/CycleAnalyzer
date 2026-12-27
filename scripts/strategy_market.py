#!/usr/bin/env python3
"""Download the EX-POST market data used to score the strategy (never an edition input).

    python scripts/strategy_market.py

  data/strategy/fx_daily.csv       BIS WS_XRU daily, USD per unit of each currency
  data/strategy/policy_daily.csv   BIS WS_CBPOL daily policy rates (carry accrual)
  data/strategy/y10_monthly.csv    FRED IRLTLT01* monthly 10y yields (curve scoring)
"""
from __future__ import annotations

import csv
import json
import io
import subprocess
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from cycle_analyzer.universe import COUNTRIES  # noqa: E402

OUT = ROOT / "data" / "strategy"
START = "2007-06-01"
END = __import__("datetime").date.today().isoformat()


def get(url: str) -> str:
    for _ in range(4):
        r = subprocess.run(["curl", "-sS", "--fail", "-m", "180", url], capture_output=True)
        if r.returncode == 0:
            return r.stdout.decode()
    raise RuntimeError(f"failed: {url}")


def bis(flow: str, key: str) -> pd.Series:
    t = get(f"https://stats.bis.org/api/v2/data/dataflow/BIS/{flow}/1.0/{key}?format=csv"
            f"&startPeriod={START}&endPeriod={END}")
    rows = [r for r in csv.DictReader(io.StringIO(t)) if r.get("OBS_VALUE") not in (None, "", "NaN")]
    s = pd.Series({r["TIME_PERIOD"]: float(r["OBS_VALUE"]) for r in rows}).sort_index()
    s.index = pd.to_datetime(s.index)
    return s


def main() -> bool:
    """Full BIS refresh. Returns False (and writes nothing) if BIS is unavailable."""
    OUT.mkdir(parents=True, exist_ok=True)
    fx, pol, y10 = {}, {}, {}
    skip_fred = False
    for cc, c in COUNTRIES.items():
        try:
            if cc != "US":
                fx[c.ccy] = 1.0 / bis("WS_XRU", f"D.{cc}.{c.ccy}.A")
            pol[cc] = bis("WS_CBPOL", f"D.{cc}")
        except RuntimeError as err:
            # BIS goes down for maintenance at times (503); keep the previous files whole
            # and let ecb_extend() carry FX forward from BIS's last day.
            print(f"BIS unavailable ({err}) - keeping the previous fx_daily.csv and policy_daily.csv", flush=True)
            return False
        if c.fred_10y and not skip_fred:
            try:
                t = get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={c.fred_10y}"
                        f"&cosd={START}&coed={END}")
                r = [l.split(",") for l in t.strip().splitlines()[1:]]
                y10[cc] = pd.Series({pd.Timestamp(k): float(v) for k, v in r if v not in ("", ".")})
            except RuntimeError:
                # FRED refuses this network at times; the monthly 10y file only feeds the
                # model-curve diagnostics, so keep the previous file rather than fail.
                skip_fred = True
                print("FRED unavailable - keeping the previous y10_monthly.csv", flush=True)
        print(cc, len(fx.get(c.ccy, [])), len(pol[cc]), len(y10.get(cc, [])), flush=True)
    pd.DataFrame(fx).sort_index().round(8).to_csv(OUT / "fx_daily.csv", index_label="date")
    pd.DataFrame(pol).sort_index().to_csv(OUT / "policy_daily.csv", index_label="date")
    if not skip_fred:
        pd.DataFrame(y10).sort_index().to_csv(OUT / "y10_monthly.csv", index_label="date")
    return True


def ecb_extend(bis_fresh: bool = True) -> None:
    """Carry fx_daily.csv past BIS's last day with ECB reference rates.

    BIS publishes daily FX with a lag of a week or so. For the days after its
    last row, each currency's USD value is chain-linked to BIS's last value
    using the ECB cross (USD per EUR / currency per EUR). CLP and COP are not
    in the ECB set and are carried flat. The spliced dates are listed in
    fx_daily_tail.json; the next BIS run overwrites them with BIS values.
    """
    path = OUT / "fx_daily.csv"
    fx = pd.read_csv(path, index_col=0, parse_dates=True)
    tail_f = OUT / "fx_daily_tail.json"
    if not bis_fresh and tail_f.exists():          # drop the previous splice, re-splice from BIS's last day
        fx = fx.loc[:json.loads(tail_f.read_text())["bis_last"]]
    last = fx.index[-1]
    t = get("https://data-api.ecb.europa.eu/service/data/EXR/D..EUR.SP00.A"
            f"?startPeriod={(last - pd.Timedelta(days=10)).date()}&format=csvdata")
    rows = list(csv.DictReader(io.StringIO(t)))
    e = pd.DataFrame([(r["TIME_PERIOD"], r["CURRENCY"], float(r["OBS_VALUE"])) for r in rows
                      if r.get("OBS_VALUE") not in (None, "", "NaN")], columns=["d", "c", "v"])
    e = e.pivot(index="d", columns="c", values="v")
    e.index = pd.to_datetime(e.index)
    usd = e["USD"]
    per_usd = pd.DataFrame({c: usd / e[c] for c in fx.columns if c in e.columns})   # USD per unit
    per_usd["EUR"] = usd
    base = per_usd.loc[:last]
    if base.empty or per_usd.index[-1] <= last:
        print("ECB has nothing after", last.date())
        fx.round(8).to_csv(path, index_label="date")
        tail_f.write_text(json.dumps({"bis_last": str(last.date()), "ecb_spliced": [], "flat": []}, indent=1))
        return
    new = per_usd.loc[per_usd.index > last]
    rel = new / base.iloc[-1]
    ext = rel.mul(fx.ffill().loc[last][rel.columns], axis=1).reindex(columns=fx.columns)
    ext = ext.fillna(fx.ffill().loc[last])               # CLP, COP: flat
    out = pd.concat([fx, ext]).round(8)
    out.to_csv(path, index_label="date")
    (OUT / "fx_daily_tail.json").write_text(json.dumps({
        "bis_last": str(last.date()), "ecb_spliced": [str(d.date()) for d in ext.index],
        "flat": [c for c in fx.columns if c not in per_usd.columns]}, indent=1))
    print("ECB splice", ext.index[0].date(), "->", ext.index[-1].date())


if __name__ == "__main__":
    fresh = main() if "--ecb-only" not in sys.argv else False
    ecb_extend(bis_fresh=fresh)
