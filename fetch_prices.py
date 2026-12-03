"""Fetch TCGplayer price history for every card in the Bulbasaur checklist,
fill gaps from PriceCharting (cards listed in pricecharting_links.csv),
and build dashboard.html.

Run:  python fetch_prices.py
The checklist is only read, never modified.
"""
import csv
import datetime as dt
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import openpyxl

import justtcg_snapshot
import tcgdex_snapshot

CHECKLIST = Path(r"G:\My Drive\07. Pokemon\Bulbasaur Checklist.xlsx")
HERE = Path(__file__).parent
DATA = HERE / "data"
RAW = DATA / "raw"
SNAPSHOTS = DATA / "snapshots.csv"
TEMPLATE = HERE / "dashboard_template.html"
OUTPUT = HERE / "dashboard.html"

PC_LINKS = HERE / "pricecharting_links.csv"

HISTORY_URL ="https://infinite-api.tcgplayer.com/price/history/{id}/detailed?range=annual"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
CONDITIONS = ["Near Mint", "Lightly Played", "Moderately Played", "Heavily Played", "Damaged"]


def cell_text(value):
    """Return the visible text of a cell, unwrapping =HYPERLINK(url, text)."""
    if isinstance(value, str) and value.startswith("=HYPERLINK("):
        m = re.match(r'=HYPERLINK\("([^"]*)"\s*,\s*"([^"]*)"\)', value)
        return (m.group(2), m.group(1)) if m else (value, None)
    return (value, None)


def ebay_search_url(card, sold=False):
    """Plain eBay search for this card (the checklist's own links carry affiliate tracking that can redirect to eBay's homepage)."""
    words = [card["name"], card["number"], card["set"]]
    if card["variant"] and card["variant"] not in ("Standard", "Normal", card["set"]):
        words.append(card["variant"])
    if card["language"] and card["language"] != "English":
        words.append(card["language"])
    params = {"_nkw": " ".join(str(w) for w in words) + " pokemon card", "_sacat": "0"}
    if sold:
        params.update({"LH_Sold": "1", "LH_Complete": "1"})
    return "https://www.ebay.com/sch/i.html?" + urllib.parse.urlencode(params)


def read_checklist():
    wb = openpyxl.load_workbook(CHECKLIST, read_only=True)
    try:
        rows = list(wb.active.iter_rows(min_row=2, max_col=13, values_only=True))
    finally:
        wb.close()  # read-only mode keeps the file open otherwise, which blocks saving changes to it on Windows
    cards = []
    seen = {}
    for row_num, r in enumerate(rows, start=2):
        if not any(c is not None for c in r):
            continue
        name, name_link = cell_text(r[3])
        tcg_id = None
        if name_link:
            m = re.search(r"product%2F(\d+)", name_link)
            tcg_id = m.group(1) if m else None
        number = str(r[2]) if r[2] is not None else ""
        # Identical checklist rows (e.g. two e-Starter 001/029) are told apart by copy 1, 2...
        base = (number, r[4], r[5], r[6])
        seen[base] = seen.get(base, 0) + 1
        cards.append({
            "row": row_num,
            "owned": r[0] is True,
            "enRoute": isinstance(r[10], str) and "en route" in r[10].lower(),
            "note": str(r[10]) if r[10] is not None else None,
            "number": number,
            "name": name,
            "set": r[4],
            "variant": r[5],
            "language": r[6],
            "copy": seen[base],
            "key": "|".join(str(v) for v in (*base, seen[base])),
            "tcgId": tcg_id,
            "tcgUrl": f"https://www.tcgplayer.com/product/{tcg_id}" if tcg_id else None,
        })
    for c in cards:
        c["ebayUrl"] = ebay_search_url(c)
        c["ebaySoldUrl"] = ebay_search_url(c, sold=True)
    return cards


def fetch_history(tcg_id, today):
    """Download (or reuse today's cached copy of) a product's annual history."""
    cache = RAW / f"{today}_{tcg_id}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    req = urllib.request.Request(HISTORY_URL.format(id=tcg_id), headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    cache.write_text(json.dumps(data), encoding="utf-8")
    time.sleep(1)  # be polite to TCGplayer
    return data


def pick_series(card, history):
    """Choose the TCGplayer printing + condition that matches the checklist variant."""
    results = history.get("result", [])
    if not results:
        return None
    variant = (card["variant"] or "").lower()
    printings = {r["variant"] for r in results}

    def total_sold(p):
        return sum(int(r["totalQuantitySold"]) for r in results if r["variant"] == p)

    if len(printings) == 1:
        # The product page is specific to this card (e.g. a stamped promo), whatever TCGplayer calls the printing
        wanted = list(printings)
    elif "reverse" in variant:
        wanted = [p for p in printings if "reverse" in p.lower()]
    elif "1st edition" in variant:
        wanted = [p for p in printings if "1st edition" in p.lower()]
    else:
        wanted = [p for p in printings if "reverse" not in p.lower() and "1st edition" not in p.lower()]
        holo = [p for p in wanted if "holofoil" in p.lower()]
        if "holo" in variant and holo:
            wanted = holo  # e.g. McDonald's 2021 "Holofoil" vs the plain copy on the same product page
    if not wanted:
        return None
    printing = max(wanted, key=total_sold)

    for condition in CONDITIONS:
        for r in results:
            has_price = any(float(b["marketPrice"]) > 0 for b in r["buckets"])
            if r["variant"] == printing and r["condition"] == condition and has_price:
                return r
    return None


def condition_tiers(history, printing):
    """Latest market price for each condition of one printing, e.g. {"Near Mint": 15.46, ...}."""
    tiers = {}
    for r in history.get("result", []):
        if r["variant"] != printing:
            continue
        prices = [float(b["marketPrice"]) for b in sorted(r["buckets"], key=lambda b: b["bucketStartDate"])]
        prices = [p for p in prices if p > 0]
        if prices:
            tiers[r["condition"]] = prices[-1]
    return tiers


def summarize(series):
    buckets = sorted(series["buckets"], key=lambda b: b["bucketStartDate"])
    points = [
        {"date": b["bucketStartDate"], "price": float(b["marketPrice"]), "sold": int(b["quantitySold"])}
        for b in buckets
    ]
    points = [p for p in points if p["price"] > 0]
    if not points:
        return None
    current = points[-1]["price"]

    def change_since(weeks):
        if len(points) <= weeks:
            return None
        then = points[-1 - weeks]["price"]
        return (current - then) / then if then else None

    return {
        "printing": series["variant"],
        "condition": series["condition"],
        "price": current,
        "change3m": change_since(13),
        "change1y": (current - points[0]["price"]) / points[0]["price"] if len(points) > 13 else None,
        "sold3m": sum(p["sold"] for p in points[-13:]),
        "sold1y": sum(p["sold"] for p in points),
        "history": points,
    }


def read_pc_links(cards):
    """Map checklist row -> PriceCharting URL."""
    if not PC_LINKS.exists():
        return {}
    with PC_LINKS.open(encoding="utf-8-sig", newline="") as f:
        links = {(r["number"], r["set"], r["variant"], r["language"], int(r["copy"] or 1)): r["pricecharting_url"].strip()
                 for r in csv.DictReader(f) if r["pricecharting_url"].strip()}
    by_row = {}
    for c in cards:
        url = links.get((c["number"], c["set"], c["variant"], c["language"], c["copy"]))
        if url:
            by_row[c["row"]] = url
    return by_row


def fetch_pricecharting(url, today):
    """Return monthly ungraded prices from a PriceCharting card page (cached per day)."""
    cache = RAW / f"{today}_pc_{re.sub(r'[^a-z0-9]+', '-', url.split('/game/')[-1].lower())}.html"
    if cache.exists():
        page = cache.read_text(encoding="utf-8")
    else:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as resp:
            page = resp.read().decode("utf-8", "ignore")
        cache.write_text(page, encoding="utf-8")
        time.sleep(3)  # be polite to PriceCharting
    m = re.search(r"VGPC\.chart_data = (\{.*?\});", page)
    if not m:
        return None
    # "used" is PriceCharting's ungraded price, in cents, one point per month
    return [
        {"date": dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).date().isoformat(), "price": cents / 100}
        for ms, cents in json.loads(m.group(1)).get("used", []) if cents > 0
    ]


def summarize_monthly(points):
    if not points:
        return None
    current = points[-1]["price"]

    def change_since(months):
        if len(points) <= months:
            return None
        then = points[-1 - months]["price"]
        return (current - then) / then if then else None

    return {
        "printing": "Ungraded",
        "condition": "Ungraded (any condition)",
        "price": current,
        "change3m": change_since(3),
        "change1y": change_since(12),
        "sold3m": None,
        "sold1y": None,
        "history": points,
    }


def append_snapshots(cards, today):
    new_file = not SNAPSHOTS.exists()
    with SNAPSHOTS.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["date", "row", "name", "set", "variant", "language", "source", "tcgId", "printing", "condition", "price"])
        for c in cards:
            if c.get("price") is not None:
                w.writerow([today, c["row"], c["name"], c["set"], c["variant"], c["language"], c["source"],
                            c["tcgId"], c["printing"], c["condition"], c["price"]])


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    RAW.mkdir(parents=True, exist_ok=True)
    today = dt.date.today().isoformat()
    cards = read_checklist()
    ids = sorted({c["tcgId"] for c in cards if c["tcgId"]})
    print(f"{len(cards)} cards in checklist, {len(ids)} TCGplayer products to fetch")

    histories = {}
    for i, tcg_id in enumerate(ids, 1):
        try:
            histories[tcg_id] = fetch_history(tcg_id, today)
            print(f"  [{i}/{len(ids)}] {tcg_id} ok")
        except Exception as e:
            print(f"  [{i}/{len(ids)}] {tcg_id} FAILED: {e}")

    for c in cards:
        h = histories.get(c["tcgId"])
        series = pick_series(c, h) if h else None
        summary = summarize(series) if series else None
        c.update(summary or {"price": None})
        c["source"] = "TCGplayer" if summary else None
        if summary:
            c["tiers"] = condition_tiers(h, summary["printing"])

    pc_links = read_pc_links(cards)
    todo = [c for c in cards if c["price"] is None and c["row"] in pc_links]
    print(f"{len(todo)} more cards to price from PriceCharting")
    for i, c in enumerate(todo, 1):
        c["pcUrl"] = pc_links[c["row"]]
        try:
            summary = summarize_monthly(fetch_pricecharting(c["pcUrl"], today))
            print(f"  [{i}/{len(todo)}] row {c['row']} {'ok' if summary else 'no price data'}")
        except Exception as e:
            summary = None
            print(f"  [{i}/{len(todo)}] row {c['row']} FAILED: {e}")
        if summary:
            c.update(summary)
            c["source"] = "PriceCharting"

    tcgdex_days = 0
    try:
        tcgdex_snapshot.link_cards(cards, tcgdex_snapshot.take_snapshot(today))
        tcgdex_days = len(list(tcgdex_snapshot.SNAPSHOTS.glob("*.json")))
        print(f"TCGdex: prices saved for today, {sum('tcgdex' in c for c in cards)} checklist cards matched, {tcgdex_days} day(s) collected")
    except Exception as e:
        print(f"TCGdex skipped: {e}")

    try:
        justtcg_snapshot.take_snapshot(today)  # at most once a day (about 3 of the free plan's requests)
        justtcg_snapshot.link_cards(cards)
        print(f"JustTCG: {sum('justtcg' in c for c in cards)} checklist cards matched")
    except Exception as e:
        print(f"JustTCG skipped: {e}")

    append_snapshots(cards, today)
    payload = {"generated": today, "tcgdexDays": tcgdex_days, "cards": cards}
    (DATA / "prices.json").write_text(json.dumps(payload, indent=1), encoding="utf-8")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", json.dumps(payload))
    OUTPUT.write_text(html, encoding="utf-8")

    priced = sum(1 for c in cards if c["price"] is not None)
    print(f"Priced {priced}/{len(cards)} cards. Dashboard written to {OUTPUT}")


if __name__ == "__main__":
    main()
