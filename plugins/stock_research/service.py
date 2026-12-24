"""Project-scoped portfolio operations executed by plugin workers."""

from dataclasses import dataclass, replace
from datetime import date
from uuid import uuid4

from .edgar import SYMBOL, Edgar, FilingImporter, normalize_exchange
from .models import Instrument, Lot, Position, ZERO, decimal, position_metrics, utc_now
from .quotes import MOCK, MockProvider, QuoteService, TwelveDataProvider
from .repository import Repository
from .backend.extraction.service import FilingExtraction


@dataclass(frozen=True)
class PortfolioRow:
    position: Position
    workspace_id: int
    state: object
    metrics: object
    lots: tuple
    filings: tuple


def combine_matches(symbol, quotes, edgar, cached):
    candidates = {item.key: item for item in cached if item.exchange}
    for item in quotes:
        item = replace(item, exchange=normalize_exchange(item.exchange))
        if item.exchange or not candidates:
            candidates[item.key] = item
    for item in edgar:
        existing = candidates.get(item.key)
        if existing is None:
            candidates[item.key] = item
        elif not existing.currency or existing.currency == item.currency:
            candidates[item.key] = replace(existing, cik=item.cik, currency=item.currency)
    for item in cached:
        existing = candidates.get(item.key)
        if existing and not existing.cik and item.cik:
            candidates[item.key] = replace(existing, cik=item.cik)
    return sorted(candidates.values(), key=lambda item: item.exchange) or cached or [Instrument(symbol, symbol)]


class PortfolioService:
    def __init__(self, api, token, settings):
        self.api = api
        self.token = token
        self.repo = Repository(api.db, token)
        provider = TwelveDataProvider(api.network, settings["key"]) if settings["key"] else MockProvider()
        self.quotes = QuoteService(self.repo, provider, settings["ttl"])
        self.edgar = Edgar(api.network, settings["user_agent"])
        self.extraction = FilingExtraction(api, token, self.edgar)
        self.edgar.archive = self.extraction.archive
        self.importer = FilingImporter(api, self.repo, self.edgar)
        self.sec_enabled = bool(settings["user_agent"].strip())
        self.tag_color = settings["tag_color"]

    def initialize(self, task_context):
        task_context.raise_if_cancelled()
        self.repo.initialize()
        self.extraction.repo.initialize()

    def analyze_imports(self, filings, task_context):
        parsed, children, failures = 0, 0, []
        ciks = set()
        for filing in filings:
            task_context.raise_if_cancelled()
            if filing.cik:
                ciks.add(filing.cik)
            try:
                result = self.extraction.reparse(filing.source_id, task_context=task_context, force=False,
                                                 fallback_ticker=filing.symbol, fallback_form=filing.form)
                parsed += result["status"] == "parsed"
                ids, problems = self.extraction.edgar_exhibits(filing.source_id, filing,
                                                              task_context=task_context, fetch=True)
                failures.extend(problems)
                for source_id in ids:
                    result = self.extraction.reparse(source_id, task_context=task_context, force=False)
                    children += result["status"] == "parsed"
            except Exception as exc:
                task_context.raise_if_cancelled()
                failures.append(f"{filing.accession}: {exc}")
        for cik in sorted(ciks):
            task_context.raise_if_cancelled()
            try:
                self.extraction.facts(cik, task_context=task_context, fetch=True)
            except Exception as exc:
                task_context.raise_if_cancelled()
                failures.append(f"Company Facts {cik}: {exc}")
        return parsed, children, failures

    def reparse_filings(self, source_ids, ticker, task_context, *, force=True):
        ids = set(source_ids)
        if ticker:
            with self.api.db.project_scope(self.token):
                for tag in self.api.tags.list_all():
                    if tag["name"].upper() not in {ticker.upper(), f"TICKER:{ticker.upper()}"}:
                        continue
                    for document in self.api.tags.get_docs_for_tag(tag["id"]):
                        path = document.get("path") or document.get("doc_id")
                        source = self.api.sources.get_by_path(path) if path else None
                        if source:
                            ids.add(source["id"])
        results = []
        seen, cik_set = set(), set()
        for source_id in sorted(ids):
            task_context.raise_if_cancelled()
            if source_id in seen:
                continue
            seen.add(source_id)
            try:
                filing = self.repo.filing_for_source(source_id)
                ticker_hint, form = (filing.symbol, filing.form) if filing else ("", "")
                results.append(self.extraction.reparse(source_id, task_context=task_context, force=force,
                                                       fallback_ticker=ticker_hint, fallback_form=form))
                if filing and force:
                    cik_set.add(filing.cik)
                    children, _ = self.extraction.edgar_exhibits(source_id, filing, task_context=task_context)
                    for child_id in children:
                        if child_id not in seen:
                            seen.add(child_id)
                            results.append(self.extraction.reparse(child_id, task_context=task_context, force=force))
            except (OSError, ValueError) as exc:
                results.append({"source_id": source_id, "status": "error", "message": str(exc)})
        for cik in cik_set:
            task_context.raise_if_cancelled()
            self.extraction.facts(cik, task_context=task_context)
        return results

    def lookup(self, symbol, task_context):
        symbol = symbol.strip().upper()
        if not SYMBOL.fullmatch(symbol):
            raise ValueError("Enter a ticker using letters, digits, dots or hyphens.")
        cached = self.repo.instruments(symbol)
        quotes, edgar = [], []
        notices = []
        if self.quotes.provider.name != MOCK:
            try:
                quotes = self.quotes.provider.lookup(symbol, task_context)
            except Exception:
                task_context.raise_if_cancelled()
                notices.append("Quote lookup is unavailable. Cached instruments are still usable.")
        if self.sec_enabled:
            try:
                edgar = self.edgar.lookup(symbol, task_context)
            except Exception:
                task_context.raise_if_cancelled()
                notices.append("SEC issuer lookup is unavailable. Check the User-Agent and network permission.")
        elif self.quotes.provider.name == MOCK:
            notices.append("Configure a SEC User-Agent to verify issuer names and import filings.")
        choices = combine_matches(symbol, quotes, edgar, cached)
        return choices, notices

    def preview(self, instrument, task_context):
        return self.quotes.refresh(instrument, task_context)

    def add(self, entries, task_context):
        additions = []
        for instrument, mode, purchase, paid, shares, fees, notes in entries:
            task_context.raise_if_cancelled()
            lot = make_lot(purchase, paid, shares, fees) if mode == "holding" else None
            if lot and not instrument.currency:
                raise ValueError("Confirm the trade currency before adding a holding.")
            state = self.quotes.refresh(instrument, task_context, history=True)
            reference = state.quote
            position = Position(str(uuid4()), str(uuid4()), instrument, mode, utc_now().isoformat(),
                                reference.price if reference else None, reference.provider if reference else "",
                                reference.currency if reference else "", notes)
            additions.append((position, lot))
        task_context.raise_if_cancelled()
        self.repo.add_positions(additions)
        return [position for position, _ in additions]

    def refresh(self, instruments, task_context):
        failed = []
        for instrument in {item.key: item for item in instruments}.values():
            task_context.raise_if_cancelled()
            state = self.quotes.refresh(instrument, task_context, force=True, history=True)
            if state.offline and self.quotes.provider.name != MOCK:
                failed.append(instrument.symbol)
        return failed

    def snapshot(self, task_context):
        task_context.raise_if_cancelled()
        positions = self.repo.positions()
        locations = self.api.workspace_locations(self.token, [pos.node_id for pos in positions])
        lots = self.repo.lots()
        by_cik, by_symbol = {}, {}
        rows = []
        for pos in positions:
            if pos.node_id not in locations:
                continue
            inst = pos.instrument
            if inst.cik and inst.cik not in by_cik:
                by_cik[inst.cik] = tuple(self.repo.filings(inst.cik))
            if inst.key not in by_symbol:
                quote, _, failed = self.repo.quote_state(inst.key, self.quotes.provider.name)
                by_symbol[inst.key] = self.quotes.state(quote, failed)
            state = by_symbol[inst.key]
            ledger = lots.get(pos.id, [])
            rows.append(PortfolioRow(pos, locations[pos.node_id], state, position_metrics(pos, ledger, state.quote),
                                     tuple(ledger), by_cik.get(inst.cik, ())))
        return tuple(rows)

    def filing_links(self, instrument, task_context):
        task_context.raise_if_cancelled()
        with self.api.db.project_scope(self.token):
            pairs = [(filing, self.api.sources.get(filing.source_id)) for filing in self.repo.filings(instrument.cik)
                     if filing.source_id]
        return [(filing, source["path"]) for filing, source in pairs if source]

    def starter(self, instrument, task_context):
        existing = self.filing_links(instrument, task_context)
        if existing:
            for filing, path in existing:
                task_context.raise_if_cancelled()
                self.importer.tag_source(instrument.symbol, filing.form, path, self.tag_color)
            return existing, [], False
        return self.importer.run(instrument, task_context, tag_color=self.tag_color)

    def starters(self, instruments, task_context):
        output = []
        for instrument in instruments:
            task_context.raise_if_cancelled()
            try:
                result = self.starter(instrument, task_context)
            except Exception as exc:
                task_context.raise_if_cancelled()
                result = ([], [("", str(exc))], False)
            output.append((instrument, result))
        return output

    def filings(self, instrument, years, forms, task_context):
        return self.importer.run(instrument, task_context, years, forms, self.tag_color)

    def chart(self, row, task_context):
        task_context.raise_if_cancelled()
        provider = row.state.quote.provider if row.state.quote else self.quotes.provider.name
        return self.repo.series(row.position.instrument.key, provider)

    def read_filing(self, accession, task_context):
        task_context.raise_if_cancelled()
        self.repo.mark_read(accession)

    def add_todo(self, row, task_context):
        task_context.raise_if_cancelled()
        symbol = row.position.instrument.symbol
        with self.api.db.project_scope(self.token):
            return self.api.todo.add({
                "title": f"{symbol} Earnings Triage",
                "kind": "stock_research.triage", "tags": [symbol],
                "link": {"ref": f"stock:{row.position.instrument.key}"},
                "steps": ["Review the latest 10-Q and 8-K", "Check debt and dilution", "Update the thesis"],
                "append_new_children": True,
                "children": [
                    {"title": f"Read {symbol} {filing.form} · {filing.filed}", "kind": "stock_research.filing",
                     "tags": [symbol], "link": {"ref": filing.source_id, "source_id": filing.source_id}}
                    for filing in row.filings if filing.source_id and not filing.read
                ],
            })


def make_lot(purchase, paid, shares, fees):
    day = date.fromisoformat(purchase)
    if day > date.today():
        raise ValueError("The purchase date cannot be in the future.")
    shares, paid, fees = decimal(shares), decimal(paid), decimal(fees or "0")
    if shares <= ZERO or paid <= ZERO or fees < ZERO:
        raise ValueError("Shares and purchase price must be positive. Fees must be zero or positive.")
    return Lot("buy", day.isoformat(), shares, paid, fees)
