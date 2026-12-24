"""SEC filing-details indexes and bounded, project-owned exhibit imports."""
from dataclasses import dataclass
from pathlib import Path
import re
from urllib.parse import quote, unquote, urlsplit

from bs4 import BeautifulSoup

from .filing_sections import clean

ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")
CODE = re.compile(r"EX-(?:99\.1|10(?:\.\d+[A-Z0-9]*)?|2\.1)", re.I)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,135}")
MAX_EXHIBITS = 25
MAX_EXHIBIT_BYTES = 12 * 1024 * 1024


@dataclass(frozen=True)
class Exhibit:
    code: str
    filename: str
    description: str


def directory(cik, accession):
    if not ACCESSION.fullmatch(accession) or not re.fullmatch(r"\d{10}", cik):
        raise ValueError("A validated accession and CIK are required for SEC exhibits.")
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/"


def _filename(value):
    # Use the validated basename on the known accession directory, never an index-provided host.
    path = unquote(urlsplit(str(value)).path)
    filename = path.rsplit("/", 1)[-1]
    if NAME.fullmatch(filename) and Path(filename).suffix.lower() in {".htm", ".html", ".txt", ".pdf"}:
        return filename
    return ""


def parse_index(raw):
    if isinstance(raw, dict):
        entries = ((row.get("type") or row.get("form", ""), row.get("name") or row.get("filename", ""),
                    row.get("description", "")) for row in raw.get("documents", raw.get("directory", {}).get("item", [])))
    else:
        entries = _index_rows(BeautifulSoup(raw, "html.parser"))
    exhibits = {}
    for code, name, description in entries:
        code = clean(code).upper()
        filename = _filename(name)
        if CODE.fullmatch(code) and filename:
            exhibits.setdefault((code, filename), Exhibit(code, filename, clean(description)))
    return sorted(exhibits.values(), key=lambda row: (row.code != "EX-99.1", row.code, row.filename))


def _index_rows(soup):
    for row in soup.find_all("tr"):
        cells = row.find_all("td", recursive=False)
        if len(cells) >= 4:
            link = cells[2].find("a", href=True)
            if link:
                # SEC iXBRL links wrap the original path in ?doc=. The link's caption is the file name.
                name = clean(link.get_text()) or link["href"]
                yield clean(cells[3].get_text()), name, clean(cells[1].get_text())


def import_exhibits(service, source, filing, exhibits, context):
    api, repo = service.api, service.repo
    root = directory(filing.cik, filing.accession)
    done, failures = [], []
    downloaded = 0
    for item in exhibits:
        context.raise_if_cancelled()
        existing = repo.child_source(source["id"], item.filename)
        try:
            if existing and api.sources.get(existing[0]):
                done.append(existing[0])
                continue
            link = root + quote(item.filename, safe="")
            path = service.archive.exhibit(filing.accession, item.filename)
            if not path.is_file():
                if downloaded >= MAX_EXHIBITS:
                    failures.append("Exhibit download limit reached for this pass. Retry the filing import to continue.")
                    break
                downloaded += 1
                service.edgar.download_url(link, path, context, max_bytes=MAX_EXHIBIT_BYTES)
            result = api.sources.import_file(_request(filing, item, path, link, source["id"]),
                                             context, project_token=repo.token)
            for tag in (filing.symbol, item.code):
                with api.db.project_scope(repo.token):
                    tag_id = api.tags.ensure_tag(tag)
                    if tag_id is not None:
                        api.tags.assign_to_doc(result.path, tag_id)
            repo.link_exhibit(filing.accession, item, source["id"], result.source_id)
            done.append(result.source_id)
        except Exception as exc:
            context.raise_if_cancelled()
            failures.append(f"{item.code} {item.filename}: {exc}")
    return done, failures


def _request(filing, exhibit, path, url, parent_id):
    from .source_parser import PARSER

    return {
        "local_path": str(path), "preferred_filename": f"{filing.accession}-{exhibit.filename}",
        "title": f"{filing.symbol} {exhibit.code} · {filing.filed}",
        "metadata": {"ticker": filing.symbol, "cik": filing.cik, "accession_number": filing.accession,
                     "parent_source_id": parent_id, "exhibit_code": exhibit.code, "form_type": "EXHIBIT",
                     **({"document_parser": PARSER} if path.suffix.lower() in {".htm", ".html"} else {})},
        "provenance": {"provider": "sec_edgar", "provider_record_id": f"{filing.accession}:{exhibit.filename}",
                       "url": url, "accession_number": filing.accession, "exhibit_code": exhibit.code},
        "dedupe_by_provenance": True,
    }
