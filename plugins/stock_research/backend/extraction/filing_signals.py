"""Conservative, evidence-bound financial cues and entity spans."""
from dataclasses import dataclass
from decimal import Decimal
import re

from .filing_sections import containing_section
from .xbrl_tables import number

CUES = {
    "buyback": r"\b(?:share|stock) repurchases?\b|\bbuyback(?:s| program)?\b",
    "atm_offering": r"\bat[ -]the[ -]market (?:equity |sales )?(?:offering|program|agreement)\b",
    "convertible_debt": r"\bconvertible (?:senior |subordinated )?(?:notes?|debentures?|debt)\b",
    "stock_based_compensation": r"\b(?:stock|share)[ -]based compensation\b",
    "debt_maturity": r"\b(?:debt maturit\w+|(?:notes|loans|debentures) due (?:20\d\d|[A-Z][a-z]+ \d))",
    "interest_rate": r"\b(?:interest rate|coupon rate|basis points|(?:SOFR|LIBOR) plus)\b",
}
CUE_PATTERNS = {kind: re.compile(value, re.I) for kind, value in CUES.items()}
NAME = r"[A-Z][\w'\-]+(?:[ .]+[A-Z][\w'\-]+){1,4}"
CORP = rf"(?:{NAME}|[A-Z][\w'\-]+),?\s+(?:Inc\.?|Corp\.?|Corporation|LLC|L\.L\.C\.|Ltd\.?|LP|LLP|plc|Company)"
ENTITY_PATTERNS = (
    ("officer", "person", re.compile(
        rf"(?i:\bappointed|elected|named|selected)\s+(?P<name>{NAME}?)\s*,?\s+(?i:as|to serve as)\s+"
        r"(?i:(?:our |the |its )?(?:chief |president|director|chair|treasurer|controller|secretary|executive vice))")),
    ("director", "person", re.compile(
        rf"(?P<name>{NAME})\s*,?\s+(?i:(?:was |has been )?(?:elected|appointed|nominated) (?:as a |to the )?(?:director|board))")),
    ("auditor", "organization", re.compile(
        rf"(?i:independent registered public accounting firm[, ]*(?:is|was|will be)?[ :]+)(?P<name>{CORP})")),
    ("subsidiary", "organization", re.compile(
        rf"(?i:\b(?:wholly[- ]owned )?subsidiar(?:y|ies)(?: of ours)?[, :]\s*)(?P<name>{CORP})")),
    ("customer", "organization", re.compile(
        rf"(?i:\b(?:customer|counterparty)[, :]\s*)(?P<name>{CORP})")),
)
IDENTIFIERS = (
    ("cik", re.compile(r"\b(?:CIK|Central Index Key)\s*[:#]?\s*(\d{1,10})\b", re.I)),
    ("ticker", re.compile(r"\b(?i:trading symbol|ticker(?: symbol)?)\s*[:\-]?\s*([A-Z][A-Z0-9.\-]{0,9})\b")),
)
FIGURE = re.compile(
    r"(?P<currency>\b(?:USD|EUR|GBP|CAD|AUD|JPY)\s*|[$€£¥]\s*)?(?P<amount>\(?[-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\)?)"
    r"(?:\s*(?P<scale>thousand|million|billion)\b)?\s*(?P<unit>%|percent\b|bps\b|basis points\b|[x×](?!\w))?",
    re.I)
DATE = re.compile(r"\b(?:20\d{2}[-/]\d{1,2}[-/]\d{1,2}|(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|"
                  r"May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
                  r"\.? \d{1,2},? (?:19|20)\d{2})\b", re.I)
CONCENTRATION = re.compile(r"\b(?:customer|customers)\b.{0,140}?\b(?:(more than|greater than|over|in excess of)\s+)?"
                           r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+(?:our |total |net )?"
                           r"(?:revenue|sales|receivables)", re.I)
BOILERPLATE = re.compile(r"\b(?:forward[- ]looking statements|safe harbor|actual results may differ)\b", re.I)
POWER = {"thousand": 3, "million": 6, "billion": 9}


@dataclass(frozen=True)
class Name:
    kind: str
    entity_type: str
    name: str
    start: int
    end: int


def names_in(text, section=""):
    for kind, entity_type, pattern in ENTITY_PATTERNS:
        if kind in {"officer", "director", "auditor"} and section and section not in {"5.02", "GOVERNANCE", "10"}:
            if not section.startswith(("GOVERNANCE.", "COMPENSATION")):
                continue
        for match in pattern.finditer(text):
            yield Name(kind, entity_type, match["name"], *match.span("name"))


def figures_in(text):
    for match in FIGURE.finditer(text):
        if not any(match[group] for group in ("currency", "scale", "unit")):
            continue
        amount = number(match["amount"])
        if amount is None:
            continue
        suffix = (match["unit"] or "").casefold()
        unit = ("percent" if suffix in {"%", "percent"} else "bps" if suffix in {"basis points", "bps"}
                else "multiple" if suffix in {"x", "×"} else (match["currency"] or "unspecified").strip())
        scale = Decimal(10) ** POWER.get((match["scale"] or "").lower(), 0)
        yield {"value": amount, "unit": unit, "scale": scale, "char_start": match.start(), "char_end": match.end()}


def extract_signals(blocks, sections):
    for block in blocks:
        section = containing_section(sections, block.start)
        code = section.code if section else ""
        text = block.text
        if BOILERPLATE.search(text):
            yield _signal(block, code, "boilerplate")
            continue
        for kind, pattern in IDENTIFIERS:
            for match in pattern.finditer(text):
                identifier = match[1].zfill(10) if kind == "cik" else match[1]
                yield _signal(block, code, kind, match.span(1), identifier=identifier)
        for name in names_in(text, code):
            yield _signal(block, code, name.kind, (name.start, name.end),
                          name=name.name, entity_type=name.entity_type)
        for kind, pattern in CUE_PATTERNS.items():
            for match in pattern.finditer(text):
                yield _signal(block, code, kind, match.span())
        for match in CONCENTRATION.finditer(text):
            percent = Decimal(match[2])
            if percent > 10 or (percent == 10 and match[1]):
                yield _signal(block, code, "customer_concentration", match.span(), value=percent,
                              comparator=">" if match[1] else "=", unit="percent")
        dates = [m[0] for m in DATE.finditer(text)]
        figures = list(figures_in(text)) if dates else []
        if figures:
            yield _signal(block, code, "quantitative_fact", dates=dates, figures=figures)


def _signal(block, section, kind, span=None, **details):
    start, end = span or (0, len(block.text))
    return {"kind": kind, "section": section, "char_start": block.start + start, "char_end": block.start + end,
            "text": block.text[start:end], "block_start": block.start, **details}
