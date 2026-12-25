"""The journal and notice data Papyrus ships: right matches, honest non-matches, nothing guessed."""
import json
import os
import shutil
import socket
import sqlite3
from datetime import date

import pytest

from core.evaluation import journal_data as J
from core.evaluation.identifiers import find_issns, name_key, normalize_doi, normalize_issn, split_issns

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUNDLED = os.path.join(ROOT, "assets", J.FOLDER)
WAKEFIELD = "10.1016/s0140-6736(97)11096-0"


@pytest.fixture(scope="module")
def data():
    return J.JournalData(BUNDLED)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("journal data must work without a network")
    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.mark.parametrize("written", [
    WAKEFIELD, "10.1016/S0140-6736(97)11096-0", "https://doi.org/10.1016/S0140-6736(97)11096-0", "doi:10.1016/S0140-6736(97)11096-0.",
    "http://dx.doi.org/10.1016/S0140-6736%2897%2911096-0", "DOI: 10.1016/S0140-6736(97)11096-0),", "  <10.1016/S0140-6736(97)11096-0> "])
def test_every_way_to_write_a_doi_is_the_same_doi(data, written):
    assert normalize_doi(written) == WAKEFIELD
    assert J.paper_status(data.notices(written).items) == J.RETRACTED


@pytest.mark.parametrize("junk", ["", None, "n/a", "10.1016", "arXiv:2101.00001", "doi.org/"])
def test_text_without_a_doi(data, junk):
    assert normalize_doi(junk) == ""
    assert data.notices(junk).status == J.NO_INPUT


def test_issn_check_digit_and_lists():
    assert normalize_issn("0028-0836") == "00280836" and normalize_issn("2434-561x") == "2434561X"
    assert normalize_issn("0028-0837") == "" and normalize_issn("2019-2020") == ""
    assert split_issns("0028-0836, 1476-4687; 0028-0836") == ["00280836", "14764687"]
    assert find_issns("ISSN 0028-0836 (print) in 2019-2020, phone 0036-8075; eISSN: 1476-4687") == ["00280836", "14764687"]


@pytest.mark.parametrize("name,issn", [("Nature", "00280836"), ("Science", "00368075"), ("The Lancet", "01406736"),
                                       ("nature", "00280836"), ("SCIENCE", "00368075")])
def test_well_known_journals_are_themselves(data, name, issn):
    match = data.find_journal(name)
    assert match.status == J.FOUND and issn in match.item.issns
    assert data.find_journal("", [issn]).item == match.item


def test_a_name_never_matches_a_part_of_another(data):
    assert data.find_journal("Natur").status == J.NOT_FOUND
    assert data.find_journal("Journal of Science and Nature of Nowhere").status == J.NOT_FOUND
    assert name_key("The Lancet") == name_key("LANCET") != name_key("Lancet Oncology")


def test_shared_names_are_reported_and_an_issn_settles_them(data):
    match = data.find_journal("Aging")
    assert match.status == J.AMBIGUOUS and match.item is None and len(match.items) > 1
    settled = data.find_journal("Aging", [match.items[0].issn_l])
    assert settled.status == J.FOUND and settled.matched_by == "issn" and settled.item == match.items[0]


def test_an_issn_wins_over_a_wrong_name_and_falls_back_to_the_name(data):
    assert data.find_journal("Science", ["0028-0836"]).item.name == "Nature"
    unknown = data.find_journal("Nature", ["9876-5434"])
    assert unknown.status == J.FOUND and unknown.matched_by == "name"


def test_discontinued_journals_are_kept(data):
    path = os.path.join(BUNDLED, J.FILES["openalex"])
    db = J.open_read_only(path)
    try:
        assert db.execute("SELECT count(*) FROM journal").fetchone()[0] > 170_000
        assert db.execute("SELECT count(*) FROM journal WHERE last_year < 2015").fetchone()[0] > 10_000
    finally:
        db.close()


def test_doaj_membership(data):
    assert data.find_in_doaj("PLOS ONE", ["1932-6203"]).status == J.FOUND
    assert data.find_in_doaj("Nature", ["0028-0836"]).status == J.NOT_FOUND
    assert data.find_in_doaj().status == J.NO_INPUT


def test_reinstated_papers_in_the_bundled_data(data):
    db = J.open_read_only(os.path.join(BUNDLED, J.FILES["retractions"]))
    try:
        dois = [row[0] for row in db.execute("SELECT DISTINCT doi FROM notice WHERE nature = 'reinstatement'")]
        columns = {row[1] for table in ("notice", "reason") for row in db.execute(f"PRAGMA table_info({table})")}
    finally:
        db.close()
    seen = {J.paper_status(data.notices(doi).items) for doi in dois}
    assert J.REINSTATED in seen and J.CLEAR not in seen
    assert columns == {"record_id", "doi", "nature", "date", "notice_doi", "reason_id", "id", "text"}, "no names, no notes"


def notice(nature, day):
    return J.Notice(nature, day, "", "", 1)


@pytest.mark.parametrize("notices,status", [
    ([], J.CLEAR), ([("retraction", "2010-01-01")], J.RETRACTED), ([("correction", "2010-01-01")], J.NOTED),
    ([("expression of concern", "")], J.NOTED), ([("retraction", "2010-01-01"), ("reinstatement", "2011-01-01")], J.REINSTATED),
    ([("reinstatement", "2011-01-01"), ("retraction", "2012-01-01")], J.RETRACTED), ([("reinstatement", "2011-01-01")], J.REINSTATED),
    ([("retraction", "2010-01-01"), ("reinstatement", "2010-01-01")], J.UNCLEAR), ([("retraction", ""), ("reinstatement", "2010-01-01")], J.UNCLEAR),
    ([("retraction", "2010-01-01"), ("correction", "2012-01-01")], J.RETRACTED)])
def test_what_holds_now(notices, status):
    assert J.paper_status([notice(*item) for item in notices]) == status


# --- missing, damaged, empty, old ---------------------------------------------------------------

def make_copy(folder, kind, sql=(), **info):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(str(folder), J.FILES[kind])
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE dataset_info (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    for statement in (*J.TABLES[kind], *sql):
        db.execute(statement)
    table = J.TABLES[kind][0].split()[2]
    facts = {"dataset": kind, "schema_version": J.SCHEMA_VERSION, "key_version": J.KEY_VERSION, "data_date": "2020-01-01",
             "row_count": db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], **info}
    db.executemany("INSERT INTO dataset_info VALUES (?, ?)", [(key, str(value)) for key, value in facts.items()])
    db.commit()
    db.close()
    return path


NOTICE_ROW = "INSERT INTO notice VALUES (1, '10.1000/x', 'retraction', '2019-01-01', '', NULL)"


def test_a_missing_file_is_unavailable_and_not_a_clean_result(tmp_path):
    data = J.JournalData(str(tmp_path))
    assert data.notices(WAKEFIELD).status == J.UNAVAILABLE
    assert data.find_journal("Nature").status == data.find_in_doaj("Nature").status == J.UNAVAILABLE
    assert data.versions() == {"openalex": "", "doaj": "", "retractions": ""}
    assert not os.listdir(tmp_path), "looking must not create files"


@pytest.mark.parametrize("problem", ["empty", "damaged", "schema", "wrong", "short"])
def test_an_unusable_file_is_refused(tmp_path, problem):
    rows = () if problem == "empty" else (NOTICE_ROW,)
    info = {"schema": {"schema_version": 99}, "wrong": {"dataset": "doaj"}, "short": {"row_count": 5000}}.get(problem, {})
    path = make_copy(tmp_path, "retractions", rows, **info)
    if problem == "damaged":
        with open(path, "wb") as handle:
            handle.write(b"not a database" * 100)
    with pytest.raises(J.DataUnavailable):
        J.read_info(path, "retractions")
    assert J.JournalData(str(tmp_path)).notices("10.1000/x").status == J.UNAVAILABLE


def test_a_newer_copy_in_the_users_folder_is_used_and_a_bad_or_older_one_is_not(tmp_path):
    old, new, bad = tmp_path / "old", tmp_path / "new", tmp_path / "bad"
    make_copy(old, "retractions", (NOTICE_ROW,))
    make_copy(new, "retractions", (NOTICE_ROW,), data_date="2099-01-01")
    make_copy(bad, "retractions")
    assert J.JournalData(str(new), BUNDLED).versions()["retractions"] == "2099-01-01"
    bundled = J.JournalData(BUNDLED).versions()["retractions"]
    assert J.JournalData(str(old), BUNDLED).versions()["retractions"] == bundled
    assert J.JournalData(str(bad), BUNDLED).versions()["retractions"] == bundled


def test_old_data_is_called_old(tmp_path):
    make_copy(tmp_path, "retractions", (NOTICE_ROW,))
    data = J.JournalData(str(tmp_path))
    assert data.is_old("retractions", date(2020, 12, 1)) and not data.is_old("retractions", date(2020, 2, 1))


def test_files_open_from_a_read_only_folder_with_an_unusual_name(tmp_path):
    folder = tmp_path / "Prüfung 100% #1"
    folder.mkdir()
    path = folder / J.FILES["doaj"]
    shutil.copy(os.path.join(BUNDLED, J.FILES["doaj"]), path)
    path.chmod(0o444)
    folder.chmod(0o555)
    try:
        assert J.JournalData(str(folder)).find_in_doaj("", ["1932-6203"]).status == J.FOUND
    finally:
        folder.chmod(0o755)


def test_bundled_files_match_their_manifest():
    with open(os.path.join(ROOT, "release", "data_sources.json"), encoding="utf-8") as handle:
        lock = json.load(handle)
    for kind in J.FILES:
        info = J.read_info(os.path.join(BUNDLED, J.FILES[kind]), kind)
        assert info["licence"] == "CC0-1.0" and info["licence_url"].startswith("https://")
        assert (info["data_date"], int(info["row_count"])) == (lock[kind]["data_date"], lock[kind]["rows"])
