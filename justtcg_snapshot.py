"""Collect JustTCG prices (TCGplayer-based, every condition) for the checklist's TCGplayer products.

Free plan: 20 cards per request, 10 requests/minute, 100/day, 1,000/month. One run uses about 3 requests,
and only runs once per day. Each response includes the last 7 days of daily prices, so a missed day
is filled in by the next run.
  data/justtcg/<date>.json      everything JustTCG returned that day
  data/justtcg_history.json     merged daily prices per variant (what the dashboard reads)
  data/justtcg_history.csv      the same, one row per variant per day, for Excel

Run:  python justtcg_snapshot.py   (the daily scheduled task and fetch_prices.py run it too)
The API key is read from justtcg_key.txt next to this file.
"""
import datetime as dt
import csv
import json
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
KEY_FILE = HERE / "justtcg_key.txt"
SNAPSHOTS = HERE / "data" / "justtcg"
HISTORY = HERE / "data" / "justtcg_history.json"
HISTORY_CSV = HERE / "data" / "justtcg_history.csv"
PRICES_JSON = HERE / "data" / "prices.json"
LOG = HERE / "data" / "justtcg_log.txt"
API = "https://api.justtcg.com/v1/cards"
BATCH = 20                 # free plan maximum per request
SECONDS_BETWEEN = 7        # stays under 10 requests/minute


def _log(message):
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M}  {message}"
    if sys.stdout:  # no console when run by the scheduled task (pythonw)
        print(line)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _product_ids():
    """TCGplayer product IDs from the last dashboard build (falls back to reading the checklist)."""
    if PRICES_JSON.exists():
        cards = json.loads(PRICES_JSON.read_text(encoding="utf-8"))["cards"]
    else:
        from fetch_prices import read_checklist
        cards = read_checklist()
    return sorted({c["tcgId"] for c in cards if c.get("tcgId")}, key=int)


def _post(key, items):
    req = urllib.request.Request(API, method="POST", data=json.dumps(items).encode("utf-8"),
                                 headers={"x-api-key": key, "Content-Type": "application/json",
                                          "User-Agent": "bulbasaur-price-tracker"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def take_snapshot(today):
    """Fetch once per day; returns that day's cards (from the saved file if already fetched)."""
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    path = SNAPSHOTS / f"{today}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["cards"]
    if not KEY_FILE.exists():
        raise RuntimeError("justtcg_key.txt not found")
    key = KEY_FILE.read_text(encoding="utf-8").strip()
    ids = _product_ids()
    cards, meta = [], {}
    for i in range(0, len(ids), BATCH):
        if i:
            time.sleep(SECONDS_BETWEEN)
        body = _post(key, [{"tcgplayerId": pid} for pid in ids[i:i + BATCH]])
        cards.extend(body.get("data", []))
        meta = body.get("_metadata") or meta
    # only save once every batch succeeded, so a failed run is retried later the same day
    path.write_text(json.dumps({"cards": cards, "usage": meta}, indent=1), encoding="utf-8")
    _merge_history(cards, today)
    _log(f"saved {sum(len(c.get('variants', [])) for c in cards)} prices for {len(cards)} products "
         f"({meta.get('apiRequestsRemaining', '?')} of {meta.get('apiRequestLimit', '?')} requests left this month)")
    return cards


def _merge_history(cards, today):
    history = json.loads(HISTORY.read_text(encoding="utf-8")) if HISTORY.exists() else {}
    for c in cards:
        for v in c.get("variants", []):
            entry = history.setdefault(v["uuid"], {"tcgplayerId": str(c.get("tcgplayerId")), "name": c.get("name"),
                                                   "set": c.get("set_name"), "printing": v.get("printing"),
                                                   "condition": v.get("condition"), "language": v.get("language") or "English",
                                                   "prices": {}})
            for p in v.get("priceHistory") or []:
                entry["prices"][dt.date.fromtimestamp(p["t"]).isoformat()] = p["p"]
            if v.get("price") is not None:
                entry["prices"][today] = v["price"]
            entry["prices"] = dict(sorted(entry["prices"].items()))
            entry["stats"] = {k: v.get(k) for k in ("priceChange7d", "priceChange30d", "priceChange90d",
                                                    "minPrice1y", "maxPrice1y", "minPriceAllTime", "maxPriceAllTime")}
    HISTORY.write_text(json.dumps(history, indent=1), encoding="utf-8")
    with HISTORY_CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "tcgplayerId", "name", "set", "printing", "condition", "language", "price"])
        for e in history.values():
            for date, price in e["prices"].items():
                w.writerow([date, e["tcgplayerId"], e["name"], e["set"], e["printing"], e["condition"], e["language"], price])


def link_cards(cards):
    """Attach JustTCG stats and our collected daily history to each checklist card priced from TCGplayer."""
    if not HISTORY.exists():
        return cards
    by_product = {}
    for e in json.loads(HISTORY.read_text(encoding="utf-8")).values():
        by_product.setdefault(e["tcgplayerId"], []).append(e)
    for c in cards:
        if c.get("source") != "TCGplayer":
            continue
        same_printing = [e for e in by_product.get(str(c["tcgId"]), []) if (e["printing"] or "").split(" - ")[0] == c["printing"]]
        # daily prices for every condition of this printing, for the dashboard's by-condition chart
        c["justtcgTiers"] = {e["condition"]: [{"date": d, "price": p} for d, p in e["prices"].items()]
                             for e in same_printing if e["prices"]}
        entries = [e for e in same_printing if e["condition"] == c["condition"]]
        if entries:
            e = entries[0]
            c["justtcg"] = {"printing": e["printing"], "condition": e["condition"], "stats": e.get("stats", {}),
                            "history": [{"date": d, "price": p} for d, p in e["prices"].items()]}
    return cards


if __name__ == "__main__":
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8")
    today = dt.date.today().isoformat()
    if (SNAPSHOTS / f"{today}.json").exists():
        if sys.stdout:
            print("JustTCG prices already saved today.")
        sys.exit(0)
    try:
        take_snapshot(today)
    except Exception as e:
        _log(f"FAILED: {e}")
        sys.exit(1)  # the scheduled task tries again later today
