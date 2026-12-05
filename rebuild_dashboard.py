"""Rebuild dashboard.html from the prices already saved, without downloading anything.

Uses the prices from the last full run (data/prices.json), the have / status marks in collection.csv,
and every day of JustTCG and TCGdex history collected since, including estimates for missed days
(fill_gaps.py). To refresh TCGplayer/PriceCharting too, run fetch_prices.py first (Update prices.bat does both).

Run:  python rebuild_dashboard.py
"""
import datetime as dt
import json
import re
from pathlib import Path

import fetch_prices
import fill_gaps
from collection import read_collection
import justtcg_snapshot
import tcgdex_snapshot

HERE = Path(__file__).parent
DATA = HERE / "data"

fill_gaps.fill()
REPO = "schubey/bulbasaur-prices"  # where the dashboard saves have / status changes

payload = json.loads((DATA / "prices.json").read_text(encoding="utf-8"))
# collection.csv decides which cards are listed and whether you have them; prices come from the last full run
priced = {c["key"]: c for c in payload["cards"]}
cards = []
for c in read_collection():
    old = priced.get(c["key"])
    cards.append({**old, **c} if old else {**c, "price": None, "source": None})
payload["cards"] = cards
payload["repo"] = REPO
latest = sorted(tcgdex_snapshot.SNAPSHOTS.glob("*.json"))[-1]
tcgdex_snapshot.link_cards(cards, json.loads(latest.read_text(encoding="utf-8")))
justtcg_snapshot.link_cards(cards)


def bring_up_to_date(c):
    """Extend a TCGplayer card's weekly history with JustTCG's daily prices (same TCGplayer market data),
    one point a week so the chart keeps its weekly steps, and make the newest price the current one."""
    h, daily = c.get("history") or [], (c.get("justtcg") or {}).get("history") or []
    if c.get("source") != "TCGplayer" or not h or not daily:
        return
    last = dt.date.fromisoformat(h[-1]["date"])
    for p in daily:
        d = dt.date.fromisoformat(p["date"])
        if (d - last).days >= 7:
            h.append({"date": p["date"], "price": p["price"], "sold": None})
            last = d
    if daily[-1]["date"] > h[-1]["date"]:
        h.append({"date": daily[-1]["date"], "price": daily[-1]["price"], "sold": None})
    c["price"] = h[-1]["price"]
    # condition prices: use JustTCG's newest daily price for each condition, where it's newer
    for cond, pts in (c.get("justtcgTiers") or {}).items():
        if pts and pts[-1]["price"]:
            c.setdefault("tiers", {})[cond] = pts[-1]["price"]
    c["change3m"] = (c["price"] - h[-14]["price"]) / h[-14]["price"] if len(h) > 13 and h[-14]["price"] else None
    start = [q for q in h if q["date"] >= (dt.date.fromisoformat(h[-1]["date"]) - dt.timedelta(days=365)).isoformat()]
    c["change1y"] = (c["price"] - start[0]["price"]) / start[0]["price"] if len(start) > 13 and start[0]["price"] else None


def backfill_tier_history(c):
    """Cards priced before fetch_prices.py saved every condition: read them from the saved TCGplayer download."""
    if c.get("source") != "TCGplayer" or c.get("tierHistory") or not c.get("tcgId"):
        return
    saved = sorted((DATA / "raw").glob(f"*_{c['tcgId']}.json"))
    if saved:
        c["tierHistory"] = fetch_prices.tier_history(json.loads(saved[-1].read_text(encoding="utf-8")), c["printing"])


for c in cards:
    backfill_tier_history(c)
    bring_up_to_date(c)


def card_images(c):
    """Card picture URLs, best first: TCGplayer's product photo, PriceCharting's (from its saved page), TCGdex's scan."""
    thumbs, large = [], []
    if c.get("tcgId"):
        thumbs.append(f"https://tcgplayer-cdn.tcgplayer.com/product/{c['tcgId']}_200w.jpg")
        large.append(f"https://tcgplayer-cdn.tcgplayer.com/product/{c['tcgId']}_in_1000x1000.jpg")
    if c.get("pcUrl"):
        slug = re.sub(r"[^a-z0-9]+", "-", c["pcUrl"].split("/game/")[-1].lower())
        for page in sorted((DATA / "raw").glob(f"*_pc_{slug}.html"), reverse=True):
            m = re.search(r"https://storage\.googleapis\.com/images\.pricecharting\.com/([A-Za-z0-9]+)/", page.read_text(encoding="utf-8", errors="ignore"))
            if m:
                base = f"https://storage.googleapis.com/images.pricecharting.com/{m.group(1)}"
                thumbs.append(base + "/240.jpg")
                large.append(base + "/1600.jpg")
                break
    td = c.get("tcgdex")
    if td and td.get("lang") == "en" and "-" in td["id"]:
        set_id, local = td["id"].rsplit("-", 1)
        serie = SERIES.get(re.match(r"[a-z]*", set_id).group(0)) or re.match(r"[a-z]*", set_id).group(0)
        base = f"https://assets.tcgdex.net/en/{serie}/{set_id}/{local}"
        thumbs.append(base + "/low.webp")
        large.append(base + "/high.webp")
    c["images"] = {"thumb": thumbs, "large": large}


# TCGdex groups sets by series; most set ids start with their series' name
SERIES = {"base": "base", "lc": "base", "det": "sm", "smp": "sm", "svp": "sv", "swshp": "swsh", "mep": "me", "mfb": "sv"}
for c in cards:
    card_images(c)
history_dates = [p["date"] for c in cards for p in (c.get("justtcg") or {}).get("history", [])]
with tcgdex_snapshot.PRICES_CSV.open(encoding="utf-8") as f:
    payload["tcgdexDays"] = len({line.split(",", 1)[0] for line in f} - {"date"})
payload["dataThrough"] = max(history_dates, default=payload["generated"])
(DATA / "prices.json").write_text(json.dumps(payload, indent=1), encoding="utf-8")
html = (HERE / "dashboard_template.html").read_text(encoding="utf-8").replace("/*__DATA__*/null", json.dumps(payload))
(HERE / "dashboard.html").write_text(html, encoding="utf-8")
print(f"Dashboard rebuilt with prices through {payload['dataThrough']}")
