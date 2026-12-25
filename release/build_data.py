"""Build the open data files Papyrus ships: journals, retractions and the English dictionary.

    python release/build_data.py --update                  newest snapshots; rewrites data_sources.json
    python release/build_data.py                           the exact snapshots named in data_sources.json
    python release/build_data.py --only retractions --update
    python release/build_data.py --check                   verify the finished files, build nothing

Downloads are kept in ``--downloads`` (default: build/data). DOAJ and OpenAlex replace their files
in place, so keep that folder if a build must be repeated later: without it, an exact rebuild
stops at the checksum instead of quietly using other data. No application code changes are needed
for a data update; a finished file can also be put in the user's data folder (see release/rules.md).
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, HERE]
import data_builders  # noqa: E402
from data_builders import BuildError  # noqa: E402

LOCK = os.path.join(HERE, "data_sources.json")
OPENALEX = "https://openalex.s3.amazonaws.com/"
RETRACTIONS = "https://gitlab.com/api/v4/projects/crossref%2Fretraction-watch-data/repository/commits?per_page=1"
WORDNET = "2026-edition"
SMALLEST_SHARE = 0.9            # a new file may not lose more than a tenth of the rows


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch(url: str, path: str) -> str:
    """Download to ``path`` and return the final address. A partial file never gets the real name."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "journal-data-build/1.0"})
    with urllib.request.urlopen(request, timeout=120) as reply, open(path + ".part", "wb") as handle:
        expected, size = reply.headers.get("Content-Length"), 0
        for block in iter(lambda: reply.read(1 << 20), b""):
            handle.write(block)
            size += len(block)
        final = reply.geturl()
    if expected and int(expected) != size:
        raise BuildError(f"{url}: received {size} of {expected} bytes")
    os.replace(path + ".part", path)
    return final.split("?")[0]


# --- what is newest now -------------------------------------------------------------------------

def newest_openalex(folder: str) -> dict:
    manifest = os.path.join(folder, "openalex", "manifest.json")
    fetch(OPENALEX + "data/parquet/sources/manifest.json", manifest)
    with open(manifest, encoding="utf-8") as handle:
        details = json.load(handle)
    files = [{"url": entry["url"].replace("s3://openalex/", OPENALEX),
              "name": "openalex/" + entry["url"].split("updated_date=")[1].replace("/", "_"),
              "bytes": entry["meta"]["content_length"]} for entry in details["files"]]
    return {"version": details["date"], "data_date": details["date"], "records": details["record_count"], "files": files}


def newest_doaj(folder: str) -> dict:
    path = os.path.join(folder, "doaj.csv")
    final = fetch("https://doaj.org/csv", path)
    stamp = re.search(r"_(\d{4})(\d\d)(\d\d)_", final)
    if not stamp:
        raise BuildError(f"DOAJ file without a date in its name: {final}")
    date = "-".join(stamp.groups())
    return {"version": date, "data_date": date, "snapshot": final.rsplit("/", 1)[-1],
            "files": [{"url": "https://doaj.org/csv", "name": "doaj.csv"}]}


def newest_retractions(folder: str) -> dict:
    listing = os.path.join(folder, "retractions-commit.json")
    fetch(RETRACTIONS, listing)
    with open(listing, encoding="utf-8") as handle:
        commit = json.load(handle)[0]
    url = f"https://gitlab.com/crossref/retraction-watch-data/-/raw/{commit['id']}/retraction_watch.csv"
    return {"version": commit["id"][:12], "data_date": commit["created_at"][:10],
            "files": [{"url": url, "name": "retraction_watch.csv"}]}


def newest_dictionary(folder: str) -> dict:
    base = "https://github.com/globalwordnet/english-wordnet/releases/download/"
    return {"version": WORDNET, "data_date": "2026-12-10",
            "files": [{"url": f"{base}{WORDNET}/english-wordnet-{WORDNET[:4]}-json.zip", "name": "wordnet.zip"}]}


NEWEST = {"openalex": newest_openalex, "doaj": newest_doaj, "retractions": newest_retractions,
          "dictionary": newest_dictionary}


# --- downloads ----------------------------------------------------------------------------------

def obtain(source: dict, folder: str) -> List[str]:
    """Every file of a source, downloaded if needed and compared with the recorded checksum."""
    def one(entry: dict) -> str:
        path = os.path.join(folder, *entry["name"].split("/"))
        known = entry.get("sha256")
        fresh = os.path.isfile(path) and (sha256(path) == known if known else
                                          entry.get("bytes") == os.path.getsize(path) or entry["name"] == "doaj.csv")
        if not fresh:
            fetch(entry["url"], path)
        entry["bytes"] = entry.get("bytes") or os.path.getsize(path)
        if os.path.getsize(path) != entry["bytes"]:
            raise BuildError(f"{entry['name']}: {os.path.getsize(path)} bytes instead of {entry['bytes']}")
        found = sha256(path)
        if known and found != known:
            raise BuildError(f"{entry['name']} is not the recorded snapshot any more. Restore the saved download, "
                             "or run with --update to move to the newest data.")
        entry["sha256"] = found
        return path

    with ThreadPoolExecutor(6) as pool:
        return list(pool.map(one, source["files"]))


def source_digest(source: dict) -> str:
    if len(source["files"]) == 1:
        return source["files"][0]["sha256"]
    joined = "\n".join(f"{entry['sha256']}  {entry['name']}" for entry in source["files"])
    return hashlib.sha256(joined.encode()).hexdigest()


# --- building -----------------------------------------------------------------------------------

def build(name: str, source: dict, paths: List[str], out_folder: str) -> dict:
    spec = data_builders.SPECS[name]
    final = os.path.join(out_folder, *spec.file.split("/"))
    partial = final + ".part"
    os.makedirs(os.path.dirname(final), exist_ok=True)
    if os.path.exists(partial):
        os.remove(partial)
    previous = source.get("rows", 0)
    try:
        rows = spec.build(paths, partial, {**source, "source_sha256": source_digest(source)})
        spec.verify(partial, rows)
        if rows < previous * SMALLEST_SHARE:
            raise BuildError(f"{name}: {rows} rows after {previous} last time. This looks incomplete.")
        os.replace(partial, final)
    finally:
        if os.path.exists(partial):
            os.remove(partial)
    return {"file": spec.file, "rows": rows, "output_sha256": sha256(final), "output_bytes": os.path.getsize(final)}


def check(lock: Dict[str, dict], names: List[str], out_folder: str) -> None:
    for name in names:
        entry = lock.get(name)
        if not entry:
            raise BuildError(f"{name} is not in {os.path.basename(LOCK)}")
        path = os.path.join(out_folder, *entry["file"].split("/"))
        if not os.path.isfile(path) or sha256(path) != entry["output_sha256"]:
            raise BuildError(f"{entry['file']} is missing or is not the recorded build")
        data_builders.SPECS[name].verify(path, entry["rows"])
        print(f"{name}: {entry['rows']:,} rows, data of {entry['data_date']}")


def main(arguments: List[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--only", nargs="+", choices=list(NEWEST), default=list(NEWEST))
    parser.add_argument("--update", action="store_true", help="take the newest snapshots")
    parser.add_argument("--check", action="store_true", help="only verify the finished files")
    parser.add_argument("--downloads", default=os.path.join(ROOT, "build", "data"))
    parser.add_argument("--out", default=os.path.join(ROOT, "assets"))
    parser.add_argument("--lock", default=LOCK)
    options = parser.parse_args(arguments)
    lock: Dict[str, dict] = {}
    if os.path.isfile(options.lock):
        with open(options.lock, encoding="utf-8") as handle:
            lock = json.load(handle)
    if options.check:
        return check(lock, options.only, options.out)
    for name in options.only:
        source = dict(lock.get(name, {}))
        if options.update or not source:
            source = {"rows": source.get("rows", 0), "retrieved": datetime.date.today().isoformat(),
                      **NEWEST[name](options.downloads)}
        paths = obtain(source, options.downloads)
        source.update(build(name, source, paths, options.out))
        lock[name] = source
        with open(options.lock + ".part", "w", encoding="utf-8", newline="\n") as handle:
            json.dump(lock, handle, indent=1, sort_keys=True)
            handle.write("\n")
        os.replace(options.lock + ".part", options.lock)
        print(f"{name}: {source['rows']:,} rows, {source['output_bytes'] / 1e6:.1f} MB, data of {source['data_date']}")


if __name__ == "__main__":
    try:
        main()
    except BuildError as problem:
        raise SystemExit(f"Build stopped: {problem}")
