"""Versioned stock storage on Papyrus's single project connection."""

from datetime import datetime, timedelta

from .models import Filing, Instrument, Lot, Position, Quote, decimal, utc_now

SCHEMA_VERSION = 1
TABLES = {
    "stock_schema": {"id": "INTEGER PRIMARY KEY CHECK (id = 1)", "version": "INTEGER NOT NULL"},
    "stock_instruments": {
        "ticker": "TEXT PRIMARY KEY", "symbol": "TEXT NOT NULL", "company_name": "TEXT NOT NULL",
        "exchange": "TEXT NOT NULL", "cik": "TEXT NOT NULL", "currency": "TEXT NOT NULL",
        "updated_at": "TEXT NOT NULL",
    },
    "stock_positions": {
        "id": "TEXT PRIMARY KEY", "node_id": "TEXT NOT NULL UNIQUE", "ticker": "TEXT NOT NULL",
        "mode": "TEXT NOT NULL CHECK (mode IN ('holding', 'watching'))", "added_at": "TEXT NOT NULL",
        "added_price": "TEXT", "added_provider": "TEXT NOT NULL", "added_currency": "TEXT NOT NULL",
        "notes": "TEXT NOT NULL",
    },
    "stock_lots": {
        "id": "TEXT PRIMARY KEY", "position_id": "TEXT NOT NULL",
        "tx_type": "TEXT NOT NULL CHECK (tx_type IN ('buy', 'sell', 'dividend'))", "tx_date": "TEXT NOT NULL",
        "shares": "TEXT NOT NULL", "price_per_share": "TEXT NOT NULL", "fees": "TEXT NOT NULL",
        "external_id": "TEXT UNIQUE",
    },
    "quote_observations": {
        "id": "TEXT PRIMARY KEY", "ticker": "TEXT NOT NULL", "observed_at": "TEXT NOT NULL",
        "price": "TEXT NOT NULL", "currency": "TEXT NOT NULL", "provider": "TEXT NOT NULL",
        "is_close": "INTEGER NOT NULL",
    },
    "stock_quote_checks": {
        "id": "TEXT PRIMARY KEY", "checked_at": "TEXT", "failed": "INTEGER NOT NULL DEFAULT 0",
        "history_at": "TEXT",
    },
    "stock_filings": {
        "accession_number": "TEXT PRIMARY KEY", "ticker": "TEXT NOT NULL", "cik": "TEXT NOT NULL",
        "form_type": "TEXT NOT NULL", "filing_date": "TEXT NOT NULL", "report_date": "TEXT NOT NULL",
        "primary_doc_url": "TEXT NOT NULL", "source_id": "TEXT", "imported_at": "TEXT",
        "is_read": "INTEGER NOT NULL DEFAULT 0",
    },
}


def register_tables(db):
    for table, schema in TABLES.items():
        db.register_table(table, schema)


def _dt(value):
    return datetime.fromisoformat(value) if value else None


def _quote(row):
    return Quote(_dt(row[0]), decimal(row[1]), row[2], row[3], bool(row[4]))


class Repository:
    def __init__(self, db, token):
        self.db = db
        self.token = token

    def transaction(self):
        return self.db.transaction(self.token)

    def initialize(self):
        with self.transaction() as cursor:
            cursor.execute("INSERT OR IGNORE INTO plugin_stock_schema VALUES (1, ?)", (SCHEMA_VERSION,))
            version = cursor.execute("SELECT version FROM plugin_stock_schema WHERE id = 1").fetchone()[0]
            if version != SCHEMA_VERSION:
                raise RuntimeError("This project uses a different Stock Research storage version.")
            cursor.execute("""CREATE INDEX IF NOT EXISTS plugin_stock_quote_series
                ON plugin_quote_observations(ticker, provider, is_close, observed_at)""")
            cursor.execute("""CREATE INDEX IF NOT EXISTS plugin_stock_filings_cik
                ON plugin_stock_filings(cik, filing_date)""")
            cursor.execute("""CREATE INDEX IF NOT EXISTS plugin_stock_position_lots
                ON plugin_stock_lots(position_id)""")

    def add_position(self, position, lot):
        self.add_positions(((position, lot),))

    def add_positions(self, entries):
        with self.transaction() as cursor:
            for position, lot in entries:
                self._write_position(cursor, position, lot)

    @staticmethod
    def _write_position(cursor, position, lot):
        item = position.instrument
        cursor.execute("""INSERT INTO plugin_stock_instruments VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ticker) DO UPDATE SET
              company_name=excluded.company_name,
              cik=COALESCE(NULLIF(excluded.cik, ''), cik),
              currency=COALESCE(NULLIF(currency, ''), excluded.currency),
              updated_at=excluded.updated_at""",
                       (item.key, item.symbol, item.company, item.exchange, item.cik,
                        item.currency, utc_now().isoformat()))
        currency = cursor.execute("SELECT currency FROM plugin_stock_instruments WHERE ticker = ?",
                                  (item.key,)).fetchone()[0]
        if currency and item.currency and currency != item.currency:
            raise ValueError("The confirmed currency differs from this instrument's existing currency.")
        cursor.execute("INSERT INTO plugin_stock_positions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (position.id, position.node_id, item.key, position.mode, position.added_at,
                        str(position.added_price) if position.added_price is not None else None,
                        position.added_provider, position.added_currency, position.notes))
        if lot is not None:
            cursor.execute("INSERT INTO plugin_stock_lots VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                           (position.id, position.id, lot.kind, lot.date, str(lot.shares),
                            str(lot.price), str(lot.fees)))

    def instruments(self, symbol):
        with self.transaction() as cursor:
            rows = cursor.execute("""SELECT symbol, company_name, exchange, cik, currency
                FROM plugin_stock_instruments WHERE symbol = ? ORDER BY exchange""", (symbol,)).fetchall()
        return [Instrument(*row) for row in rows]

    def positions(self):
        with self.transaction() as cursor:
            rows = cursor.execute("""SELECT p.id, p.node_id, i.symbol, i.company_name,
                i.exchange, i.cik, i.currency, p.mode, p.added_at, p.added_price,
                p.added_provider, p.added_currency, p.notes
                FROM plugin_stock_positions p JOIN plugin_stock_instruments i USING(ticker)
                ORDER BY i.symbol, p.added_at""").fetchall()
        return [Position(row[0], row[1], Instrument(*row[2:7]), row[7], row[8],
                         decimal(row[9]) if row[9] is not None else None, *row[10:]) for row in rows]

    def lots(self):
        with self.transaction() as cursor:
            rows = cursor.execute("""SELECT position_id, tx_type, tx_date, shares, price_per_share, fees
                FROM plugin_stock_lots ORDER BY tx_date, rowid""").fetchall()
        lots = {}
        for position, kind, date, shares, price, fees in rows:
            lots.setdefault(position, []).append(Lot(kind, date, decimal(shares), decimal(price), decimal(fees)))
        return lots

    def quote_state(self, ticker, provider):
        with self.transaction() as cursor:
            row = cursor.execute("""SELECT observed_at, price, currency, provider, is_close
                FROM plugin_quote_observations WHERE ticker = ? AND is_close = 0
                  AND (provider = ? OR provider != 'mock/offline')
                ORDER BY provider != 'mock/offline' DESC, provider = ? DESC,
                  observed_at DESC, rowid DESC LIMIT 1""",
                                 (ticker, provider, provider)).fetchone()
            check = cursor.execute("SELECT checked_at, failed FROM plugin_stock_quote_checks WHERE id = ?",
                                   (f"{provider}|{ticker}",)).fetchone()
        return (_quote(row) if row else None, _dt(check[0]) if check else None, bool(check and check[1]))

    def record_check(self, ticker, provider, checked, failed):
        with self.transaction() as cursor:
            self._write_check(cursor, ticker, provider, checked, failed)

    @staticmethod
    def _write_check(cursor, ticker, provider, checked, failed):
        cursor.execute("""INSERT INTO plugin_stock_quote_checks (id, checked_at, failed) VALUES (?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET checked_at=excluded.checked_at, failed=excluded.failed""",
                       (f"{provider}|{ticker}", checked.isoformat(), int(failed)))

    def save_quotes(self, ticker, quotes, *, checked=None, history_checked=None, provider=""):
        with self.transaction() as cursor:
            cursor.executemany("INSERT OR IGNORE INTO plugin_quote_observations VALUES (?, ?, ?, ?, ?, ?, ?)", [
                (f"{q.provider}|{ticker}|{q.observed_at.isoformat()}|{int(q.is_close)}|{q.price}",
                 ticker, q.observed_at.isoformat(), str(q.price), q.currency, q.provider, int(q.is_close))
                for q in quotes
            ])
            if checked is not None:
                self._write_check(cursor, ticker, quotes[0].provider, checked, False)
            if history_checked is not None:
                cursor.execute("""INSERT INTO plugin_stock_quote_checks (id, history_at) VALUES (?, ?)
                    ON CONFLICT(id) DO UPDATE SET history_at=excluded.history_at""",
                               (f"{provider}|{ticker}", history_checked.isoformat()))

    def history_due(self, ticker, provider, now):
        with self.transaction() as cursor:
            row = cursor.execute("SELECT history_at FROM plugin_stock_quote_checks WHERE id = ?",
                                 (f"{provider}|{ticker}",)).fetchone()
        return not row or not row[0] or now - _dt(row[0]) >= timedelta(days=1)

    def series(self, ticker, provider):
        with self.transaction() as cursor:
            rows = []
            for is_close in (0, 1):
                rows.extend(cursor.execute("""SELECT observed_at, price, currency, provider, is_close
                    FROM plugin_quote_observations WHERE ticker = ? AND provider = ? AND is_close = ?
                    ORDER BY observed_at DESC, rowid DESC LIMIT 256""", (ticker, provider, is_close)).fetchall())
        return sorted((_quote(row) for row in rows), key=lambda point: point.observed_at)

    def remember_filings(self, filings):
        with self.transaction() as cursor:
            cursor.executemany("""INSERT OR IGNORE INTO plugin_stock_filings
                (accession_number, ticker, cik, form_type, filing_date, report_date, primary_doc_url)
                VALUES (?, ?, ?, ?, ?, ?, ?)""", [
                (f.accession, f.symbol, f.cik, f.form, f.filed, f.reported, f.url) for f in filings
            ])

    def filings(self, cik):
        with self.transaction() as cursor:
            rows = cursor.execute("""SELECT accession_number, ticker, cik, form_type,
                 filing_date, report_date, primary_doc_url, COALESCE(source_id, ''), is_read
                 FROM plugin_stock_filings WHERE cik = ? ORDER BY filing_date DESC, accession_number DESC""",
                                  (cik,)).fetchall()
        return [Filing(*row) for row in rows]

    def set_imported(self, accession, source_id):
        with self.transaction() as cursor:
            cursor.execute("""UPDATE plugin_stock_filings SET source_id = ?, imported_at = ?
                WHERE accession_number = ? AND source_id IS NOT ?""",
                           (source_id, utc_now().isoformat(), accession, source_id))

    def filing_for_source(self, source_id):
        with self.transaction() as cursor:
            row = cursor.execute("""SELECT accession_number, ticker, cik, form_type,
                filing_date, report_date, primary_doc_url, source_id, is_read
                FROM plugin_stock_filings WHERE source_id=?""", (source_id,)).fetchone()
        return Filing(*row) if row else None

    def mark_read(self, accession):
        with self.transaction() as cursor:
            cursor.execute("UPDATE plugin_stock_filings SET is_read = 1 WHERE accession_number = ?", (accession,))
