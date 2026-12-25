"""The data build refuses empty, incomplete and changed sources, and never replaces a good file with a bad one."""
import csv
import hashlib
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "release"))
import build_data  # noqa: E402
import data_builders  # noqa: E402

HEADER = ["Record ID", "OriginalPaperDOI", "RetractionNature", "RetractionDate", "RetractionDOI", "Reason", "Author", "Notes"]
SOURCE = {"version": "v", "data_date": "2026-01-02", "retrieved": "2026-01-03", "source_sha256": "0"}


def write_csv(path, rows, header=HEADER):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows([header, *rows])
    return str(path)


def run(tmp_path, downloads, **previous):
    data = (downloads / "retraction_watch.csv").read_bytes()
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"retractions": {**{k: v for k, v in SOURCE.items() if k != "source_sha256"}, **previous, "files": [
        {"url": "https://invalid.invalid/x", "name": "retraction_watch.csv", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}]}}))
    build_data.main(["--only", "retractions", "--downloads", str(downloads), "--out", str(tmp_path / "out"), "--lock", str(lock)])


@pytest.fixture
def small_is_enough(monkeypatch):
    spec = data_builders.SPECS["retractions"]
    monkeypatch.setitem(data_builders.SPECS, "retractions", data_builders.Spec(
        spec.file, spec.build, data_builders._verify_sqlite("retractions", 1, ())))


def rows(count):
    return [[n, f"10.1000/{n}", "Retraction", "1/2/2020 0:00", "", "+Error;", "A Person", "a note"] for n in range(1, count + 1)]


def test_an_empty_or_too_small_download_stops_the_build(tmp_path):
    for content in ([], rows(50)):
        write_csv(tmp_path / "retraction_watch.csv", content)
        with pytest.raises(build_data.BuildError, match="only"):
            run(tmp_path, tmp_path)
    assert not list((tmp_path / "out").rglob("*.*"))


def test_a_renamed_column_stops_the_build(tmp_path):
    path = write_csv(tmp_path / "x.csv", rows(3), [name.replace("OriginalPaperDOI", "DOI") for name in HEADER])
    with pytest.raises(build_data.BuildError, match="OriginalPaperDOI"):
        data_builders.build_retractions([path], str(tmp_path / "x.sqlite"), SOURCE)


def test_a_new_kind_of_notice_stops_the_build(tmp_path):
    path = write_csv(tmp_path / "x.csv", [[1, "10.1000/1", "Withdrawal", "", "", "", "", ""]])
    with pytest.raises(build_data.BuildError, match="withdrawal"):
        data_builders.build_retractions([path], str(tmp_path / "x.sqlite"), SOURCE)


def test_losing_many_rows_or_a_changed_download_keeps_the_good_file(tmp_path, small_is_enough):
    write_csv(tmp_path / "retraction_watch.csv", rows(100))
    run(tmp_path, tmp_path)
    good = next((tmp_path / "out").rglob("*.sqlite"))
    before = good.read_bytes()
    assert b"A Person" not in before and b"a note" not in before
    write_csv(tmp_path / "retraction_watch.csv", rows(80))
    with pytest.raises(build_data.BuildError, match="incomplete"):
        run(tmp_path, tmp_path, rows=100)
    assert good.read_bytes() == before and not list((tmp_path / "out").rglob("*.part"))


def test_the_same_download_gives_the_same_bytes(tmp_path, small_is_enough):
    write_csv(tmp_path / "retraction_watch.csv", rows(20))
    run(tmp_path, tmp_path)
    first = next((tmp_path / "out").rglob("*.sqlite")).read_bytes()
    run(tmp_path, tmp_path)
    assert next((tmp_path / "out").rglob("*.sqlite")).read_bytes() == first


def test_the_shipped_files_are_the_recorded_build(capsys):
    build_data.main(["--check"])
    assert capsys.readouterr().out.count("rows") == 4
