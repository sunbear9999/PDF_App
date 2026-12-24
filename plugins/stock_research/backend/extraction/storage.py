"""Plugin-local source archives and additive versioned extraction tables."""
from dataclasses import asdict
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import tempfile

PARSER_VERSION = "1.0"
SCHEMA_VERSION = 1
MAX_RAW_BYTES = 24 * 1024 * 1024
TABLES = {
    "stock_extraction_schema": {"id": "INTEGER PRIMARY KEY CHECK(id=1)", "version": "INTEGER NOT NULL"},
    "stock_extraction_runs": {
        "source_id": "TEXT PRIMARY KEY", "document_key": "TEXT NOT NULL", "fingerprint": "TEXT NOT NULL",
        "version": "TEXT NOT NULL", "ticker": "TEXT NOT NULL", "accession_number": "TEXT NOT NULL",
        "archive_name": "TEXT NOT NULL",
    },
    "stock_filing_sections": {
        "document_key": "TEXT NOT NULL", "accession_number": "TEXT NOT NULL", "item_code": "TEXT NOT NULL",
        "payload": "TEXT NOT NULL, PRIMARY KEY(document_key,item_code)",
    },
    "stock_financial_tables": {
        "document_key": "TEXT NOT NULL", "row_key": "TEXT NOT NULL", "payload": "TEXT NOT NULL",
        "version": "TEXT NOT NULL, PRIMARY KEY(document_key,row_key)",
    },
    "stock_xbrl_series": {
        "cik": "TEXT NOT NULL", "fact_key": "TEXT NOT NULL", "accession_number": "TEXT NOT NULL",
        "payload": "TEXT NOT NULL", "version": "TEXT NOT NULL, PRIMARY KEY(cik,fact_key)",
    },
    "stock_exhibits": {
        "accession_number": "TEXT NOT NULL", "filename": "TEXT NOT NULL", "exhibit_code": "TEXT NOT NULL",
        "parent_source_id": "TEXT NOT NULL", "source_id": "TEXT NOT NULL",
        "description": "TEXT NOT NULL, PRIMARY KEY(parent_source_id,filename)",
    },
    "stock_filing_cross_refs": {
        "document_key": "TEXT NOT NULL", "char_start": "INTEGER NOT NULL",
        "payload": "TEXT NOT NULL, PRIMARY KEY(document_key,char_start)",
    },
    "stock_filing_claim_receipts": {
        "document_key": "TEXT NOT NULL", "receipt_id": "TEXT NOT NULL", "accession_number": "TEXT NOT NULL",
        "section": "TEXT NOT NULL", "locator": "TEXT NOT NULL", "quote_hash": "TEXT NOT NULL",
        "payload": "TEXT NOT NULL, PRIMARY KEY(document_key,receipt_id)",
    },
}


def register_tables(db):
    for table, schema in TABLES.items():
        db.register_table(table, schema)


def dumps(value):
    def encode(item):
        if isinstance(item, Decimal):
            return str(item)
        raise TypeError(f"Unsupported extraction value {type(item).__name__}")

    return json.dumps(value, default=encode, ensure_ascii=False, sort_keys=True)


def digest(value):
    return hashlib.sha256(value.encode("utf-8") if isinstance(value, str) else value).hexdigest()


class Archive:
    def __init__(self, root):
        self.root = Path(root)

    def path(self, key, kind, suffix):
        return self.root / kind / (digest(key) + suffix)

    def primary(self, document_key, raw, suffix):
        path = self.path(f"{document_key}:{digest(raw)}", "primary", suffix)
        if not path.is_file():
            self.write(path, raw)
        return path

    def index(self, accession):
        return self.path(accession, "index", ".html")

    def json_path(self, key):
        return self.path(key, "json", ".json")

    def exhibit(self, accession, filename):
        suffix = Path(filename).suffix.lower()
        return self.path(f"{accession}:{filename}", "exhibits", suffix)

    @staticmethod
    def write(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(data)
            except BaseException:
                stream.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def read(path, limit=MAX_RAW_BYTES):
        with open(path, "rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("This filing exceeds the local extraction size limit.")
        return raw


class ExtractionRepository:
    def __init__(self, db, token):
        self.db = db
        self.token = token

    def initialize(self):
        with self.db.transaction(self.token) as cursor:
            cursor.execute("INSERT OR IGNORE INTO plugin_stock_extraction_schema VALUES (1, ?)", (SCHEMA_VERSION,))
            row = cursor.execute("SELECT version FROM plugin_stock_extraction_schema WHERE id=1").fetchone()
            if row[0] != SCHEMA_VERSION:
                raise RuntimeError("The project uses a different stock extraction storage version.")
            cursor.execute("""CREATE INDEX IF NOT EXISTS plugin_stock_extraction_ticker
                ON plugin_stock_extraction_runs(ticker)""")

    def run(self, source_id):
        with self.db.transaction(self.token) as cursor:
            row = cursor.execute("""SELECT fingerprint, version, archive_name
                FROM plugin_stock_extraction_runs WHERE source_id=?""", (source_id,)).fetchone()
        return tuple(row) if row else None

    def save(self, source_id, key, ticker, accession, fingerprint, archive_name, result):
        sections, tables, references, receipts = result
        with self.db.transaction(self.token) as cursor:
            self._replace(cursor, "stock_filing_sections", key, [
                (key, accession, section.code, dumps(asdict(section))) for section in sections
            ], 4)
            self._replace(cursor, "stock_financial_tables", key, [
                (key, f"{row['table']}:{row['row']}:{row['column']}", dumps(row), PARSER_VERSION) for row in tables
            ], 4)
            self._replace(cursor, "stock_filing_cross_refs", key, [
                (key, ref["char_start"], dumps(ref)) for ref in references
            ], 3)
            self._replace(cursor, "stock_filing_claim_receipts", key, [
                (key, row["id"], accession, row["section"], dumps(row["locator"]),
                 digest(row["text"]), dumps(row)) for row in receipts
            ], 7)
            cursor.execute("""INSERT OR REPLACE INTO plugin_stock_extraction_runs
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                           (source_id, key, fingerprint, PARSER_VERSION, ticker, accession, archive_name))

    @staticmethod
    def _replace(cursor, table, key, rows, columns):
        cursor.execute(f"DELETE FROM plugin_{table} WHERE document_key=?", (key,))
        slots = ",".join("?" for _ in range(columns))
        cursor.executemany(f"INSERT INTO plugin_{table} VALUES ({slots})", rows)

    def save_facts(self, cik, facts):
        with self.db.transaction(self.token) as cursor:
            cursor.execute("DELETE FROM plugin_stock_xbrl_series WHERE cik=?", (cik,))
            cursor.executemany("INSERT INTO plugin_stock_xbrl_series VALUES (?, ?, ?, ?, ?)", [
                (cik, digest(dumps([row[key] for key in ("concept", "unit", "period_start", "period_end",
                                                        "accession_number")])),
                 row["accession_number"], dumps(row), PARSER_VERSION) for row in facts
            ])

    def child_source(self, parent_id, filename):
        with self.db.transaction(self.token) as cursor:
            return cursor.execute("""SELECT source_id FROM plugin_stock_exhibits
                WHERE parent_source_id=? AND filename=?""", (parent_id, filename)).fetchone()

    def link_exhibit(self, accession, exhibit, parent_id, source_id):
        with self.db.transaction(self.token) as cursor:
            cursor.execute("INSERT OR REPLACE INTO plugin_stock_exhibits VALUES (?, ?, ?, ?, ?, ?)",
                           (accession, exhibit.filename, exhibit.code, parent_id, source_id, exhibit.description))

    def stock_symbols(self):
        with self.db.transaction(self.token) as cursor:
            return frozenset(row[0] for row in cursor.execute("SELECT DISTINCT symbol FROM plugin_stock_instruments"))
