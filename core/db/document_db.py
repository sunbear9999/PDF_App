# core/db/document_db.py
import sqlite3
import json
import os
from core.db.base_db import BaseDB

class DocumentDB(BaseDB):
    def get_metadata(self, key, default=None):
        if not self._conn: return default
        try:
            cursor = self._conn.cursor()
            cursor.execute("SELECT value FROM metadata WHERE key = ?", (key,))
            row = cursor.fetchone()
            return row[0] if row else default
        except sqlite3.Error as e:
            print(f"Error reading metadata {key}: {e}")
            return default

    def set_metadata(self, key, value):
        if not self._conn: return
        try:
            self._conn.execute("INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)", (key, value))
            self._conn.commit()
        except sqlite3.Error as e:
            print(f"Error saving metadata {key}: {e}")

    def upsert_essay(self, essay_id, title, content):
        if not self._conn: return
        try:
            self._conn.execute('''CREATE TABLE IF NOT EXISTS essays (
                id TEXT PRIMARY KEY, title TEXT, content TEXT, last_edited DATETIME DEFAULT CURRENT_TIMESTAMP
            )''')
            self._conn.execute("""
                INSERT INTO essays (id, title, content, last_edited) VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(id) DO UPDATE SET title = excluded.title, content = excluded.content, last_edited = CURRENT_TIMESTAMP
            """, (essay_id, title, content))
            self._conn.commit()
        except sqlite3.Error as e:
            print(f"Error saving essay {essay_id}: {e}")

    def get_all_essays(self):
        if not self._conn: return []
        try:
            cursor = self._conn.cursor()
            cursor.execute("SELECT id, title, content FROM essays ORDER BY last_edited DESC")
            return [{"id": row[0], "title": row[1], "content": row[2]} for row in cursor.fetchall()]
        except sqlite3.Error as e:
            print(f"Error reading essays: {e}")
            return []
            
    def get_essay(self, essay_id):
        if not self._conn: return None
        try:
            cursor = self._conn.cursor()
            cursor.execute("SELECT id, title, content FROM essays WHERE id = ?", (essay_id,))
            row = cursor.fetchone()
            return {"id": row[0], "title": row[1], "content": row[2]} if row else None
        except sqlite3.Error as e:
            print(f"Error loading essay {essay_id}: {e}")
            return None

    def upsert_citation(self, citation_data):
        if not self._conn: return
        try:
            self._ensure_citation_columns()
            normalized = self._normalize_citation_data(citation_data or {})
            self._conn.execute("""
                INSERT INTO citations (
                    doc_id, title, authors, year, journal, doi, vol_issue,
                    publisher, url, item_type, fields_json, source_provider,
                    source_item_key, source_updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(doc_id) DO UPDATE SET
                    title = excluded.title, authors = excluded.authors, year = excluded.year,
                    journal = excluded.journal, doi = excluded.doi, vol_issue = excluded.vol_issue,
                    publisher = excluded.publisher, url = excluded.url, item_type = excluded.item_type,
                    fields_json = excluded.fields_json, source_provider = excluded.source_provider,
                    source_item_key = excluded.source_item_key, source_updated_at = excluded.source_updated_at
            """, (
                normalized.get("doc_id"), normalized.get("title", ""),
                normalized.get("authors", ""), normalized.get("year", ""),
                normalized.get("journal", ""), normalized.get("doi", ""),
                normalized.get("vol_issue", ""), normalized.get("publisher", ""),
                normalized.get("url", ""), normalized.get("item_type", ""),
                normalized.get("fields_json", "{}"), normalized.get("source_provider", ""),
                normalized.get("source_item_key", ""), normalized.get("source_updated_at", ""),
            ))
            self._conn.commit()
        except sqlite3.Error as e:
            print(f"Error saving citation for {(citation_data or {}).get('doc_id')}: {e}")

    def delete_citation(self, doc_id):
        if not self._conn or not doc_id:
            return
        try:
            self._conn.execute("DELETE FROM citations WHERE doc_id = ?", (doc_id,))
            self._conn.commit()
        except Exception as e:
            print(f"[DocumentDB] Error deleting citation for {doc_id}: {e}")

    def get_citation(self, doc_id):
        if not self._conn: return {}
        try:
            self._ensure_citation_columns()
            cursor = self._conn.cursor()
            cursor.execute("""
                SELECT title, authors, year, journal, doi, vol_issue, publisher,
                       url, item_type, fields_json, source_provider, source_item_key,
                       source_updated_at
                FROM citations WHERE doc_id = ?
            """, (doc_id,))
            row = cursor.fetchone()
            if row:
                fields = {}
                if row[9]:
                    try:
                        fields = json.loads(row[9]) if isinstance(row[9], str) else {}
                    except json.JSONDecodeError:
                        fields = {}
                data = {
                    "doc_id": doc_id,
                    "title": row[0] or "",
                    "authors": row[1] or "",
                    "year": row[2] or "",
                    "journal": row[3] or "",
                    "doi": row[4] or "",
                    "vol_issue": row[5] or "",
                    "publisher": row[6] or "",
                    "url": row[7] or "",
                    "item_type": row[8] or "",
                    "fields": fields,
                    "source_provider": row[10] or "",
                    "source_item_key": row[11] or "",
                    "source_updated_at": row[12] or "",
                }
                for key, value in fields.items():
                    data.setdefault(key, value)
                return data
            return {}
        except sqlite3.Error as e:
            print(f"Error reading citation for {doc_id}: {e}")
            return {}

    def _ensure_citation_columns(self):
        cursor = self._conn.cursor()
        cursor.execute('''CREATE TABLE IF NOT EXISTS citations (
            doc_id TEXT PRIMARY KEY, title TEXT, authors TEXT,
            year TEXT, journal TEXT, doi TEXT
        )''')
        cursor.execute("PRAGMA table_info(citations)")
        existing = {col[1] for col in cursor.fetchall()}
        for col_name, col_type in {
            "vol_issue": "TEXT",
            "publisher": "TEXT",
            "url": "TEXT",
            "item_type": "TEXT",
            "fields_json": "TEXT",
            "source_provider": "TEXT",
            "source_item_key": "TEXT",
            "source_updated_at": "TEXT",
        }.items():
            if col_name not in existing:
                cursor.execute(f"ALTER TABLE citations ADD COLUMN {col_name} {col_type}")

    def _normalize_citation_data(self, citation_data):
        canonical = {
            "doc_id", "title", "authors", "year", "journal", "doi", "vol_issue",
            "publisher", "url", "item_type", "fields", "fields_json",
            "source", "source_provider", "source_item_key", "source_updated_at",
        }
        fields = {}
        raw_fields = citation_data.get("fields")
        if isinstance(raw_fields, dict):
            fields.update(raw_fields)
        raw_fields_json = citation_data.get("fields_json")
        if isinstance(raw_fields_json, str) and raw_fields_json.strip():
            try:
                decoded = json.loads(raw_fields_json)
                if isinstance(decoded, dict):
                    fields.update(decoded)
            except json.JSONDecodeError:
                pass
        for key, value in citation_data.items():
            if key not in canonical:
                fields[key] = value
        normalized = dict(citation_data)
        normalized["source_provider"] = (
            citation_data.get("source_provider") or citation_data.get("source") or ""
        )
        normalized["fields_json"] = json.dumps(fields, ensure_ascii=False, sort_keys=True)
        return normalized


    


