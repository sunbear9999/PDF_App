"""SEC ticker discovery, filings and paced project source import."""

import json
import re
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from threading import Lock
from urllib.parse import quote

from .models import Filing, Instrument

TICKERS_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
DATA = "https://data.sec.gov"
ARCHIVES = "https://www.sec.gov/Archives/edgar/data"
STARTER = {"10-K": 1, "10-Q": 3, "8-K": 4, "DEF 14A": 1}
MAX_BACKFILL = 150
ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")
ARCHIVE_FILE = re.compile(r"CIK\d{10}-submissions-\d+\.json")
SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9.\-]{0,19}")


class Edgar:
    def __init__(self, network, user_agent):
        self.network = network
        self.user_agent = user_agent.strip()
        self.archive = None
        self._tickers = None
        self._lock = Lock()

    def _headers(self):
        if not re.search(r"\S+@\S+\.\S+", self.user_agent):
            raise ValueError("Set a descriptive SEC User-Agent containing a contact email in Plugin Manager.")
        return {"User-Agent": self.user_agent}

    def _json(self, url, context):
        response = self.network.get_bytes(url, headers=self._headers(), timeout=15, task_context=context)
        data = json.loads(response.content, parse_float=Decimal)
        if self.archive:
            self.archive.write(self.archive.json_path(url), response.content)
        return data

    def lookup(self, symbol, context):
        with self._lock:
            if self._tickers is None:
                data = self._json(TICKERS_URL, context)
                fields = data["fields"]
                self._tickers = [dict(zip(fields, row)) for row in data["data"]]
        return [Instrument(symbol, entry["name"], normalize_exchange(entry.get("exchange") or ""),
                           f"{int(entry['cik']):010d}", "USD")
                for entry in self._tickers if entry.get("ticker", "").upper() == symbol]

    def discover(self, instrument, context, years=None, forms=()):
        cik = instrument.cik
        if not re.fullmatch(r"\d{10}", cik):
            raise ValueError("Confirm an SEC-listed issuer with a CIK before importing filings.")
        submissions = self._json(f"{DATA}/submissions/CIK{cik}.json", context)["filings"]
        filings = parse_filings(instrument, submissions["recent"])
        if years is None:
            return starter_set(filings)
        lo, hi = years
        for archive in submissions.get("files", ()):
            context.raise_if_cancelled()
            name = archive.get("name", "")
            if (ARCHIVE_FILE.fullmatch(name) and archive.get("filingFrom", "")[:4] <= str(hi)
                    and archive.get("filingTo", "9999")[:4] >= str(lo)):
                filings.extend(parse_filings(instrument, self._json(f"{DATA}/submissions/{name}", context)))
        return backfill_set(filings, lo, hi, forms)

    def download(self, filing, path, context):
        return self.download_url(filing.url, path, context)

    def download_url(self, url, path, context, *, max_bytes=24 * 1024 * 1024):
        return self.network.download(url, str(path), headers=self._headers(),
                                     max_bytes=max_bytes, timeout=20, task_context=context)

    def facts(self, cik, context):
        return json.loads(self.facts_bytes(cik, context), parse_float=Decimal)

    def facts_bytes(self, cik, context):
        if not re.fullmatch(r"\d{10}", cik):
            raise ValueError("This instrument has no confirmed SEC CIK.")
        url = f"{DATA}/api/xbrl/companyfacts/CIK{cik}.json"
        return self.network.get_bytes(url, headers=self._headers(), timeout=15, task_context=context).content


def normalize_exchange(exchange):
    return exchange.strip().upper()


def parse_filings(instrument, rows):
    filings = []
    for accession, form, filed, reported, document in zip(
        rows.get("accessionNumber", ()), rows.get("form", ()), rows.get("filingDate", ()),
        rows.get("reportDate", ()), rows.get("primaryDocument", ()),
    ):
        if not ACCESSION.fullmatch(accession) or not document or "/" in document or "\\" in document:
            continue
        if Path(document).suffix.lower() not in {".htm", ".html", ".txt", ".pdf"}:
            continue
        try:
            date.fromisoformat(filed)
        except ValueError:
            continue
        url = f"{ARCHIVES}/{int(instrument.cik)}/{accession.replace('-', '')}/{quote(document, safe='')}"
        filings.append(Filing(accession, instrument.symbol, instrument.cik, form, filed, reported, url))
    return filings


def unique_recent(filings):
    unique = {filing.accession: filing for filing in filings}
    return sorted(unique.values(), key=lambda filing: (filing.filed, filing.accession), reverse=True)


def starter_set(filings):
    remaining = STARTER.copy()
    selected = []
    for filing in unique_recent(filings):
        if remaining.get(filing.form, 0):
            selected.append(filing)
            remaining[filing.form] -= 1
    return selected


def backfill_set(filings, lo, hi, forms):
    return [filing for filing in unique_recent(filings)
            if lo <= int(filing.filed[:4]) <= hi and (not forms or filing.form in forms)]


class FilingImporter:
    def __init__(self, api, repository, edgar):
        self.api = api
        self.repo = repository
        self.edgar = edgar
        self._lock = Lock()

    def run(self, instrument, context, years=None, forms=(), tag_color=None):
        with self._lock:
            return self._run(instrument, context, years, forms, tag_color)

    def _run(self, instrument, context, years, forms, tag_color):
        context.raise_if_cancelled()
        filings = self.edgar.discover(instrument, context, years, forms)
        self.repo.remember_filings(filings)
        existing = {filing.accession: filing for filing in self.repo.filings(instrument.cik)}
        imported, failures = [], []
        new_requests = 0
        capped = False
        for index, item in enumerate(filings):
            context.raise_if_cancelled()
            context.report(index, len(filings), f"Importing {item.form} filed {item.filed}")
            current = existing[item.accession]
            try:
                with self.api.db.project_scope(self.repo.token):
                    source = self.api.sources.get(current.source_id) if current.source_id else None
                if source is None:
                    if new_requests >= MAX_BACKFILL:
                        capped = True
                        break
                    new_requests += 1
                    result = self._import(item, context)
                    source_id, path = result.source_id, result.path
                else:
                    source_id, path = current.source_id, source["path"]
                self._publish(item, source_id, path, tag_color)
                imported.append((replace(current, source_id=source_id), path))
            except Exception as exc:
                context.raise_if_cancelled()
                failures.append((item.accession, str(exc)))
        return imported, failures, capped

    def _import(self, filing, context):
        suffix = Path(filing.url).suffix
        path = Path(self.api.storage.temp_path(suffix=suffix))
        try:
            self.edgar.download(filing, path, context)
            metadata = {"filing_date": filing.filed, "report_date": filing.reported, "cik": filing.cik,
                        "ticker": filing.symbol, "accession_number": filing.accession, "form_type": filing.form}
            if suffix.lower() in {".htm", ".html"}:
                from .backend.extraction.source_parser import PARSER
                metadata["document_parser"] = PARSER
            return self.api.sources.import_file({
                "local_path": str(path),
                "title": f"{filing.symbol} {filing.form} · {filing.filed}",
                "preferred_filename": f"{filing.symbol}-{filing.accession}{suffix}",
                "metadata": metadata,
                "provenance": {"provider": "sec_edgar", "provider_id": "sec_edgar",
                               "provider_record_id": filing.accession, "url": filing.url},
                "dedupe_by_provenance": True,
            }, context, project_token=self.repo.token)
        finally:
            path.unlink(missing_ok=True)

    def _publish(self, filing, source_id, path, tag_color):
        self.tag_source(filing.symbol, filing.form, path, tag_color)
        self.repo.set_imported(filing.accession, source_id)

    def tag_source(self, ticker, form, path, tag_color):
        with self.api.db.project_scope(self.repo.token):
            for label in (ticker, form):
                options = {"color": tag_color} if tag_color else {}
                tag_id = self.api.tags.ensure_tag(label, **options)
                if tag_id is not None:
                    self.api.tags.assign_to_doc(path, tag_id)
