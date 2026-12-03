"""Estimate TCGdex prices for days the daily run missed (internet down, site errors).

TCGdex only gives today's prices, so a missed day can't be downloaded later. For each card and
printing, a missing day between two saved days gets a straight-line estimate between them.
Estimates go in data/tcgdex_estimated.csv (never into tcgdex_prices.csv), and the dashboard
shows them as hollow dots. Days after the last saved day are left empty.

JustTCG needs no filling: each of its responses carries the last 7 days, so it fills itself.

Run:  python fill_gaps.py   (rebuild_dashboard.py runs it too)
"""
import csv
import datetime as dt
from pathlib import Path

HERE = Path(__file__).parent
PRICES_CSV = HERE / "data" / "tcgdex_prices.csv"
ESTIMATED_CSV = HERE / "data" / "tcgdex_estimated.csv"


def fill():
    series = {}
    with PRICES_CSV.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            value = r["market"] if r["marketplace"] == "TCGplayer" else (r["trend"] or r["market"])
            if value:
                key = (r["lang"], r["tcgdex_id"], r["set"], r["number"], r["marketplace"], r["printing"], r["currency"])
                series.setdefault(key, {})[r["date"]] = float(value)
    rows = []
    for key, prices in series.items():
        dates = sorted(prices)
        for a, b in zip(dates, dates[1:]):
            d0, d1 = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
            gap = (d1 - d0).days
            for k in range(1, gap):
                price = prices[a] + (prices[b] - prices[a]) * k / gap
                rows.append([(d0 + dt.timedelta(days=k)).isoformat(), *key, round(price, 2)])
    with ESTIMATED_CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "lang", "tcgdex_id", "set", "number", "marketplace", "printing", "currency", "price"])
        w.writerows(sorted(rows))
    return rows


if __name__ == "__main__":
    rows = fill()
    print(f"{len(rows)} estimated prices on {len({r[0] for r in rows})} missed day(s): "
          + ", ".join(sorted({r[0] for r in rows})))
