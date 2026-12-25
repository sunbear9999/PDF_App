"""Methodology profiles in .ppack files (category ``methodology_profiles``).

``methodology/profiles.json`` holds profiles and document details; ``methodology/documents/``
holds files that may be shared: books Papyrus ships under open licences, and others only after
the user confirmed the right to share them. Everything else travels as details plus checksum,
and the receiver attaches their own copy. Text, indexes and vectors are never exported; the
receiver rebuilds them, and because ids derive from the file's checksum, citations still match.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import uuid
import zipfile
from typing import Any, Dict, Iterable, List, Optional, Set

from core.services.methodology.library import INDEX_VERSION, version_id_for
from core.services.methodology.profiles import FIELDS, LIMITS
from core.services.notifications import NotificationAction, notify

PACK_CATEGORY = "methodology_profiles"
PACK_SCHEMA_VERSION = 1
FOLDER = "methodology"
DATA_FILE, LICENCE_FILE = f"{FOLDER}/profiles.json", f"{FOLDER}/LICENSES.txt"
MAX_FILE_BYTES = 60 * 1024 * 1024            # the pack reader refuses members above 64 MiB
MAX_TOTAL_BYTES = 200 * 1024 * 1024          # ... and packs above 256 MiB
MAX_DATA_BYTES = 8 * 1024 * 1024
MAX_ITEMS = 500
TEXT_KEYS = ("title", "publisher", "published", "licence", "attribution", "description", "third_party", "stated_rights")
URL_KEYS = ("source_url", "acquisition_url", "licence_url")
LIST_KEYS = ("authors", "modifications", "excluded_documents")


class ProfilePack:
    def __init__(self, service: Any) -> None:
        self.service, self.library, self.profiles = service, service.library, service.profiles
        self._confirmed: Set[str] = set()

    def handler(self):
        from core.services.packs.category_handler import PackCategoryHandler
        return PackCategoryHandler(self._collect, self._write, self._preview, self._apply, self._conflicts)

    # ---------------------------------------------------------------- export
    def export_plan(self, profile_ids: Iterable[str]) -> List[Dict[str, Any]]:
        """Per document of these profiles: whether its file is included, or may be after confirmation."""
        wanted, plan = set(profile_ids), []
        ids = {link["source_id"] for p in self.profiles.list() if not wanted or p["id"] in wanted for link in p["sources"]}
        for source in self.library.sources():
            if source["id"] not in ids:
                continue
            state = "no_file" if not source["path"] or not os.path.isfile(source["path"]) else \
                "too_large" if source["size"] > MAX_FILE_BYTES else \
                "shareable" if source["metadata"].get("redistributable") else "needs_rights"
            plan.append({"id": source["id"], "title": source["title"], "size": source["size"] or 0, "state": state,
                         "licence": source["metadata"].get("licence", "")})
        return plan

    def confirm_rights(self, source_ids: Iterable[str]) -> None:
        """The user stated they may share these files. Applies to the next export only."""
        self._confirmed = set(source_ids)

    def _collect(self):
        from core.models.pack_models import PackItem
        return [PackItem(p["id"], p["name"], PACK_CATEGORY, {"count": len(p["sources"]), "description": f"{len(p['sources'])} document(s)"}) for p in self.profiles.list()]

    def _write(self, archive: zipfile.ZipFile, ids: List[str]) -> List[str]:
        confirmed, self._confirmed = self._confirmed, set()
        chosen = [p for p in self.profiles.list() if not ids or p["id"] in ids]
        if not chosen:
            return []
        states = {item["id"]: item["state"] for item in self.export_plan(p["id"] for p in chosen)}
        documents, total = [], 0
        for source in self.library.sources():
            if source["id"] not in states:
                continue
            allowed = states[source["id"]] == "shareable" or (
                states[source["id"]] == "needs_rights" and source["id"] in confirmed)
            fits = total + (source["size"] or 0) <= MAX_TOTAL_BYTES
            include = allowed and fits and self.library.files.checksum(source["path"]) == source["checksum"]
            record = self._document_record(source, include)
            if include:
                archive.write(source["path"], record["file"])
                total += source["size"]
            documents.append({**record, "shared_by_user": include and source["id"] in confirmed})
        data = {"schema_version": PACK_SCHEMA_VERSION, "index_version": INDEX_VERSION,
                "profiles": [_profile_record(p) for p in chosen], "documents": documents}
        archive.writestr(DATA_FILE, json.dumps(data, ensure_ascii=False, indent=2))
        archive.writestr(LICENCE_FILE, _licences(documents))
        return [p["id"] for p in chosen]

    def _document_record(self, source: Dict[str, Any], include: bool) -> Dict[str, Any]:
        metadata = source["metadata"]
        checksum = source["checksum"] or metadata.get("expected_checksum", "")
        return {"id": source["id"], "title": source["title"], "checksum": checksum,
                "version_id": version_id_for(checksum) if checksum else "", "source_type": source["source_type"] or "",
                "size": source["size"] or 0, "file": f"{FOLDER}/documents/{source['file_name']}" if include else "",
                "original_name": os.path.basename(str(metadata.get("original_name") or "")),
                "metadata": {k: metadata[k] for k in (*TEXT_KEYS, *URL_KEYS, *LIST_KEYS, "share_alike") if metadata.get(k)}}

    # --------------------------------------------------------------- preview
    def _preview(self, archive: zipfile.ZipFile, ids: List[str]):
        from core.models.pack_models import PackItem
        data = _read(archive)
        documents = {d["id"]: d for d in data["documents"]}
        return [PackItem(p["id"], p["name"], PACK_CATEGORY,
                         {"count": len(p["sources"]), "description": _counts(p, documents), "outline": _outline(p, documents), "fingerprint": _fingerprint(p, documents)})
                for p in data["profiles"] if not ids or p["id"] in ids]

    def _conflicts(self, items) -> List[str]:
        """Ids that exist here with different content."""
        return [item.item_id for item in items if self.profiles.get(item.item_id)
                and self._local_fingerprint(item.item_id) != item.metadata.get("fingerprint")]

    def _local_fingerprint(self, profile_id: str) -> str:
        profile = self.profiles.get(profile_id)
        ids = {link["source_id"] for link in profile["sources"]}
        documents = {s["id"]: self._document_record(s, False) for s in self.library.sources() if s["id"] in ids}
        return _fingerprint(_profile_record(profile), documents)

    # ---------------------------------------------------------------- import
    def _apply(self, archive: zipfile.ZipFile, ids: List[str], renames: Optional[Dict[str, str]] = None) -> int:
        data, renames = _read(archive), renames or {}
        profiles = [p for p in data["profiles"] if not ids or p["id"] in ids]
        documents = {d["id"]: d for d in data["documents"]}
        needed = {link["document"] for p in profiles for link in p["sources"]}
        before = set(os.listdir(self.library.files.folder))
        folder = tempfile.mkdtemp(prefix="papyrus-methodology-pack-")
        try:
            files = {key: _extract(archive, documents[key], folder) for key in needed if documents[key]["file"]}
            with self.library.db.transaction():
                placed = {key: self._place(documents[key], files.get(key)) for key in needed}
                for profile in profiles:
                    self._store_profile(profile, documents, placed, renames.get(profile["id"], ""))
        except BaseException:
            for name in self.library.files.leftovers(self.library._known_files()):
                if name not in before:
                    self.library.files.remove(name)
            raise
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        self._after_import(set(placed.values()))
        return len(profiles)

    def _place(self, document: Dict[str, Any], path: Optional[str]) -> str:
        """The library id for a pack document: an identical local one, or a new entry."""
        same_file = self.library.by_checksum(document["checksum"]) if document["checksum"] else None
        if same_file and not same_file["removed"]:
            return same_file["id"]
        shipped = next((d for d in self.service.bundled.manifest().get("documents", [])
                        if d["sha256"] == document["checksum"]), None)
        local = self.library.source(document["id"])
        present = local is not None and not local["removed"]
        if path is None:
            if present:
                return local["id"]
            target = document["id"] if _own_id(document["id"]) else f"ms:{uuid.uuid4().hex}"
            return self.library.add_details_only(target, _details(document), document["checksum"])
        if same_file:                                # removed here earlier: bring that record back
            target = same_file["id"]
        elif shipped:
            target = shipped["id"]
        else:
            free = _own_id(document["id"]) and not (present and local["current_version"])
            target = document["id"] if free else f"ms:{uuid.uuid4().hex}"
        details = _details(document)
        if shipped:                                  # known by its exact content, so our own record applies
            from core.services.methodology.bundled import METADATA_KEYS
            details = {**{k: shipped[k] for k in METADATA_KEYS if k in shipped}, "original_name": shipped["file"]}
        self.library.register_file(path, details, target, "bundled" if shipped else "user")
        return target

    def _store_profile(self, profile, documents, placed, new_name: str) -> None:
        local = self.profiles.get(profile["id"])
        if local and not new_name and self._local_fingerprint(profile["id"]) == _fingerprint(profile, documents):
            return
        fields = {key: profile[key] for key in FIELDS}
        if local and not new_name and not local["protected"]:
            target = local["id"]
            self.profiles.update(target, **fields)
            for link in local["sources"]:
                self.profiles.remove_source(target, link["source_id"])
        elif local or new_name:                      # a renamed copy; the included profile is never overwritten
            target = self.profiles.create(new_name or fields.pop("name"),
                                          **{k: v for k, v in fields.items() if k != "name"})["id"]
        else:
            target = profile["id"]
            self.profiles._insert(target, {**fields, "name": self.profiles.free_name(fields["name"])})
        for link in profile["sources"]:
            self.profiles.add_source(target, placed[link["document"]], enabled=link["enabled"], priority=link["priority"])

    def _after_import(self, source_ids: Set[str]) -> None:
        from core.services.methodology.tasks import OPEN_ACTION
        self.service.vectors.release()
        sources = [s for s in self.library.sources() if s["id"] in source_ids]
        missing = [s["title"] for s in sources if not s["current_version"]]
        if missing:
            notify(f"{len(missing)} document(s) in this pack came without their file: {', '.join(missing[:3])}. "
                   "Attach your own copy in the Methodology Library to use them.", "warning", title="Methodology Library",
                   action=NotificationAction("Open library", OPEN_ACTION, {}))
        if self.service.tasks is not None and any(s["status"] == "indexing" for s in sources):
            self.service.tasks.finish_import()


# ------------------------------------------------------------------- pack data
def _profile_record(profile: Dict[str, Any]) -> Dict[str, Any]:
    return {**{key: profile[key] for key in ("id", *FIELDS, "schema_version", "created_at", "modified_at")},
            "sources": [{"document": link["source_id"], "enabled": link["enabled"], "priority": link["priority"]}
                        for link in profile["sources"]]}


def _fingerprint(profile: Dict[str, Any], documents: Dict[str, Dict[str, Any]]) -> str:
    links = [(documents[link["document"]]["checksum"] or link["document"], link["enabled"], link["priority"])
             for link in profile["sources"] if link["document"] in documents]
    return hashlib.sha256(json.dumps([[profile[k] for k in FIELDS], sorted(links)]).encode("utf-8")).hexdigest()


def _read(archive: zipfile.ZipFile) -> Dict[str, Any]:
    """Validated pack data. Raises ``ValueError`` for anything that is not a usable profile list."""
    try:
        if archive.getinfo(DATA_FILE).file_size > MAX_DATA_BYTES:
            raise ValueError("The methodology part of this pack is too large.")
        data = json.loads(archive.read(DATA_FILE).decode("utf-8"))
        if int(data["schema_version"]) > PACK_SCHEMA_VERSION:
            raise ValueError("This pack's methodology profiles were made by a newer version of Papyrus.")
        if len(data["documents"]) > MAX_ITEMS or len(data["profiles"]) > MAX_ITEMS:
            raise ValueError("This pack holds too many methodology entries.")
        documents = [_checked_document(d) for d in data["documents"]]
        known = {d["id"] for d in documents}
        profiles = [_checked_profile(p, known) for p in data["profiles"]]
    except (KeyError, TypeError, AttributeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"The methodology part of this pack is damaged ({type(exc).__name__}).") from exc
    if len(known) != len(documents) or len({p["id"] for p in profiles}) != len(profiles):
        raise ValueError("The methodology part of this pack is damaged (repeated ids).")
    return {"documents": documents, "profiles": profiles}


def _checked_document(raw: Dict[str, Any]) -> Dict[str, Any]:
    checksum, file_name = str(raw.get("checksum") or "").lower(), str(raw.get("file") or "")
    if checksum and (len(checksum) != 64 or set(checksum) - set("0123456789abcdef")):
        raise ValueError("The methodology part of this pack is damaged (bad checksum).")
    if file_name and (not checksum or not file_name.startswith(f"{FOLDER}/documents/")):
        raise ValueError("The methodology part of this pack is damaged (bad document path).")
    metadata, raw_metadata = {}, dict(raw.get("metadata") or {})
    for key in TEXT_KEYS:
        if raw_metadata.get(key):
            metadata[key] = _text(raw_metadata[key], 2000)
    for key in URL_KEYS:
        if str(raw_metadata.get(key) or "").startswith(("https://", "http://")):
            metadata[key] = _text(raw_metadata[key], 500)
    for key in LIST_KEYS:
        values = raw_metadata.get(key)
        if values:
            metadata[key] = [_text(v, 500) for v in values[:50]] if isinstance(values, list) else _text(values, 2000)
    if raw_metadata.get("share_alike"):
        metadata["share_alike"] = True
    return {"id": _text(raw["id"], 200), "title": _text(raw["title"], 500) or "Untitled", "checksum": checksum,
            "file": file_name, "metadata": metadata,
            "original_name": os.path.basename(_text(raw.get("original_name"), 200).replace("\\", "/"))}


def _checked_profile(raw: Dict[str, Any], known: Set[str]) -> Dict[str, Any]:
    links = [{"document": str(link["document"]), "enabled": bool(link.get("enabled", True)),
              "priority": int(link.get("priority", 0))} for link in raw["sources"][:MAX_ITEMS]]
    if any(link["document"] not in known for link in links):
        raise ValueError("The methodology part of this pack is damaged (a profile names an unknown document).")
    record = {"id": _text(raw["id"], 200), **{key: _text(raw.get(key), LIMITS[key], lines=True) for key in FIELDS}}
    if not record["id"].startswith("profile.") or not record["name"]:
        raise ValueError("The methodology part of this pack is damaged (bad profile).")
    return {**record, "sources": list({link["document"]: link for link in links}.values())}


def _extract(archive: zipfile.ZipFile, document: Dict[str, Any], folder: str) -> str:
    from core.services.packs.archive_safety import extract_member
    try:
        member = archive.getinfo(document["file"])
    except KeyError:
        raise ValueError(f"The pack lists “{document['title']}” but does not contain it.") from None
    extension = os.path.splitext(document["file"])[1].lower()
    path = str(extract_member(archive, member, folder, f"{document['checksum'][:16]}{extension}"))
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    if digest.hexdigest() != document["checksum"]:
        raise ValueError(f"“{document['title']}” in this pack is damaged (its checksum does not match).")
    return path


def _details(document: Dict[str, Any]) -> Dict[str, Any]:
    """A pack cannot declare a file redistributable; only content Papyrus ships itself counts as that."""
    extension = os.path.splitext(document["file"])[1]
    name = document["original_name"]
    if document["file"] and os.path.splitext(name)[1].lower() != extension.lower():
        name = f"{document['title'][:60]}{extension}"
    return {**document["metadata"], "title": document["title"], "original_name": name}


def _own_id(source_id: str) -> bool:
    return source_id.startswith("ms:")


def _text(value: Any, limit: int, lines: bool = False) -> str:
    kept = "".join(c for c in str(value or "") if c.isprintable() or (lines and c in "\n\t"))
    return kept.strip()[:limit]


def _counts(profile: Dict[str, Any], documents: Dict[str, Dict[str, Any]]) -> str:
    included = sum(bool(documents[link["document"]]["file"]) for link in profile["sources"])
    return f"{len(profile['sources'])} document(s), {included} with file"


def _outline(profile: Dict[str, Any], documents: Dict[str, Dict[str, Any]]) -> str:
    lines = []
    for link in profile["sources"]:
        document = documents[link["document"]]
        note = "file included" if document["file"] else "details only: attach your own copy"
        licence = document["metadata"].get("licence", "")
        lines.append(f"{document['title']} ({note}{'; ' + licence if licence else ''})")
    return "\n".join(lines)


def _licences(documents: List[Dict[str, Any]]) -> str:
    parts = ["Methodology documents in this pack", "=" * 34, ""]
    for document in documents:
        if not document["file"]:
            continue
        details = document["metadata"]
        parts.append(document["title"])
        for label, key in (("Authors", "authors"), ("Licence", "licence"), ("Licence text", "licence_url"),
                           ("Attribution", "attribution"), ("Source", "source_url"), ("Changes made", "modifications"),
                           ("Left out", "excluded_documents"), ("Third-party material", "third_party")):
            value = details.get(key)
            if value:
                parts.append(f"  {label}: {'; '.join(map(str, value)) if isinstance(value, list) else value}")
        if details.get("share_alike"):
            parts.append("  Share-alike: pass this document on under the same licence.")
        if document["shared_by_user"]:
            parts.append("  Included by the maker of this pack, who confirmed they may share it.")
        parts.append("")
    return "\n".join(parts) if len(parts) > 3 else "\n".join(parts + ["No document files are included.", ""])


__all__ = ["ProfilePack", "PACK_CATEGORY"]
