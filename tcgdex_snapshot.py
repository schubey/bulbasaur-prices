"""Save today's TCGdex prices for every Bulbasaur card, building our own price history day by day.

TCGdex only gives current prices (TCGplayer in USD, Cardmarket in EUR), so each run adds one day:
  data/tcgdex/<date>.json   everything TCGdex returned that day
  data/tcgdex_prices.csv    one row per card, printing and marketplace per day

Run:  python tcgdex_snapshot.py   (fetch_prices.py also runs it). Running twice on one day does nothing new.
"""
import csv
import datetime as dt
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
SNAPSHOTS = HERE / "data" / "tcgdex"
PRICES_CSV = HERE / "data" / "tcgdex_prices.csv"
ESTIMATED_CSV = HERE / "data" / "tcgdex_estimated.csv"
LINKS = HERE / "tcgdex_links.csv"
API = "https://api.tcgdex.net/v2"
NAMES = {"en": "Bulbasaur", "ja": "フシギダネ", "zh-tw": "妙蛙種子"}
USER_AGENT = "bulbasaur-price-tracker"
CSV_COLUMNS = ["date", "lang", "tcgdex_id", "set", "number", "marketplace", "printing", "currency",
               "low", "mid", "high", "market", "trend", "avg7", "avg30", "product_id"]


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def take_snapshot(today):
    """Download today's prices once; later calls the same day reuse the saved file."""
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    path = SNAPSHOTS / f"{today}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    cards = {}
    for lang, name in NAMES.items():
        for brief in _get(f"{API}/{lang}/cards?name=eq:{urllib.parse.quote(name)}"):
            d = _get(f"{API}/{lang}/cards/{brief['id']}")
            time.sleep(0.2)
            if not d.get("pricing"):
                continue  # e.g. TCG Pocket (phone game) cards
            cards[f"{lang}/{d['id']}"] = {"lang": lang, "id": d["id"], "name": d["name"], "set": d["set"]["name"],
                                          "number": d["localId"], "pricing": d["pricing"]}
    path.write_text(json.dumps(cards, ensure_ascii=False, indent=1), encoding="utf-8")
    _append_csv(today, cards)
    return cards


def _append_csv(today, cards):
    new_file = not PRICES_CSV.exists()
    with PRICES_CSV.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(CSV_COLUMNS)
        for c in cards.values():
            base = [today, c["lang"], c["id"], c["set"], c["number"]]
            for printing, p in (c["pricing"].get("tcgplayer") or {}).items():
                if isinstance(p, dict):
                    w.writerow(base + ["TCGplayer", printing, "USD", p.get("lowPrice"), p.get("midPrice"), p.get("highPrice"),
                                       p.get("marketPrice"), None, None, None, p.get("productId")])
            cm = c["pricing"].get("cardmarket")
            if cm:
                for printing, sfx in (("normal", ""), ("holo", "-holo")):
                    if cm.get("avg" + sfx) is not None or cm.get("trend" + sfx):
                        w.writerow(base + ["Cardmarket", printing, "EUR", cm.get("low" + sfx), None, None, cm.get("avg" + sfx),
                                           cm.get("trend" + sfx), cm.get("avg7" + sfx), cm.get("avg30" + sfx), cm.get("idProduct")])


def _read_links():
    """Checklist card key -> "lang/tcgdex id", for cards TCGdex can't match by TCGplayer product number."""
    if not LINKS.exists():
        return {}
    with LINKS.open(encoding="utf-8-sig", newline="") as f:
        return {"|".join([r["number"], r["set"], r["variant"], r["language"], r["copy"] or "1"]): f"{r['tcgdex_lang']}/{r['tcgdex_id']}"
                for r in csv.DictReader(f) if r["tcgdex_id"].strip()}


def _pick_tcgplayer(card, printings):
    variant = (card["variant"] or "").lower()
    if "reverse" in variant:
        wanted = [p for p in printings if "reverse" in p]
    elif "1st edition" in variant:
        wanted = [p for p in printings if "1st" in p]
    else:
        wanted = [p for p in printings if "reverse" not in p and "1st" not in p]
    return sorted(wanted)[0] if wanted else None


def link_cards(cards, snapshot):
    """Attach today's TCGdex prices and our collected history to each matching checklist card."""
    by_product = {}
    for k, c in snapshot.items():
        for p in (c["pricing"].get("tcgplayer") or {}).values():
            if isinstance(p, dict) and p.get("productId"):
                by_product.setdefault(str(p["productId"]), k)
    links = _read_links()
    history = _read_history()
    for card in cards:
        k = links.get(card["key"]) or by_product.get(str(card["tcgId"]))
        if not k or k not in snapshot:
            continue
        sc = snapshot[k]
        tp_all = {p: v for p, v in (sc["pricing"].get("tcgplayer") or {}).items() if isinstance(v, dict)}
        tp_printing = _pick_tcgplayer(card, tp_all)
        # Cardmarket's "holo" price is the holo copy of a card that also comes non-holo (reverse holos, McDonald's Holofoil)
        cm_printing = "holo" if "reverse" in (card["variant"] or "").lower() or card["variant"] == "Holofoil" else "normal"
        cm = sc["pricing"].get("cardmarket") or {}
        sfx = "-holo" if cm_printing == "holo" else ""
        hist_tp = history.get((sc["lang"], sc["id"], "TCGplayer", tp_printing), [])
        hist_cm = history.get((sc["lang"], sc["id"], "Cardmarket", cm_printing), [])
        card["tcgdex"] = {
            "id": sc["id"], "lang": sc["lang"],
            "tcgplayer": {"printing": tp_printing, "market": tp_all[tp_printing].get("marketPrice"),
                          "low": tp_all[tp_printing].get("lowPrice"), "mid": tp_all[tp_printing].get("midPrice")} if tp_printing else None,
            "cardmarket": {"printing": cm_printing, "avg": cm.get("avg" + sfx), "trend": cm.get("trend" + sfx),
                           "avg30": cm.get("avg30" + sfx)} if cm.get("avg" + sfx) is not None or cm.get("trend" + sfx) else None,
            "since": min([h["date"] for h in hist_tp + hist_cm], default=None),
            "historyTcgplayer": hist_tp,
            "historyCardmarket": hist_cm,
        }
    return cards


def _read_history():
    """(lang, id, marketplace, printing) -> [{"date", "price"}] using TCGplayer market / Cardmarket trend."""
    out = {}
    if not PRICES_CSV.exists():
        return out
    with PRICES_CSV.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            value = r["market"] if r["marketplace"] == "TCGplayer" else (r["trend"] or r["market"])
            if value:
                out.setdefault((r["lang"], r["tcgdex_id"], r["marketplace"], r["printing"]), []).append(
                    {"date": r["date"], "price": float(value)})
    # Days the daily run missed, estimated by fill_gaps.py (kept in their own file so the real record stays untouched)
    if ESTIMATED_CSV.exists():
        with ESTIMATED_CSV.open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                series = out.setdefault((r["lang"], r["tcgdex_id"], r["marketplace"], r["printing"]), [])
                if not any(p["date"] == r["date"] for p in series):
                    series.append({"date": r["date"], "price": float(r["price"]), "est": True})
    for series in out.values():
        series.sort(key=lambda p: p["date"])
    return out


LOG = HERE / "data" / "tcgdex_log.txt"


def _log(message):
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M}  {message}"
    if sys.stdout:  # no console when run by the daily scheduled task (pythonw)
        print(line)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


if __name__ == "__main__":
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8")
    today = dt.date.today().isoformat()
    already = (SNAPSHOTS / f"{today}.json").exists()
    try:
        snap = take_snapshot(today)
    except Exception as e:
        _log(f"FAILED: {e}")
        sys.exit(1)  # lets the scheduled task retry later
    if not already:
        days = len(list(SNAPSHOTS.glob("*.json")))
        _log(f"saved prices for {len(snap)} Bulbasaur cards ({days} day(s) collected so far)")
    elif sys.stdout:
        print("TCGdex prices already saved today.")
