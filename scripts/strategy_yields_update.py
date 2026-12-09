#!/usr/bin/env python3
"""Top up data/strategy/yields/{US,XM,CA}.csv with the latest official 2y/10y yields.

    python scripts/strategy_yields_update.py

The three markets with simple official daily feeds (US Treasury par curve, ECB
euro-area spot curve, Bank of Canada Valet) are appended in place; the other ten
markets keep their last downloaded date (see sources_*.json for how each was
built). Rows already in a file are never rewritten.
"""
from __future__ import annotations

import csv
import io
import subprocess
from datetime import date, datetime
from pathlib import Path

import pandas as pd

Y = Path(__file__).resolve().parent.parent / "data" / "strategy" / "yields"


def get(url: str) -> str:
    for _ in range(3):
        r = subprocess.run(["curl", "-sS", "--fail", "-m", "120", url], capture_output=True)
        if r.returncode == 0:
            return r.stdout.decode()
    raise RuntimeError(url)


def us(since: date) -> pd.DataFrame:
    rows = []
    for yr in sorted({since.year, date.today().year}):
        t = get("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
                f"daily-treasury-rates.csv/{yr}/all?type=daily_treasury_yield_curve&field_tdr_date_value={yr}&page&_format=csv")
        for r in csv.DictReader(io.StringIO(t)):
            rows.append((datetime.strptime(r["Date"], "%m/%d/%Y"), float(r["2 Yr"]), float(r["10 Yr"])))
    return pd.DataFrame(rows, columns=["date", "y2", "y10"]).set_index("date")


def xm(since: date) -> pd.DataFrame:
    out = {}
    for k, tenor in (("y2", "SR_2Y"), ("y10", "SR_10Y")):
        t = get(f"https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_C.SV_C_YM.{tenor}"
                f"?startPeriod={since}&format=csvdata")
        out[k] = pd.Series({pd.Timestamp(r["TIME_PERIOD"]): float(r["OBS_VALUE"])
                            for r in csv.DictReader(io.StringIO(t)) if r["OBS_VALUE"]})
    return pd.DataFrame(out)


def ca(since: date) -> pd.DataFrame:
    t = get(f"https://www.bankofcanada.ca/valet/observations/BD.CDN.2YR.DQ.YLD,BD.CDN.10YR.DQ.YLD/csv?start_date={since}")
    body = t[t.index('"date",'):]                      # column order follows the header, not the request
    rows = [r for r in csv.DictReader(io.StringIO(body)) if r.get("BD.CDN.2YR.DQ.YLD")]
    return pd.DataFrame({"y2": {pd.Timestamp(r["date"]): float(r["BD.CDN.2YR.DQ.YLD"]) for r in rows},
                         "y10": {pd.Timestamp(r["date"]): float(r["BD.CDN.10YR.DQ.YLD"]) for r in rows}})


def main() -> None:
    for cc, fn in (("US", us), ("XM", xm), ("CA", ca)):
        p = Y / f"{cc}.csv"
        old = pd.read_csv(p, index_col=0, parse_dates=True)
        try:
            new = fn(old.index[-1].date()).sort_index()
        except RuntimeError as e:
            print(cc, "source unavailable:", e); continue
        new = new[new.index > old.index[-1]].dropna()
        if len(new):
            pd.concat([old, new]).to_csv(p, index_label="date")
        print(cc, "+", len(new), "rows ->", (new.index[-1] if len(new) else old.index[-1]).date())


if __name__ == "__main__":
    main()
