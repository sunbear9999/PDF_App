"""Exact Company Facts and financial HTML table normalization."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation, localcontext
import re

from .filing_sections import clean, containing_section

METRICS = {
    "Revenues": ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"),
    "OperatingIncomeLoss": ("OperatingIncomeLoss",),
    "NetIncomeLoss": ("NetIncomeLoss",),
    "OperatingCashFlow": ("NetCashProvidedByUsedInOperatingActivities",),
    "LongTermDebt": ("LongTermDebt", "LongTermDebtNoncurrent"),
    "Cash": ("CashAndCashEquivalentsAtCarryingValue",),
    "Capex": ("PaymentsToAcquirePropertyPlantAndEquipment",),
    "DilutedShares": ("WeightedAverageNumberOfDilutedSharesOutstanding",),
}
SCALES = {"thousand": 3, "million": 6, "billion": 9}
SCALE = re.compile(r"\bin\s+(thousand|million|billion)s\b", re.I)
PER_SHARE = re.compile(r"\bper[- ]share\b", re.I)
PERCENT = re.compile(r"(?:%|\bpercent\b)", re.I)
CURRENCY = re.compile(r"\b(USD|EUR|GBP|CAD|JPY|AUD|CHF|CNY)\b", re.I)
NUMBER = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+")
NOTE_NUMBER = re.compile(r"^\(?\s*(\d{1,3}[a-z]?)\s*\)?$", re.I)
NOTE_HREF = re.compile(r"(?:note|fn|footnote)[-_]?(\d{1,3}[a-z]?)\b", re.I)


def number(raw):
    if not isinstance(raw, (str, int, Decimal)) or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, Decimal)):
        value = Decimal(raw)
        return value if value.is_finite() else None
    text = clean(raw).replace("−", "-").replace("\u00a0", "").replace(" ", "")
    negative = text.startswith("(") and text.endswith(")")
    text = text[1:-1] if negative else text
    signed = text.startswith(("-", "+"))
    sign = text[:1] if signed else ""
    text = (text[1:] if signed else text).strip("$€£¥").removesuffix("%")
    if not NUMBER.fullmatch(text):
        return None
    try:
        value = Decimal(("-" if negative else sign) + text.replace(",", ""))
        return value if value.is_finite() else None
    except InvalidOperation:
        return None


def _column_scale(context, label):
    if PER_SHARE.search(label):
        return Decimal(1)
    match = SCALE.search(context)
    return Decimal(10) ** SCALES[match[1].lower()] if match else Decimal(1)


def _unit(label, raw):
    text = f"{raw} {label}"
    if PERCENT.search(text):
        return "percent"
    currency = CURRENCY.search(text)
    code = currency[1].upper() if currency else "$" if "$" in text else "EUR" if "€" in text else "GBP" if "£" in text else ""
    if PER_SHARE.search(text):
        return f"{code}/share" if code else "per share"
    if re.search(r"\bshares\b", label, re.I):
        return "shares"
    return code


def _notes(row):
    values = set()
    for tag in row.find_all(["sup", "a"]):
        if tag.name == "sup":
            match = NOTE_NUMBER.fullmatch(clean(tag.get_text()))
        else:
            href = str(tag.get("href") or "")
            match = NOTE_HREF.search(href) if href.startswith("#") else None
        if match:
            values.add(f"NOTE.{match[1].upper()}")
    for match in re.finditer(r"\bnote\s+(\d{1,3}[a-z]?)\b", row.get_text(" ", strip=True), re.I):
        values.add(f"NOTE.{match[1].upper()}")
    return sorted(values)


def _cell_text(cell):
    references = set(cell.find_all("sup"))
    return clean(" ".join(str(node) for node in cell.find_all(string=True)
                          if not any(parent in references for parent in node.parents)))


def _table_context(table):
    caption = table.find("caption", recursive=False)
    previous = table.find_previous(["p", "div"])
    preceding = clean(previous.get_text(" ", strip=True)) if previous and not previous.find("table") else ""
    return " ".join((preceding if len(preceding) <= 200 else "",
                     clean(caption.get_text(" ", strip=True)) if caption else ""))


def html_tables(soup, sections, lines):
    for table_id, table in enumerate(soup.find_all("table")):
        if table.find_parent("table") or not table.sourceline:
            continue
        context = _table_context(table)
        raw_start = lines[table.sourceline - 1] + (table.sourcepos or 0)
        section = containing_section(sections, raw_start, raw=True)
        headers = {}
        for row_id, row in enumerate(table.find_all("tr")):
            if row.find_parent("table") is not table:
                continue
            cells = row.find_all(["td", "th"], recursive=False)
            display = [_cell_text(cell) for cell in cells]
            if not display:
                continue
            if all(cell.name == "th" for cell in cells) or _scale_only(display):
                headers.update(enumerate(display))
                context += " " + " ".join(display)
                continue
            label = next((text for text in display if re.search(r"[a-z]", text, re.I)), "")
            if not label:
                continue
            for col, raw in enumerate(display):
                if (value := number(raw)) is None:
                    continue
                column = headers.get(col, "")
                currency_hint = CURRENCY.search(context)
                unit = _unit(f"{label} {column} {currency_hint[1] if currency_hint else ''}", raw)
                scale = Decimal(1) if unit == "percent" else _column_scale(
                    context, f"{label} {column}")
                with localcontext() as ctx:
                    ctx.prec = max(28, len(value.as_tuple().digits) + 12)
                    normalized = value * scale
                yield {"table": table_id, "row": row_id, "column": col, "label": label,
                       "column_label": headers.get(col, ""), "value": normalized, "unit": unit, "scale": scale,
                       "reported_value": value, "note_refs": _notes(row),
                       "section": section.code if section else "", "raw_start": (
                           lines[row.sourceline - 1] + (row.sourcepos or 0) if row.sourceline else raw_start),
                       "line": row.sourceline or table.sourceline}


def _scale_only(cells):
    return len([item for item in cells if item]) == 1 and bool(SCALE.search(" ".join(cells)))


def company_facts(document):
    taxonomy = document.get("facts", {}).get("us-gaap", {})
    rows = {}
    for metric, aliases in METRICS.items():
        for priority, concept in enumerate(aliases):
            for unit, items in taxonomy.get(concept, {}).get("units", {}).items():
                _add_facts(rows, metric, concept, priority, unit, items)
    result = sorted(rows.values(), key=lambda row: (row["metric"], row["period_end"], row["filed"],
                                                    row["accession_number"], row["concept"]))
    _flag_restatements(result)
    return result


def _add_facts(rows, metric, concept, priority, unit, items):
    for item in items:
        value = number(item.get("val"))
        if value is None or not item.get("end") or not item.get("accn"):
            continue
        key = (metric, unit, item.get("start", ""), item["end"], item["accn"], concept)
        row = {"metric": metric, "concept": concept, "unit": unit, "value": value, "scale": Decimal(1),
               "period_start": key[2], "period_end": key[3], "accession_number": key[4],
               "form_type": item.get("form", ""), "filed": item.get("filed", ""),
               "concept_priority": priority, "restated": False, "previous_accession": ""}
        if key in rows and rows[key]["value"] != value:
            row.update(conflicting=True)
        rows[key] = row


def _flag_restatements(rows):
    periods = defaultdict(list)
    for row in rows:
        key = tuple(row[name] for name in ("concept", "unit", "period_start", "period_end"))
        periods[key].append(row)
    for group in periods.values():
        prior = None
        for row in group:
            if row.get("conflicting") or not row["filed"]:
                continue
            if prior and row["filed"] > prior["filed"] and row["value"] != prior["value"]:
                row.update(restated=True, previous_accession=prior["accession_number"])
            if prior is None or row["filed"] > prior["filed"]:
                prior = row
