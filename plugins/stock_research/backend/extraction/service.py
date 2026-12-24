"""Scoped filing pipeline. Reparse reads only local sources and archived bytes."""
from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
from threading import Lock

from .edgar_exhibits import ACCESSION, directory, import_exhibits, parse_index
from .filing_sections import TextBlock, html_blocks, plain_blocks, position_blocks, sections_for
from .filing_signals import extract_signals
from .footnote_refs import resolve_references
from .projection import EXCERPT, SIGNAL, TYPES, make_excerpts, signal_artifacts
from .storage import Archive, ExtractionRepository, PARSER_VERSION, digest, dumps
from .xbrl_tables import company_facts, html_tables

HTML = {".htm", ".html", ".xhtml"}
TEXT = {".txt", ".md"}
SUPPORTED = HTML | TEXT | {".pdf", ".docx", ".epub", ".rtf"}
FACT_TTL = timedelta(days=1)


def source_identity(source, tags, symbols):
    if not source or source.get("state", {}).get("is_removed"):
        return None
    metadata = source.get("metadata") or {}
    provenance = metadata.get("archive_provenance") or {}
    sec = provenance.get("provider") == "sec_edgar"
    tickers = {tag[7:].upper() for tag in tags if tag.lower().startswith("ticker:") and tag[7:]}
    tickers.update(tag.upper() for tag in tags if tag.upper() in symbols)
    if not sec and not tickers:
        return None
    ticker = str(metadata.get("ticker") or "") if sec else ""
    ticker = ticker or ", ".join(sorted(tickers))
    accession = str(metadata.get("accession_number") or provenance.get("provider_record_id") or "")
    accession = accession.split(":", 1)[0] if sec else ""
    accession = accession if ACCESSION.fullmatch(accession) else ""
    # Source IDs keep tagged documents and distinct exhibits from overwriting each other.
    key = accession if accession and not metadata.get("exhibit_code") else source["id"]
    title = str(metadata.get("display_title") or source.get("title") or "")
    form = str(metadata.get("form_type") or "")
    if not form:
        import re
        match = re.search(r"\b(?:10-[KQ]|8-K|DEF 14A)(?:/A)?\b", title, re.I)
        form = match[0].upper() if match else ""
    return ticker, accession, key, form


class FilingExtraction:
    def __init__(self, api, token, edgar):
        self.api = api
        self.repo = ExtractionRepository(api.db, token)
        self.edgar = edgar
        self.archive = Archive(api.storage.cache_dir("sec_extraction"))
        self._lock = Lock()

    def eligible(self, source_id):
        return self._identity(self.api.sources.get(source_id)) is not None

    def _identity(self, source):
        if not source:
            return None
        provenance = (source.get("metadata") or {}).get("archive_provenance") or {}
        if provenance.get("provider") == "sec_edgar" and (source.get("metadata") or {}).get("ticker"):
            return source_identity(source, (), ())
        tags = self.api.tags.get_for_doc(source["path"])
        symbols = self.repo.stock_symbols() if tags else ()
        return source_identity(source, [tag["name"] for tag in tags], symbols)

    def reparse(self, source_id, *, task_context, force=True, fallback_ticker="", fallback_form=""):
        with self._lock:
            return self._reparse(source_id, task_context, force, fallback_ticker, fallback_form)

    def _reparse(self, source_id, context, force, fallback_ticker, fallback_form):
        context.raise_if_cancelled()
        with self.api.db.project_scope(self.repo.token):
            source = self.api.sources.get(source_id)
            identity = self._identity(source)
            if identity is None:
                return {"source_id": source_id, "status": "skipped"}
        ticker, accession, key, form = identity
        ticker, form = ticker or fallback_ticker, form or fallback_form
        path = Path(source["path"])
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED:
            return {"source_id": source_id, "status": "unsupported"}
        stat = path.stat() if path.is_file() else None
        file_revision = (stat.st_size, stat.st_mtime_ns) if stat else None
        blocks = self.api.intelligence.get_all_artifacts(source_id, {"artifact_type": "block", "status": "complete"})
        if file_revision is not None and source["metadata"].get("document_parser") and suffix in HTML:
            blocks = _parsed_blocks(self.api.extraction.refresh_blocks(source_id))
        raw, archive_name = self._raw_source(path, suffix, key, source_id)
        if raw is None and not blocks:
            return {"source_id": source_id, "status": "pending_text"}
        fingerprint = _fingerprint(raw, blocks, ticker, form, key)
        prior = self.repo.run(source_id)
        if not force and prior and prior[:2] == (fingerprint, PARSER_VERSION):
            return {"source_id": source_id, "status": "current"}
        parsed = parse_source(raw, suffix, blocks, form, context)
        if not parsed[0]:
            return {"source_id": source_id, "status": "pending_text"}
        return self._publish(source, key, ticker, accession, fingerprint, archive_name, parsed, blocks,
                             context, file_revision)

    def _raw_source(self, path, suffix, key, source_id):
        if suffix not in HTML | TEXT:
            return None, ""
        if path.is_file():
            raw = self.archive.read(path)
            cached = self.archive.primary(key, raw, suffix)
        else:
            prior = self.repo.run(source_id)
            name = prior[2] if prior else ""
            cached = self.archive.root / "primary" / Path(name).name
            if not name or not cached.is_file():
                raise ValueError("The filing source and its archived copy are unavailable.")
            raw = self.archive.read(cached)
        return raw, cached.name

    def _publish(self, source, key, ticker, accession, fingerprint, archive_name, parsed, canonical, context,
                 file_revision):
        blocks, sections, tables, references, signals = parsed
        excerpts, anchors = make_excerpts(source, accession, ticker, blocks, sections, signals, canonical)
        _attach_notes(sections, blocks, anchors, tables, references)
        note_targets = {}
        for ref in references:
            if ref["target_anchor"]:
                note_targets.setdefault(ref["block_start"], []).append(ref["target_anchor"])
        for signal in signals:
            if signal["block_start"] in note_targets:
                signal["note_anchors"] = note_targets[signal["block_start"]]
        facts = list(signal_artifacts(source, accession, signals, anchors, sections, lambda row: json.loads(dumps(row))))
        artifacts = [*excerpts, *(artifact for artifact, _ in facts)]
        receipts = [receipt for _, receipt in facts]
        context.raise_if_cancelled()
        with self.api.intelligence.source_publication(self.repo.token, source["id"], source["path"],
                                                      file_revision=file_revision):
            old = set()
            for kind in TYPES:
                old.update(row["artifact_id"] for row in self.api.intelligence.get_all_artifacts(
                    source["id"], {"artifact_type": kind, "status": "complete"}))
            for index in range(0, len(artifacts), 200):
                context.raise_if_cancelled()
                group = artifacts[index:index + 200]
                self.api.intelligence.upsert_artifacts(group)
                old.difference_update(item.artifact_id for item in group)
            if old:
                self.api.intelligence.retire_artifacts(list(old))
            self.repo.save(source["id"], key, ticker, accession, fingerprint, archive_name,
                           (sections, tables, references, receipts))
        return {"source_id": source["id"], "status": "parsed", "sections": len(sections),
                "signals": len(receipts), "tables": tables, "accession_number": accession}

    def backfill(self, source_ids, *, task_context, force=True):
        for source_id in dict.fromkeys(source_ids):
            task_context.raise_if_cancelled()
            yield self.reparse(source_id, task_context=task_context, force=force)

    def archived_tables(self, source_id):
        with self.api.db.transaction(self.repo.token) as cursor:
            rows = cursor.execute("""SELECT t.payload FROM plugin_stock_financial_tables t
                JOIN plugin_stock_extraction_runs r USING(document_key) WHERE r.source_id=?
                ORDER BY t.rowid""", (source_id,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def claim_receipts(self, source_id, section=None):
        """Read source-derived claims with their exact receipt and resolved note anchors."""
        with self.api.db.transaction(self.repo.token) as cursor:
            rows = cursor.execute("""SELECT c.payload FROM plugin_stock_filing_claim_receipts c
                JOIN plugin_stock_extraction_runs r USING(document_key) WHERE r.source_id=?
                AND (? IS NULL OR c.section=?) ORDER BY c.rowid""",
                                  (source_id, section, section)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def edgar_exhibits(self, source_id, filing, *, task_context, fetch=False):
        if filing.form.removesuffix("/A") != "8-K":
            return [], []
        with self.api.db.project_scope(self.repo.token):
            source = self.api.sources.get(source_id)
            if not source or self._identity(source) is None:
                return [], []
        path = self.archive.index(filing.accession)
        if not path.is_file():
            if not fetch:
                return [], []
            root = directory(filing.cik, filing.accession)
            self.edgar.download_url(root + filing.accession + "-index.htm", path, task_context)
        exhibits = parse_index(self.archive.read(path))
        selected = [item for item in exhibits if fetch or self.archive.exhibit(filing.accession, item.filename).is_file()]
        return import_exhibits(self, source, filing, selected, task_context)

    def facts(self, cik, *, task_context, fetch=False):
        path = self.archive.json_path(f"companyfacts:{cik}")
        now = datetime.now(timezone.utc)
        expired = not path.is_file() or now - datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) >= FACT_TTL
        if fetch and expired:
            try:
                response = self.edgar.facts_bytes(cik, task_context)
                parsed = company_facts(json.loads(response, parse_float=Decimal))
                self.archive.write(path, response)
            except Exception:
                task_context.raise_if_cancelled()
                if not path.is_file():
                    raise
            else:
                self.repo.save_facts(cik, parsed)
                return parsed
        if not path.is_file():
            return []
        parsed = company_facts(json.loads(self.archive.read(path), parse_float=Decimal))
        self.repo.save_facts(cik, parsed)
        return parsed


def _parsed_blocks(blocks):
    return [{"artifact_id": "", "exact_text": b.exact_text, "metadata": b.structure,
             "locator": {"block_id": b.block_id, "page": b.page_num}} for b in blocks]


def _fingerprint(raw, blocks, ticker, form, key):
    inputs = [[b.get("artifact_id"), b.get("exact_text"), b.get("locator")] for b in blocks]
    return digest(dumps([digest(raw) if raw is not None else None, inputs, ticker, form, key, PARSER_VERSION]))


def parse_source(raw, suffix, canonical, form, context):
    soup, lines = None, None
    if raw is not None:
        text = raw.decode("utf-8-sig", errors="replace")
        if suffix in HTML:
            soup, blocks, lines = html_blocks(text)
        else:
            blocks = plain_blocks(text)
    else:
        blocks = position_blocks([TextBlock(clean(row["exact_text"]), i, i + 1,
                                           page=(row.get("locator") or {}).get("page"),
                                           block_id=(row.get("locator") or {}).get("block_id", ""))
                                  for i, row in enumerate(canonical) if row.get("exact_text")])
    context.raise_if_cancelled()
    sections = sections_for(blocks, form, len(text) if raw is not None else None)
    tables = list(html_tables(soup, sections, lines)) if soup is not None else []
    context.raise_if_cancelled()
    return blocks, sections, tables, list(resolve_references(blocks, sections)), list(extract_signals(blocks, sections))


def _attach_notes(sections, blocks, anchors, tables, references):
    notes = {section.code: anchors[section.start] for section in sections if section.kind == "note"}
    for ref in references:
        ref["target_anchor"] = notes.get(ref["target"])
    offsets = [block.raw_start for block in blocks]
    for row in tables:
        row["note_anchors"] = [notes[code] for code in row["note_refs"] if code in notes]
        index = bisect_left(offsets, row["raw_start"])
        if index < len(blocks):
            row["row_anchor"] = anchors[blocks[index].start]
