# CycleCarry

**FX carry-to-risk crosses and government-curve calls, driven by the AI-written Cycle Monitor.**

*Strategy document v1.0 · 9 December 2026 · backtest figures through November 2026. The
rulebook and full evidence are in [STRATEGY.md](STRATEGY.md). Model output, not investment
advice.*

## 1. Summary

- **What it trades.** Two books on the same signal source.
    - **FX book (65% of risk):** long the best carry-to-risk currencies against the worst. There
    are three crosses per fortnight, held for months.
    - **Curve book (35% of risk):** 2s10s steepeners and flatteners in 13 government bond markets.
- **Where the ideas come from.** The *Cycle Monitor* is AI-written macro research published every
    second Sunday on 24 economies. It covers each economy's growth/inflation clock, policy rates,
    inflation gaps, real exchange rates and yield curves. Each edition scores every currency on five
    engines and gives every curve stretch a context verdict. CycleCarry takes those scores and
    verdicts as its inputs.
- **What makes it a strategy, not a reading list:**
    - fixed selection rules
    - equal-risk sizing
    - minimum and maximum holding periods
    - a catastrophe stop
    - a dollar filter that stands the FX book aside during dollar squeezes

    Every rule was chosen on 2008–18 and checked on 2019–26.

- **Backtest, 2008–2026, after costs, at 7.5% volatility:**

| | Return / yr | Volatility | Sharpe | Sortino | Max drawdown | Positive years | Worst year |
|---|---|---|---|---|---|---|---|
| **CycleCarry (65 / 35)** | **8.1%** | **7.5%** | **1.08** | **2.02** | **−9.5%** | **18 / 19** | **−4.2% (2020)** |
| 2008–18 (rules chosen here) | 6.8% | 7.0% | 0.97 | 2.11 | −6.9% | 11 / 11 | +0.6% |
| 2019–26 (out of sample) | 9.9% | 8.1% | 1.22 | 1.98 | −9.5% | 7 / 8 | −4.2% |
| FX book alone (10% vol) | 9.9% | 10.5% | 0.94 | 1.60 | −17.9% | 15 / 19 | −5.1% |
| Curve book alone (10% vol) | 4.8% | 13.8% | 0.35 | 0.45 | −44.3% | 14 / 19 | −5.1% |

Monthly figures:

- **Distribution:** 60% of months positive, longest drawdown 13 months.
- **Tail:** 95% monthly VaR −2.4%, expected shortfall −3.6%, worst month −5.4% (August 2019).
- **Diversification:** the two books' monthly correlation is −0.21.

## 2. The signal source

The Cycle Monitor is produced by an AI analyst every second Sunday.

- **Inputs:**
    - BIS policy rates, CPI and real effective exchange rates
    - OECD leading indicators
    - official bond yields
    - each central bank's decisions and statements, cited to source
- **What it publishes:**
    - a phase and heading for each economy's cycle
    - the distance to an inflation fight
    - an FX scorecard
    - curve calls with a context verdict (*setup*, *early turn*, *trend intact*, *watch*, *late*)
    - five plays in prose

CycleCarry uses only three of those outputs:

| Output | Used for |
|---|---|
| FX engines: carry, valuation, policy momentum, credibility penalty (and the cycle engine, which is **removed**) | ranking currencies |
| Curve calls with their context verdict | choosing curve trades |
| Nothing else (the clock is not used to pick currencies) | — |

**The history:**

- **495 editions**, 6 January 2008 to 6 December 2026.
- **Editions to 13 September 2026** were rebuilt point-in-time from data and central-bank
    announcements available on each date.
- **From 27 September 2026**, the editions are the ones published live on the site. Their FX
    scores are read from the published FX scorecard chart, and their curve verdicts from the
    published tables.

## 3. Rules

### FX book: carry-to-risk crosses (every edition)

0. **Dollar filter.** If the dollar rose more than **3% over the last 63 business days** against an
    equal-weighted basket of the 23 currencies, open no new tranche this fortnight. Open positions
    are managed as usual.
1. **Score** each currency: the edition's total score **minus its cycle engine**, divided by the
    currency's 63-day volatility against USD (floor 4%). Currencies with a credibility penalty of −1
    or worse are excluded from both sides.
2. **Select** three crosses. Take the six highest and six lowest scores and pair them greedily by
    the widest gap, using each currency once.
3. **Size** each cross to equal risk: notional = 10% ÷ the cross's 63-day volatility, per tranche
    of 1/(3 × 12.6). A new tranche each fortnight builds the book up over about six months.
4. **Hold**
    - **Minimum:** three months (63 business days).
    - **After that:** close at the first edition where the long leg has left the top six or the
     short leg the bottom six.
    - **Maximum:** twelve months.
5. **Stop.** Catastrophe stop only: close when the cross is down two quarterly sigmas (2 × vol ×
    √¼, about −6% to −13%). No tight or trailing stops.
6. **Instruments.** 3-month FX forwards (non-deliverable forwards where needed), rolled.

### Curve book: 2s10s calls on real government yields (every edition)

1. Take a curve call when its context verdict is **SETUP** or **EARLY TURN** and it is not neutral.
2. Trade only in the 13 markets with official daily 2-year and 10-year yields: the US, euro area,
    Japan, UK, Canada, Australia, Switzerland, Sweden, Norway, Hungary, Poland, Mexico and Chile.
    Calls in Czechia, South Africa, Korea and New Zealand are not traded.
3. Express each call as a DV01-neutral 2s10s steepener or flattener, entered on the Monday after
    the edition. Size it to 1 ÷ the spread's monthly volatility (floor 10bp).
4. Hold six months. Stop out if the real spread moves 75bp against the call.

### Portfolio

| | |
|---|---|
| Risk split | 65% FX book, 35% curve book (chosen on 2008–18; 60–70% FX all give the same Sharpe) |
| Volatility target | 10% for each book: FX re-levered at every edition on 63-day realized volatility (leverage cap 4); curve book scaled monthly on its expanding-window volatility |
| Expected portfolio volatility | about 7.5% |
| Costs in the backtest | FX 3 / 6 / 10bp one-way (G10 / CEE / other EM) plus quarterly rolls; curves 1bp (G10) or 3bp (EM) per side |
| Calendar | Signals every second Sunday; trades on the following Monday; stops checked daily |

## 4. Operating procedure (every second Sunday)

1. Publish the edition (weekly job). The daily CycleCarry refresh (`cyclecarry_refresh.py`, run by a
    scheduled routine Sunday to Friday at 19:47 Warsaw time) reads it, so *What is on now* shows the
    edition's decisions before Monday's trades.
2. **Dollar filter:** if it is on, open no FX tranche; otherwise open the three crosses printed in
    *What is on now*.
3. **Exit test:** close every FX cross past three months whose long leg is out of the top six or
    whose short leg is out of the bottom six. Close anything at twelve months.
4. **Curve calls:** open the SETUP / EARLY TURN calls in the 13 markets for six months.
5. **Daily:** check catastrophe stops (FX) and the 75bp stop (curves).

### Daily refresh and trading journal

The routine runs `python scripts/cyclecarry_refresh.py`:

1. Market data: BIS FX and policy rates, with ECB reference rates after BIS's last day. When BIS is
    down, the previous file is kept and re-spliced. US, euro-area and Canada yields are also updated.
2. Every live edition is read. A new edition's chart labels are read by matching them against the
    charts already read.
3. The book is re-run.
4. The day is frozen in the journal.
5. The site is deployed and checked live.

The routine ends with one line, `CYCLECARRY OK …` or `FAILED: …`, then commits and pushes.

The book is re-run from 2008 every day, so revised data could move past numbers. The **journal**
(`data/strategy/live/journal/`) keeps the record as it was seen:

- `nav.csv`: daily returns. A day becomes final two business days later and is never changed after that.
- `trades.csv`: every trade since live signals began. Entry terms are frozen when the trade is first
    recorded; exit terms are frozen when it is first seen closed.
- `editions.csv`: the decision at each edition.
- `snapshots/<edition>.json`: the full *What is on now* state at the first refresh after each edition.
- `revisions.csv`: any later disagreement between the model and the record. The record is kept.
- `runs.csv`: one line per refresh.

The site's MTD, QTD, YTD and since-live figures come from the recorded days. Rows for 28 Sep – 26 Dec
2026 were rebuilt from the model on the journal's first run and are marked `backfill`.

## 5. Trade statistics

**FX book:** 1,113 trades in 495 editions. The dollar filter skipped 124 editions.

| | Trades | Average | Winners | Average hold |
|---|---|---|---|---|
| 2008–18 | 612 | +3.6% | 71% | 158 days |
| 2019–26 | 501 | +4.1% | 72% | 131 days |

| Exit | Trades | Average | Winners |
|---|---|---|---|
| Signal faded | 649 | +4.8% | 79% |
| Twelve-month maximum | 284 | +8.7% | 90% |
| Catastrophe stop | 150 | −9.9% | 0% |
| Still open (December 2026) | 30 | +6.0% | 87% |

**Curve book:** 598 calls on real 2s10s.

- **Returns:** +14bp a call in 2008–18 and +10bp in 2019–26, including carry, before costs.
- **Hit rate:** 55% and 59% winners.
- **Best markets:** the US (+33bp, 90% winners), Mexico (+66bp), Hungary (+30bp) and Canada (+26bp).
- **Japan never worked.** It stays in, because removing it would be hindsight.

## 6. Why these rules

- **Carry is the edge; the clock is not.**
    - The carry engine predicts currency returns in both periods: rank IC +0.08 / +0.18 at 3 months.
    - The cycle engine is slightly contrarian. Removing it is worth more than any other change.
- **Vol-scaling matters.** Raw carry over-weights BRL, the most frequent published long, which
    lost money on average. Low-volatility carry (INR, IDR, CNY) against good funders did best.
- **Hold for months.** Fortnightly churn costs more than it earns. Three to twelve months with a
    signal-persistence exit is best in both periods.
- **No tight stops.** Every fixed or trailing stop lowered the Sharpe ratio. Carry crosses recover
    after sell-offs, so a tight stop sells the low. The wide catastrophe stop helps only because it
    cuts the rare collapse.
- **One filter survived.** Of 26 momentum and regime filters, only the dollar filter improved both
    periods. It is robust from 1 to 6 months and from 1% to 5%. A rising dollar is tightening global
    funding, when emerging-market carry pays least.
- **Grids, pyramids and averaging down were all rejected.** None of 24 position-management variants
    beat constant size in both periods.
- **The curve book earns its place in the mix.** Alone it is weak, but it gains in the risk-off
    spells when carry loses. In March 2020 the FX book lost 10.2% while the curve book made 25.6%.
    At the same volatility as FX alone, the mix returns 11.3% a year against 9.8%, with a −13.4%
    drawdown against −17.9%.
- **No filter on the curve book.** Applying the dollar filter there hurt 2008–18. None of the
    curve-specific filters held in both periods.

## 7. Risks and limitations

- **Carry crashes.** The FX book is long emerging-market carry and loses in funding squeezes.
    - The dollar filter reduces exposure to these episodes but does not hedge them.
    - The catastrophe stop caps single crosses, not the book.
    - The worst year was 2020 (−4.2% for the mix, −5.1% for FX).
- **Concentration.** Tranches pile up in the same currencies; today the book is long IDR and INR
    and short PLN. Sizes are per tranche, and nothing is added on top.
- **Carry proxy.** FX carry is modelled from policy-rate differentials. Forward-implied yields
    differ, most for NDF currencies (BRL, INR, IDR, CNY, KRW, COP, CLP).
- **Prices.** FX P&L uses BIS daily rates (ECB reference rates for the last few days before BIS
    publishes), not executable quotes.
- **Curves on official yields.** Curve P&L uses official daily yields: fitted zero curves for the
    UK, euro area, Norway, Switzerland and Hungary; benchmark bonds elsewhere. Roll-down is excluded.
- **Live reading of the FX scores.** Since 27 September 2026 the FX scores are read from each
    page's chart, to about ±0.02. This matters only for a currency within that distance of the
    top-six / bottom-six line.
- **Overfitting.** Rules were selected on 2008–18 only. The rule families are standard and few,
    and every neighbouring setting also works.

## 8. Reproduce

```bash
python scripts/cyclecarry_refresh.py         # all of the below + journal + deploy + live check, one status line

python scripts/strategy_market.py            # BIS daily FX + policy (ECB reference rates for the newest days)
python scripts/strategy_yields_update.py     # newest US / euro area / Canada 2y and 10y
python scripts/strategy_live_editions.py     # read the live-published editions
python scripts/strategy_curves_real.py       # curve book on real 2s10s and the 65/35 mix
python scripts/strategy_live.py              # positions, performance, signals -> data/strategy/live/state.json
python scripts/strategy_journal.py           # freeze the day in data/strategy/live/journal/
python scripts/site_discretionary.py --deploy   # zembihf.xyz/discretionary-ai/
```
