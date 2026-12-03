"""Read and update the Owned (column A) and Notes (column K) cells of the Bulbasaur checklist.

Edits are made directly in the sheet's XML so everything else in the workbook
(Excel's checkboxes, formulas, links, formatting) is copied across untouched.
"""
import datetime as dt
import os
import re
import shutil
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from fetch_prices import CHECKLIST, DATA, read_checklist

SHEET = "xl/worksheets/sheet1.xml"
WORKBOOK = "xl/workbook.xml"
BACKUPS = DATA / "backups"

# Notes the dashboard is allowed to overwrite; any other note is the user's own and is left alone
STATUS_NOTES = {"": "", "ordered": "Ordered", "en route": "En route", "en route?": "En route"}
NOTE_FOR_STATUS = {"": "", "Ordered": "ordered", "En route": "en route"}


class SyncError(Exception):
    pass


def status_from_note(note):
    text = (note or "").strip().lower()
    if text in STATUS_NOTES:
        return STATUS_NOTES[text]
    return "En route" if "en route" in text else ""


def read_state():
    """{card key: {"owned", "status", "note"}} straight from the spreadsheet."""
    return {c["key"]: {"owned": c["owned"], "status": status_from_note(c["note"]), "note": c["note"] or ""}
            for c in read_checklist()}


def _col_index(ref):
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n


def _set_cell(sheet_xml, row, col, new_inner, cell_type):
    """Replace (or insert) one <c> element. new_inner=None empties the cell but keeps its style."""
    ref = f"{col}{row}"
    row_m = re.search(rf'<row r="{row}"[^>]*>(.*?)</row>', sheet_xml, re.S)
    if not row_m:
        raise SyncError(f"Row {row} not found in the spreadsheet")
    cells = row_m.group(1)
    cell_m = re.search(rf'<c r="{ref}"(?P<attrs>[^>]*?)(?:/>|>.*?</c>)', cells, re.S)
    style = ""
    if cell_m:
        s = re.search(r'\ss="\d+"', cell_m.group("attrs"))
        style = s.group(0) if s else ""
    if new_inner is None:
        new_cell = f'<c r="{ref}"{style}/>'
    else:
        new_cell = f'<c r="{ref}"{style} t="{cell_type}">{new_inner}</c>'
    if cell_m:
        cells = cells[:cell_m.start()] + new_cell + cells[cell_m.end():]
    else:
        # insert in column order
        pos = len(cells)
        for m in re.finditer(r'<c r="([A-Z]+)\d+"', cells):
            if _col_index(m.group(1)) > _col_index(col):
                pos = m.start()
                break
        cells = cells[:pos] + new_cell + cells[pos:]
    return sheet_xml[:row_m.start(1)] + cells + sheet_xml[row_m.end(1):]


def update_card(key, owned=None, status=None):
    """Write one card's Owned checkbox and/or status note. Returns the card's new state."""
    cards = {c["key"]: c for c in read_checklist()}
    card = cards.get(key)
    if not card:
        raise SyncError("That card isn't in the spreadsheet any more. Run Update prices to refresh the dashboard.")
    row = card["row"]

    with zipfile.ZipFile(CHECKLIST) as z:
        entries = [(info, z.read(info.filename)) for info in z.infolist()]
    files = {info.filename: data for info, data in entries}
    sheet = files[SHEET].decode("utf-8")

    if owned is not None:
        sheet = _set_cell(sheet, row, "A", f"<v>{1 if owned else 0}</v>", "b")
    if status is not None:
        current = (card["note"] or "").strip().lower()
        if current not in STATUS_NOTES:
            raise SyncError(f'Row {row} already has your own note ("{card["note"]}") in the Notes column, so it was left alone.')
        note = NOTE_FOR_STATUS[status]
        sheet = _set_cell(sheet, row, "K", f"<is><t>{escape(note)}</t></is>" if note else None, "inlineStr")

    # Ask Excel to recalculate formulas (like the Master Set %) next time the file is opened
    workbook = files[WORKBOOK].decode("utf-8")
    if "fullCalcOnLoad" not in workbook:
        if "<calcPr" in workbook:
            workbook = workbook.replace("<calcPr", '<calcPr fullCalcOnLoad="1"', 1)
        else:
            workbook = workbook.replace("</workbook>", '<calcPr fullCalcOnLoad="1"/></workbook>')

    files[SHEET] = sheet.encode("utf-8")
    files[WORKBOOK] = workbook.encode("utf-8")
    _backup_once_a_day()
    tmp = CHECKLIST.with_name(CHECKLIST.stem + ".dashboard-tmp.xlsx")
    with zipfile.ZipFile(tmp, "w") as out:
        for info, _ in entries:
            out.writestr(info, files[info.filename])
    try:
        os.replace(tmp, CHECKLIST)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise SyncError("The spreadsheet is open in Excel, so it can't be changed. Close it in Excel and try again.")

    return read_state()[key]


def _backup_once_a_day():
    BACKUPS.mkdir(parents=True, exist_ok=True)
    target = BACKUPS / f"{CHECKLIST.stem} {dt.date.today().isoformat()}.xlsx"
    if not target.exists():
        shutil.copy2(CHECKLIST, target)
