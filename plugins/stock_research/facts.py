"""Source-linked raw XBRL fact rows with explicit period and unit boundaries."""

from datetime import date

from .models import decimal

CONCEPTS = {
    "Revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"),
    "Operating income": ("OperatingIncomeLoss",),
    "Net income": ("NetIncomeLoss", "ProfitLoss"),
    "Operating cash flow": ("NetCashProvidedByUsedInOperatingActivities",),
    "Long-term debt": ("LongTermDebt", "LongTermDebtNoncurrent"),
    "Diluted shares": ("WeightedAverageNumberOfDilutedSharesOutstanding",),
}
PERIODS_PER_METRIC = 12


def company_facts(document, sources):
    taxonomy = document.get("facts", {}).get("us-gaap", {})
    rows = []
    for label, concepts in CONCEPTS.items():
        concept = next((tag for tag in concepts if taxonomy.get(tag, {}).get("units")), "")
        values = _rows(taxonomy.get(concept, {}).get("units", {}))[:PERIODS_PER_METRIC]
        comparable = {(unit, _period(value)) for unit, value in values}
        for unit, value in values:
            accession = value.get("accn", "")
            period = _period(value)
            comparison = f"{period} · mixed periods or units" if len(comparable) > 1 else period
            rows.append((label, concept, str(decimal(value["val"])), unit, value.get("start", ""),
                         value["end"], value.get("form", ""), accession, sources.get(accession, ""),
                         comparison))
        if not values:
            rows.append((label, concept, "", "", "", "", "", "", "", "No comparable filing fact"))
    return rows


def _period(value):
    if not value.get("start"):
        return "Instant"
    try:
        days = (date.fromisoformat(value["end"]) - date.fromisoformat(value["start"])).days + 1
    except ValueError:
        return "Unknown period"
    if 75 <= days <= 105:
        return "Quarter"
    if 330 <= days <= 400:
        return "Year"
    return f"{days} days"


def _rows(units):
    recent = {}
    for unit, values in units.items():
        for value in values:
            if not value.get("end") or "val" not in value:
                continue
            key = (unit, value.get("start"), value["end"], value.get("accn"))
            recent[key] = (unit, value)
    return sorted(recent.values(), key=lambda item: (item[1]["end"], item[1].get("filed", "")), reverse=True)
