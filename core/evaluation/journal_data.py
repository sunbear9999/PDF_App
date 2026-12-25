"""Look up journals and paper notices in the bundled open data. Everything here works offline.

Three separate files, each replaceable without a new Papyrus version: OpenAlex (which journal is
this, and its citation figures), DOAJ (is it on that list) and Retraction Watch (notices about a
paper). A file in the user's ``journal_data`` folder is used when it is valid and newer than the
bundled one. An answer always says whether it is a finding, "nothing found", or "could not look".
"""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote

from core.evaluation.identifiers import KEY_VERSION, name_key, normalize_doi, normalize_issn

SCHEMA_VERSION = 1
FOLDER = "journal_data"
FILES = {"openalex": "openalex_journals.sqlite", "doaj": "doaj_journals.sqlite", "retractions": "retraction_watch.sqlite"}
NAMES = {"openalex": "OpenAlex", "doaj": "DOAJ", "retractions": "Retraction Watch"}
OLD_AFTER_DAYS = {"openalex": 730, "doaj": 365, "retractions": 180}
MAX_CANDIDATES = 8

# The first table of each file is the one whose rows are counted.
TABLES: Dict[str, Tuple[str, ...]] = {
    "openalex": (
        "CREATE TABLE journal (id INTEGER PRIMARY KEY, name TEXT NOT NULL, issn_l TEXT NOT NULL, publisher_id INTEGER, "
        "kind TEXT, works INTEGER, cited_by INTEGER, mean_citedness REAL, h_index INTEGER, is_core INTEGER, "
        "first_year INTEGER, last_year INTEGER, issns TEXT NOT NULL)",
        "CREATE TABLE publisher (id INTEGER PRIMARY KEY, name TEXT NOT NULL)",
        "CREATE TABLE journal_issn (issn TEXT, journal_id INTEGER, PRIMARY KEY (issn, journal_id)) WITHOUT ROWID",
        "CREATE TABLE journal_name (key TEXT, journal_id INTEGER, is_main INTEGER, PRIMARY KEY (key, journal_id)) WITHOUT ROWID"),
    "doaj": (
        "CREATE TABLE listed (id INTEGER PRIMARY KEY, title TEXT NOT NULL, key TEXT NOT NULL, publisher TEXT, address TEXT, "
        "licence TEXT, added TEXT)",
        "CREATE TABLE listed_issn (issn TEXT, listed_id INTEGER, PRIMARY KEY (issn, listed_id)) WITHOUT ROWID",
        "CREATE INDEX listed_key ON listed (key)"),
    "retractions": (
        "CREATE TABLE notice (record_id INTEGER PRIMARY KEY, doi TEXT NOT NULL, nature TEXT NOT NULL, date TEXT, "
        "notice_doi TEXT, reason_id INTEGER)",
        "CREATE TABLE reason (id INTEGER PRIMARY KEY, text TEXT NOT NULL)",
        "CREATE INDEX notice_doi_key ON notice (doi)"),
}

FOUND, NOT_FOUND, AMBIGUOUS, NO_INPUT, UNAVAILABLE = "found", "not_found", "ambiguous", "missing_metadata", "unavailable"


@dataclass(frozen=True)
class Journal:
    id: int
    name: str
    issn_l: str
    publisher: str
    kind: str
    works: int
    cited_by: int
    mean_citedness: Optional[float]
    h_index: Optional[int]
    is_core: bool
    first_year: Optional[int]
    last_year: Optional[int]
    issns: Tuple[str, ...] = ()


@dataclass(frozen=True)
class Notice:
    nature: str                 # retraction, reinstatement, correction, expression of concern, or empty
    date: str
    notice_doi: str
    reason: str
    record_id: int


@dataclass
class Lookup:
    status: str
    matched_by: str = ""        # "issn" or "name"
    items: list = field(default_factory=list)

    @property
    def item(self):
        return self.items[0] if self.status == FOUND and self.items else None


class DataUnavailable(Exception):
    """The file is missing, damaged, empty or made for another version."""


def open_read_only(path: str) -> sqlite3.Connection:
    """Never creates or locks the file, which may sit in a protected program folder."""
    plain = os.path.abspath(path).replace("\\", "/")
    address = "file:" + ("" if plain.startswith("/") else "/") + ("//" if plain.startswith("//") else "") + quote(plain, safe="/:")
    return sqlite3.connect(address + "?mode=ro&immutable=1", uri=True)


def read_info(path: str, kind: str) -> Dict[str, str]:
    """The facts a file states about itself. Raises ``DataUnavailable`` when it cannot be used."""
    if not os.path.isfile(path):
        raise DataUnavailable("the file is missing")
    try:
        with closing(open_read_only(path)) as db:
            info = dict(db.execute("SELECT key, value FROM dataset_info"))
            table = TABLES[kind][0].split()[2]
            filled = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    except sqlite3.Error as exc:
        raise DataUnavailable("the file is damaged") from exc
    if info.get("dataset") != kind:
        raise DataUnavailable("the file holds something else")
    if info.get("schema_version") != str(SCHEMA_VERSION) or info.get("key_version") != str(KEY_VERSION):
        raise DataUnavailable("the file was made for another Papyrus version")
    if not filled or str(filled) != info.get("row_count"):
        raise DataUnavailable("the file is incomplete")
    return info


class JournalData:
    """``folders`` in order of preference on equal dates; safe to use from any thread."""

    def __init__(self, *folders: str) -> None:
        self.folders = [folder for folder in folders if folder]
        self._lock = threading.Lock()
        self._chosen: Dict[str, Tuple[str, Dict[str, str]]] = {}
        self.problems: Dict[str, str] = {}

    # --- files ------------------------------------------------------------------------------

    def _choose(self, kind: str) -> Tuple[str, Dict[str, str]]:
        with self._lock:
            if kind in self._chosen and os.path.isfile(self._chosen[kind][0]):
                return self._chosen[kind]
            usable, problem = [], "the file is missing"
            for folder in self.folders:
                path = os.path.join(folder, FILES[kind])
                try:
                    usable.append((path, read_info(path, kind)))
                except DataUnavailable as exc:
                    if os.path.exists(path):
                        problem = str(exc)
                        print(f"[JournalData] {FILES[kind]} was not used: {exc}")
            if not usable:
                self.problems[kind] = problem
                raise DataUnavailable(problem)
            self.problems.pop(kind, None)
            self._chosen[kind] = max(usable, key=lambda found: found[1].get("data_date", ""))
            return self._chosen[kind]

    def info(self, kind: str) -> Dict[str, str]:
        """What the file in use says about itself; empty when none can be used."""
        try:
            return self._choose(kind)[1]
        except DataUnavailable:
            return {}

    def versions(self) -> Dict[str, str]:
        return {kind: self.info(kind).get("data_date", "") for kind in FILES}

    def label(self, kind: str) -> str:
        day = self.info(kind).get("data_date")
        return f"{NAMES[kind]}, data of {day}" if day else f"{NAMES[kind]} (not available)"

    def is_old(self, kind: str, today: Optional[date] = None) -> bool:
        try:
            made = date.fromisoformat(self.info(kind).get("data_date", ""))
        except ValueError:
            return False
        return ((today or date.today()) - made).days > OLD_AFTER_DAYS[kind]

    def _ask(self, kind: str, query: str, values: tuple = ()) -> list:
        path, _info = self._choose(kind)
        try:
            with closing(open_read_only(path)) as db:
                return db.execute(query, values).fetchall()
        except sqlite3.Error as exc:
            self._chosen.pop(kind, None)
            raise DataUnavailable("the file is damaged") from exc

    # --- journals ---------------------------------------------------------------------------

    def find_journal(self, name: str = "", issns: Tuple[str, ...] | List[str] = ()) -> Lookup:
        """By ISSN first, then by the whole name. Several candidates are reported, never guessed."""
        numbers = [number for number in map(normalize_issn, issns) if number]
        key = name_key(name)
        if not numbers and not key:
            return Lookup(NO_INPUT)
        try:
            for number_set, how in ((numbers, "issn"), (key, "name")):
                if not number_set:
                    continue
                ids = self._ids_by_issn(numbers) if how == "issn" else self._ids_by_name(key)
                if ids:
                    journals = [self._journal(identifier) for identifier in ids[:MAX_CANDIDATES]]
                    if how == "issn" and len(journals) > 1:         # the name may settle a reused number
                        journals = [found for found in journals if name_key(found.name) == key] or journals
                    return Lookup(FOUND if len(journals) == 1 else AMBIGUOUS, how, journals)
        except DataUnavailable:
            return Lookup(UNAVAILABLE)
        return Lookup(NOT_FOUND)

    def _ids_by_issn(self, numbers: List[str]) -> List[int]:
        marks = ",".join("?" * len(numbers))
        rows = self._ask("openalex", f"SELECT DISTINCT journal_id FROM journal_issn JOIN journal ON id = journal_id "
                                     f"WHERE issn IN ({marks}) ORDER BY works DESC, id", tuple(numbers))
        return [row[0] for row in rows]

    def _ids_by_name(self, key: str) -> List[int]:
        rows = self._ask("openalex", "SELECT journal_id, is_main FROM journal_name JOIN journal ON id = journal_id "
                                     "WHERE key = ? ORDER BY works DESC, id", (key,))
        main = [row[0] for row in rows if row[1]]
        return main or [row[0] for row in rows]         # another title counts only when no journal has it as its name

    def _journal(self, identifier: int) -> Journal:
        row = self._ask("openalex", "SELECT j.id, j.name, issn_l, coalesce(p.name, ''), kind, works, cited_by, mean_citedness, "
                                    "h_index, is_core, first_year, last_year, issns FROM journal j LEFT JOIN publisher p "
                                    "ON p.id = publisher_id WHERE j.id = ?", (identifier,))[0]
        return Journal(*row[:9], bool(row[9]), *row[10:12], tuple(row[12].split()))

    def find_in_doaj(self, name: str = "", issns: Tuple[str, ...] | List[str] = ()) -> Lookup:
        """Items are ``{"title", "publisher", "address", "licence", "added"}``."""
        numbers = [number for number in map(normalize_issn, issns) if number]
        key = name_key(name)
        if not numbers and not key:
            return Lookup(NO_INPUT)
        columns = "SELECT DISTINCT title, publisher, address, licence, added FROM listed"
        try:
            rows, how = [], "issn"
            if numbers:
                rows = self._ask("doaj", f"{columns} JOIN listed_issn ON listed_id = id WHERE issn IN "
                                         f"({','.join('?' * len(numbers))}) ORDER BY id", tuple(numbers))
            else:                       # with an ISSN, a namesake on the list is another journal
                rows, how = self._ask("doaj", f"{columns} WHERE key = ? ORDER BY id", (key,)), "name"
        except DataUnavailable:
            return Lookup(UNAVAILABLE)
        items = [dict(zip(("title", "publisher", "address", "licence", "added"), row)) for row in rows[:MAX_CANDIDATES]]
        ambiguous = how == "name" and len(items) > 1
        return Lookup(AMBIGUOUS if ambiguous else FOUND if items else NOT_FOUND, how if items else "", items)

    # --- notices about papers ---------------------------------------------------------------

    def notices(self, doi: str) -> Lookup:
        """Every notice recorded for a paper, oldest first."""
        key = normalize_doi(doi)
        if not key:
            return Lookup(NO_INPUT)
        try:
            rows = self._ask("retractions", "SELECT nature, date, notice_doi, text, record_id FROM notice LEFT JOIN reason "
                                            "ON id = reason_id WHERE doi = ? ORDER BY date, record_id", (key,))
        except DataUnavailable:
            return Lookup(UNAVAILABLE)
        return Lookup(FOUND if rows else NOT_FOUND, "doi" if rows else "", [Notice(*row) for row in rows])


RETRACTED, REINSTATED, UNCLEAR, NOTED, CLEAR = "retracted", "reinstated", "unclear", "noted", "clear"


def paper_status(notices: List[Notice]) -> str:
    """What holds now. A reinstatement undoes a retraction only when it is known to be the later one."""
    retractions = [notice for notice in notices if notice.nature == "retraction"]
    reinstatements = [notice for notice in notices if notice.nature == "reinstatement"]
    if not retractions and not reinstatements:
        return NOTED if notices else CLEAR
    if not retractions:
        return REINSTATED
    if not reinstatements:
        return RETRACTED
    last_out, last_back = max(notice.date for notice in retractions), max(notice.date for notice in reinstatements)
    if not all((last_out, last_back)) or last_out == last_back:
        return UNCLEAR
    return REINSTATED if last_back > last_out else RETRACTED
