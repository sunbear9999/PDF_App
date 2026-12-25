"""How each open data source becomes the file Papyrus ships. Used by ``build_data.py``.

A builder reads downloaded files only, keeps the row order fixed and writes no clock time, so
the same downloads give the same bytes. It stops when a column is missing or a file is too small.
"""
from __future__ import annotations

import csv
import datetime
import io
import json
import os
import re
import sqlite3
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Tuple

from core.evaluation.identifiers import KEY_VERSION, name_key, normalize_doi, normalize_issn, split_issns
from core.evaluation.journal_data import SCHEMA_VERSION, TABLES

JOURNAL_TYPES = ("journal", "conference", "book series")
WORD_CLASSES = {"n": "noun", "v": "verb", "a": "adjective", "s": "adjective", "r": "adverb"}


class BuildError(Exception):
    """The data cannot be trusted; nothing was replaced."""


@dataclass(frozen=True)
class Spec:
    file: str
    build: Callable[[List[str], str, dict], int]
    verify: Callable[[str, int], None]


# --- shared -------------------------------------------------------------------------------------

def _create(path: str, kind: str) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.execute("PRAGMA page_size = 4096")
    db.execute("CREATE TABLE dataset_info (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID")
    for statement in TABLES[kind]:
        db.execute(statement)
    return db


def _finish(db: sqlite3.Connection, kind: str, rows: int, source: dict, facts: Dict[str, str], **extra) -> int:
    info = {"dataset": kind, "schema_version": SCHEMA_VERSION, "key_version": KEY_VERSION, "row_count": rows,
            "version": source["version"], "data_date": source["data_date"], "retrieved": source["retrieved"],
            "source_sha256": source["source_sha256"], **facts, **extra}
    db.executemany("INSERT INTO dataset_info VALUES (?, ?)", sorted((key, str(value)) for key, value in info.items()))
    db.commit()
    db.execute("VACUUM")
    db.close()
    return rows


def _read_csv(path: str, needed: Iterable[str]) -> Iterable[dict]:
    csv.field_size_limit(10 ** 8)
    with open(path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [name for name in needed if name not in (reader.fieldnames or ())]
        if missing:
            raise BuildError(f"{os.path.basename(path)} has no column {', '.join(missing)}. The source changed its format.")
        yield from reader


def _verify_sqlite(kind: str, smallest: int, probes: Tuple[Tuple[str, tuple], ...]) -> Callable[[str, int], None]:
    """``probes`` are queries for records that every complete copy holds."""
    def verify(path: str, rows: int) -> None:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BuildError(f"{kind}: the file is damaged")
            info = dict(db.execute("SELECT key, value FROM dataset_info"))
            table = TABLES[kind][0].split()[2]
            count = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            if not (count == rows == int(info["row_count"])) or info["schema_version"] != str(SCHEMA_VERSION):
                raise BuildError(f"{kind}: {count} rows in the file, {rows} expected")
            if count < smallest:
                raise BuildError(f"{kind}: only {count} rows. A complete copy has at least {smallest}.")
            for query, values in probes:
                if db.execute(query, values).fetchone() is None:
                    raise BuildError(f"{kind}: a record that must exist is missing: {values}")
        finally:
            db.close()
    return verify


# --- OpenAlex -----------------------------------------------------------------------------------

def build_openalex(paths: List[str], out: str, source: dict) -> int:
    import duckdb
    wanted = ("id", "issn", "issn_l", "display_name", "alternate_titles", "host_organization_name", "type", "works_count",
              "cited_by_count", "summary_stats", "is_core", "first_publication_year", "last_publication_year")
    lake = duckdb.connect()
    lake.execute("SET memory_limit = '1GB'")
    files = [path for path in paths if path.endswith(".parquet")]
    table = "read_parquet(?, union_by_name = true)"
    columns = {row[0] for row in lake.execute(f"DESCRIBE SELECT * FROM {table}", [files]).fetchall()}
    if set(wanted) - columns:
        raise BuildError(f"OpenAlex has no column {', '.join(sorted(set(wanted) - columns))}. The source changed its format.")
    total = lake.execute(f"SELECT count(*) FROM {table}", [files]).fetchone()[0]
    if total != source["records"]:
        raise BuildError(f"OpenAlex: {total} records in the files, {source['records']} in its manifest")
    rows = lake.execute(
        f"""SELECT replace(id, 'https://openalex.org/S', '')::BIGINT AS number, display_name, issn_l, issn, alternate_titles,
                   host_organization_name, type, works_count, cited_by_count, summary_stats['2yr_mean_citedness'],
                   summary_stats['h_index'], is_core, first_publication_year, last_publication_year
            FROM {table} WHERE type IN {JOURNAL_TYPES} AND display_name IS NOT NULL ORDER BY number""", [files])
    db, publishers, count, without = _create(out, "openalex"), {}, 0, 0
    while batch := rows.fetchmany(5000):
        for number, name, issn_l, issns, others, publisher, kind, *figures in batch:
            numbers = split_issns([issn_l or "", *(issns or [])])
            if not numbers:
                without += 1
                continue
            if publisher and publisher not in publishers:
                publishers[publisher] = len(publishers) + 1
                db.execute("INSERT INTO publisher VALUES (?, ?)", (publishers[publisher], publisher))
            works, cited, mean, h_index, core, first, last = figures
            db.execute("INSERT INTO journal VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (number, name.strip(), normalize_issn(issn_l) or numbers[0], publishers.get(publisher), kind, works, cited,
                        None if mean is None else round(mean, 3), h_index, int(bool(core)), first, last,
                        " ".join(numbers)))
            db.executemany("INSERT INTO journal_issn VALUES (?, ?)", [(value, number) for value in numbers])
            main = name_key(name)
            keys = {key for key in map(name_key, others or []) if len(key) > 3} - {main}
            db.executemany("INSERT INTO journal_name VALUES (?, ?, ?)",
                           [(main, number, 1), *((key, number, 0) for key in sorted(keys))] if main else [])
            count += 1
    return _finish(db, "openalex", count, source, {
        "title": "OpenAlex sources", "publisher": "OpenAlex (OurResearch)", "licence": "CC0-1.0",
        "licence_url": "https://openalex.s3.amazonaws.com/LICENSE.txt", "source_url": "https://openalex.org/"},
        left_out_without_issn=without)


# --- DOAJ ---------------------------------------------------------------------------------------

def build_doaj(paths: List[str], out: str, source: dict) -> int:
    title, address, printed, online = ("Journal title", "URL in DOAJ", "Journal ISSN (print version)",
                                       "Journal EISSN (online version)")
    needed = (title, address, printed, online, "Publisher", "Journal license", "Added on Date")
    db, count, without = _create(out, "doaj"), 0, 0
    for row in sorted(_read_csv(paths[0], needed), key=lambda item: item[address]):
        numbers = split_issns([row[printed], row[online]])
        if not row[title].strip() or not row[address].strip():
            raise BuildError("DOAJ: a row without a title or address")
        count += 1
        without += not numbers
        db.execute("INSERT INTO listed VALUES (?,?,?,?,?,?,?)", (
            count, row[title].strip(), name_key(row[title]), row["Publisher"].strip(), row[address].rsplit("/", 1)[-1],
            row["Journal license"].strip(), row["Added on Date"][:10]))
        db.executemany("INSERT OR IGNORE INTO listed_issn VALUES (?, ?)", [(value, count) for value in numbers])
    return _finish(db, "doaj", count, source, {
        "title": "DOAJ journal list", "publisher": "Directory of Open Access Journals", "licence": "CC0-1.0",
        "licence_url": "https://doaj.org/terms/", "source_url": "https://doaj.org/"}, rows_without_issn=without)


# --- Retraction Watch ---------------------------------------------------------------------------

def _iso_date(text: str) -> str:
    try:
        return datetime.datetime.strptime(text.split(" ")[0], "%m/%d/%Y").date().isoformat()
    except ValueError:
        return ""


def build_retractions(paths: List[str], out: str, source: dict) -> int:
    needed = ("Record ID", "OriginalPaperDOI", "RetractionNature", "RetractionDate", "RetractionDOI", "Reason")
    db, reasons, count, without, natures = _create(out, "retractions"), {}, 0, 0, defaultdict(int)
    for row in sorted(_read_csv(paths[0], needed), key=lambda item: int(item["Record ID"])):
        doi = normalize_doi(row["OriginalPaperDOI"])
        if not doi:
            without += 1
            continue
        reason = "; ".join(part.strip() for part in row["Reason"].split(";") if part.strip())
        if reason not in reasons:
            reasons[reason] = len(reasons) + 1
            db.execute("INSERT INTO reason VALUES (?, ?)", (reasons[reason], reason))
        nature = row["RetractionNature"].strip().lower()
        natures[nature] += 1
        db.execute("INSERT INTO notice VALUES (?,?,?,?,?,?)", (
            int(row["Record ID"]), doi, nature, _iso_date(row["RetractionDate"]), normalize_doi(row["RetractionDOI"]),
            reasons[reason]))
        count += 1
    unknown = set(natures) - {"retraction", "correction", "expression of concern", "reinstatement", ""}
    if unknown:
        raise BuildError(f"Retraction Watch: new kinds of notice, {sorted(unknown)}. Decide how Papyrus shows them first.")
    return _finish(db, "retractions", count, source, {
        "title": "Retraction Watch database", "publisher": "Crossref and Retraction Watch", "licence": "CC0-1.0",
        "licence_url": "https://www.crossref.org/documentation/retrieve-metadata/",
        "source_url": "https://gitlab.com/crossref/retraction-watch-data"}, left_out_without_doi=without)


# --- English dictionary -------------------------------------------------------------------------

def build_dictionary(paths: List[str], out: str, source: dict) -> int:
    del source
    meanings, words = {}, {}
    with zipfile.ZipFile(paths[0]) as archive:
        for name in sorted(archive.namelist()):
            if name.endswith(".json") and "/yaml/" in name:
                with io.TextIOWrapper(archive.open(name), encoding="utf-8") as handle:
                    content = json.load(handle)
                if os.path.basename(name).startswith("entries-"):
                    words.update(content)
                elif not os.path.basename(name).startswith("frames"):
                    meanings.update(content)
    entries = []
    for word in sorted(words):
        for letter, details in sorted(words[word].items()):
            texts = []
            for sense in details.get("sense", ()):
                meaning = meanings.get(sense["synset"])
                if meaning is None:
                    raise BuildError(f"Open English WordNet: the meaning {sense['synset']} of {word!r} is missing")
                same = [member for member in meaning.get("members", ()) if member != word]
                texts.append("; ".join(meaning["definition"]) + (f" (also: {', '.join(same[:6])})" if same else ""))
            kind = WORD_CLASSES.get(re.sub(r"-?\d+$", "", letter), "")
            if texts:
                entries.append({"word": word, "pos": kind, "definitions": [f"({kind}) {text}" if kind else text for text in texts]})
    with open(out, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("[\n" + ",\n".join(json.dumps(entry, ensure_ascii=False) for entry in entries) + "\n]\n")
    return len(entries)


def verify_dictionary(path: str, rows: int) -> None:
    with open(path, encoding="utf-8") as handle:
        entries = json.load(handle)
    words = {entry["word"] for entry in entries if entry["definitions"]}
    if len(entries) != rows or rows < 100_000 or not {"computer", "argument", "research", "internet"} <= {w.lower() for w in words}:
        raise BuildError(f"English dictionary: {len(entries)} entries, or everyday words are missing")


SPECS: Dict[str, Spec] = {
    "openalex": Spec("journal_data/openalex_journals.sqlite", build_openalex, _verify_sqlite("openalex", 150_000, (
        ("SELECT 1 FROM journal_issn JOIN journal ON id = journal_id WHERE issn = ? AND name = ?", ("00280836", "Nature")),
        ("SELECT 1 FROM journal_issn JOIN journal ON id = journal_id WHERE issn = ? AND name = ?", ("00368075", "Science")),
        ("SELECT 1 FROM journal WHERE is_core = ? AND mean_citedness > 0", (1,))))),
    "doaj": Spec("journal_data/doaj_journals.sqlite", build_doaj, _verify_sqlite("doaj", 18_000, (
        ("SELECT 1 FROM listed_issn WHERE issn = ?", ("19326203",)),))),
    "retractions": Spec("journal_data/retraction_watch.sqlite", build_retractions, _verify_sqlite("retractions", 60_000, (
        ("SELECT 1 FROM notice WHERE doi = ? AND nature = ?", ("10.1016/s0140-6736(97)11096-0", "retraction")),
        ("SELECT 1 FROM notice WHERE nature = ?", ("reinstatement",)),
        ("SELECT 1 FROM notice WHERE nature = ?", ("expression of concern",))))),
    "dictionary": Spec("dictionary/english.json", build_dictionary, verify_dictionary),
}
