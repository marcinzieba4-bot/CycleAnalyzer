#!/usr/bin/env python3
"""CycleCarry refresh - the whole daily chain in one command.

    python scripts/cyclecarry_refresh.py            # refresh, journal, deploy, verify
    python scripts/cyclecarry_refresh.py --no-deploy

Steps:
  0. journal       restore data/strategy/live/journal/ from the site's S3 copy if that copy is
                   ahead of the checkout (a lost git push must not lose recorded days)
  1. market data   strategy_market.py (BIS FX + policy, ECB splice past BIS's last day;
                   if BIS is down the previous file is kept and re-spliced) and
                   strategy_yields_update.py (US, euro-area, Canada 2y/10y)
  2. editions      strategy_live_editions.py - every Cycle Monitor edition published
                   since the retro history; a new edition's chart labels are read automatically
  3. book          strategy_live.py - positions, signals, performance (state.json)
  4. journal       strategy_journal.py - freezes the day's record (data/strategy/live/journal/)
  5. site          site_discretionary.py --deploy, then checks that
                   https://zembihf.xyz/data/discretionary-ai/cyclecarry.json serves this run

Ends with one line: "CYCLECARRY OK - ..." or "FAILED: <step>: <error>" (exit code 1).
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
LIVE = ROOT / "data" / "strategy" / "live"
FEED = "https://zembihf.xyz/data/discretionary-ai/cyclecarry.json"


def step(name: str, args: list[str], soft: bool = False, timeout: int = 1200) -> str:
    print(f"== {name}: {' '.join(args)}", flush=True)
    r = subprocess.run([PY, *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    out = (r.stdout or "") + (r.stderr or "")
    print(out[-4000:], flush=True)
    if r.returncode:
        if soft:
            print(f"   ({name} failed - continuing with the previous data)", flush=True)
            return out
        last = [l for l in out.strip().splitlines() if l.strip()][-1:] or ["no output"]
        raise RuntimeError(f"{name}: {last[0][:300]}")
    return out


def journal_restore() -> None:
    """Take the journal from S3 when the deployed copy is ahead of the checkout.

    Every deploy uploads the journal next to the site (discretionary-ai/cyclecarry/data/journal/).
    A run whose git push was lost would otherwise start from an older journal and re-record the
    missing days from the model; restoring first keeps the record as it was seen."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import site_discretionary as SD
    try:
        c, _ = SD.s3()
        pre = f"{SD.PREFIX}/discretionary-ai/{SD.SID}/data/journal/"
        keys = [o["Key"] for pg in c.get_paginator("list_objects_v2").paginate(Bucket=SD.BUCKET, Prefix=pre)
                for o in pg.get("Contents", [])]
        if pre + "runs.csv" not in keys:
            print("journal: no copy on S3 yet", flush=True); return
        remote = c.get_object(Bucket=SD.BUCKET, Key=pre + "runs.csv")["Body"].read().decode()
        lf = LIVE / "journal" / "runs.csv"
        n_loc = len(lf.read_text().strip().splitlines()) if lf.exists() else 0
        n_rem = len(remote.strip().splitlines())
        if n_rem <= n_loc:
            print(f"journal: checkout is current ({n_loc - 1} runs; S3 {n_rem - 1})", flush=True); return
        for k in keys:
            dst = LIVE / "journal" / k[len(pre):]
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(c.get_object(Bucket=SD.BUCKET, Key=k)["Body"].read())
        print(f"journal: restored {len(keys)} files from S3 (checkout had {n_loc - 1} runs, S3 {n_rem - 1})", flush=True)
    except Exception as err:                                # noqa: BLE001
        print(f"journal: S3 copy not checked ({type(err).__name__}: {err})", flush=True)


def verify(generated: str) -> None:
    for _ in range(18):                                    # CloudFront: up to ~3 minutes
        r = subprocess.run(["curl", "-sS", "--fail", "-m", "30", f"{FEED}?v={int(time.time())}"],
                           capture_output=True, text=True)
        if not r.returncode:
            try:
                if json.loads(r.stdout)["asof"]["generated"] == generated:
                    return
            except (ValueError, KeyError):
                pass
        time.sleep(10)
    raise RuntimeError(f"site: {FEED} does not serve this run (generated {generated}) after 3 minutes")


def main() -> None:
    deploy = "--no-deploy" not in sys.argv
    try:
        if deploy:
            journal_restore()
        step("market data", ["scripts/strategy_market.py"], soft=True)
        step("yields", ["scripts/strategy_yields_update.py"], soft=True)
        step("editions", ["scripts/strategy_live_editions.py"])
        step("book", ["scripts/strategy_live.py"])
        jout = step("journal", ["scripts/strategy_journal.py"])
        S = json.loads((LIVE / "state.json").read_text())
        if deploy:
            step("site", ["scripts/site_discretionary.py", "--deploy"])
            verify(S["asof"]["generated"])
        else:
            step("site build", ["scripts/site_discretionary.py"])
    except Exception as err:                                # noqa: BLE001
        print(f"FAILED: {err}")
        sys.exit(1)

    A, per = S["asof"], {p["label"]: p for p in S["performance"]["periods"]}
    pos, dol, J = S["positions"], S["signals"]["dollar"], S["journal"]
    new_ed = A["edition"] if A["edition"] not in _seen_editions() else None
    tranche = ("dollar filter ON (+%.1f%%): no new FX tranche" % dol["edition_value"] if dol["blocked"]
               else "new FX tranche: " + ", ".join(f"{c['long']}/{c['short']}" for c in S["signals"]["candidates"]))
    faded = sorted({f"{p['long']}/{p['short']}" for p in pos["fx"] if not p["keep"]})
    rev = J.get("revisions_this_run", 0)
    print(f"CYCLECARRY OK - prices to {A['market']}, edition {A['edition']}"
          f"{' (NEW)' if new_ed else ''}: MTD {per['MTD']['mix']:+.2f}%, YTD {per['YTD']['mix']:+.2f}%, "
          f"since live {per['Since live signals']['mix']:+.2f}%; {len(pos['fx'])} FX tranches open, "
          f"{len(pos['curves'])} curve trades; {tranche}"
          f"{'; signal faded on ' + ', '.join(faded) if faded else ''}"
          f"{'; ' + str(rev) + ' new journal revisions - check revisions.csv' if rev else ''}"
          f"{'; site verified' if deploy else '; not deployed'}")


def _seen_editions() -> set[str]:
    """Editions already in the run log before this run (the last line is this run)."""
    f = LIVE / "journal" / "runs.csv"
    if not f.exists():
        return set()
    lines = f.read_text().strip().splitlines()[1:-1]
    return {l.split(",")[2] for l in lines if l.count(",") >= 2}


if __name__ == "__main__":
    main()
