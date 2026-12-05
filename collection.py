"""The Bulbasaur collection: every card on the checklist, and whether you have it.

collection.csv is the master list (it replaced Bulbasaur Checklist.xlsx). One row per card:
  owned      yes / no
  status     blank, Ordered or En route
  condition  blank, NM, LP, MP, HP or DMG: the condition of your copy
  number, name, set, variant, language
  copy       1, 2... tells apart identical rows (e.g. two e-Starter 001/029)
  tcgplayer_url   the card's TCGplayer product page, if it has one
  note       anything else you want to remember about the card

The dashboard changes owned / status / condition straight in this file on GitHub, so pull before editing it by hand.
Open it in Excel or any text editor to add cards; keep the header row as it is.
"""
import csv
import re
import urllib.parse
from pathlib import Path

HERE = Path(__file__).parent
COLLECTION = HERE / "collection.csv"
COLUMNS = ["owned", "status", "condition", "number", "name", "set", "variant", "language", "copy", "tcgplayer_url", "note"]
STATUSES = ("", "Ordered", "En route")
CONDITIONS = {"NM": "Near Mint", "LP": "Lightly Played", "MP": "Moderately Played", "HP": "Heavily Played", "DMG": "Damaged"}


def ebay_search_url(card, sold=False):
    """Plain eBay search for this card."""
    words = [card["name"], card["number"], card["set"]]
    if card["variant"] and card["variant"] not in ("Standard", "Normal", card["set"]):
        words.append(card["variant"])
    if card["language"] and card["language"] != "English":
        words.append(card["language"])
    params = {"_nkw": " ".join(str(w) for w in words) + " pokemon card", "_sacat": "0"}
    if sold:
        params.update({"LH_Sold": "1", "LH_Complete": "1"})
    return "https://www.ebay.com/sch/i.html?" + urllib.parse.urlencode(params)


def card_key(number, set_name, variant, language, copy):
    return "|".join(str(v if v is not None else "None") for v in (number, set_name, variant, language, copy))


def read_collection():
    """Cards in file order, in the shape the price scripts and dashboard use."""
    with COLLECTION.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    cards = []
    for i, r in enumerate(rows, start=2):  # "row" = line in the file, like a spreadsheet row
        m = re.search(r"/product/(\d+)", r.get("tcgplayer_url") or "")
        tcg_id = m.group(1) if m else None
        status = (r.get("status") or "").strip()
        status = next((s for s in STATUSES if s.lower() == status.lower()), "")
        condition = (r.get("condition") or "").strip().upper()
        card = {
            "row": i,
            "myCondition": condition if condition in CONDITIONS else "",
            "owned": (r.get("owned") or "").strip().lower() in ("yes", "y", "true", "1", "x"),
            "status": status,
            "enRoute": status == "En route",
            "note": (r.get("note") or "").strip() or None,
            "number": (r.get("number") or "").strip(),
            "name": (r.get("name") or "").strip(),
            "set": (r.get("set") or "").strip() or None,
            "variant": (r.get("variant") or "").strip() or None,
            "language": (r.get("language") or "").strip() or None,
            "copy": int(r.get("copy") or 1),
            "tcgId": tcg_id,
            "tcgUrl": f"https://www.tcgplayer.com/product/{tcg_id}" if tcg_id else None,
        }
        card["key"] = card_key(card["number"], card["set"], card["variant"], card["language"], card["copy"])
        card["ebayUrl"] = ebay_search_url(card)
        card["ebaySoldUrl"] = ebay_search_url(card, sold=True)
        cards.append(card)
    return cards


def write_collection(rows):
    """rows: list of dicts with COLUMNS. Written the same way the dashboard writes it (plain CSV, \\n line ends)."""
    with COLLECTION.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
