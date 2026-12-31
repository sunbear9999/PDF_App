"""The checks a finished build runs on itself notice what they are meant to notice."""
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from PySide6.QtWidgets import QApplication

import example_project_helpers as helpers
from core import selfcheck, selfcheck_install, selfcheck_learning
from core.help import walkthrough_registry
from core.registries import release_availability

APP = QApplication.instance() or QApplication([])
ROOT = Path(__file__).resolve().parents[2]


def test_installing_cancelling_and_replacing_work(tmp_path):
    from core.services.intelligence import model_download
    host = model_download.HOST
    told = selfcheck_install.install_check(str(tmp_path))
    assert told.count(";") == 4 and model_download.HOST == host


def test_a_build_that_accepts_a_broken_model_fails(tmp_path, monkeypatch):
    from core.services.intelligence import model_dependency_service
    monkeypatch.setattr(model_dependency_service, "validate_model", lambda _spec: (True, ""))
    with pytest.raises(RuntimeError, match="does not run was accepted"):
        selfcheck_install.install_check(str(tmp_path))


def test_a_build_whose_cancel_does_nothing_fails(tmp_path, monkeypatch):
    from core.utils import cancellation, resumable_download
    monkeypatch.setattr(selfcheck_install, "until", lambda ready, _wait=selfcheck_install.until: _wait(ready, 3))
    monkeypatch.setattr(cancellation, "is_cancelled", lambda _check=None: False)
    monkeypatch.setattr(resumable_download, "STALL_SECONDS", 4)
    with pytest.raises(RuntimeError, match="nothing happened|cancelling took"):
        selfcheck_install.install_check(str(tmp_path))


def test_the_released_lessons_are_complete(monkeypatch):
    monkeypatch.setenv(walkthrough_registry.DRAFTS_ENV, "1")        # a developer's setting changes nothing
    monkeypatch.setenv(release_availability.ENV, "analysis_mode=on")
    assert "tutorials" in selfcheck_learning.learning_check()


def test_a_reachable_draft_or_hidden_feature_stops_the_release(monkeypatch):
    monkeypatch.setattr(walkthrough_registry, "published", lambda spec: spec)
    monkeypatch.setattr(walkthrough_registry.WalkthroughRegistry, "example_included", lambda: True, raising=False)
    with pytest.raises(RuntimeError, match="a draft can be reached"):
        selfcheck_learning.learning_check()


def test_a_published_lesson_may_not_lead_to_an_unfinished_one():
    pages, tutorials, capabilities = selfcheck_learning._load()
    lesson = tutorials.get("core.walkthrough.find_your_way")
    unfinished = replace(lesson, id="core.walkthrough.unfinished", status="draft")
    step = replace(lesson.steps[-1], tip="Next: [more](tutorial:core.walkthrough.unfinished), [page](topic:no.page)")
    tutorials._specs.update({lesson.id: replace(lesson, steps=[*lesson.steps[:-1], step]), unfinished.id: unfinished})
    told = "; ".join(selfcheck_learning.learning_problems(pages, tutorials, capabilities))
    assert "leads to 'core.walkthrough.unfinished'" in told and "missing page 'no.page'" in told


def test_missing_links_are_named():
    pages, tutorials, capabilities = selfcheck_learning._load()
    page = pages.get("core.papyrus.overview")
    page.body += " [gone](topic:no.such.page) [gone](tutorial:no.such.tutorial)"
    page.capabilities = ["no.such.feature"]
    lesson = tutorials.get("core.walkthrough.find_your_way")
    tutorials._specs[lesson.id] = replace(lesson, prerequisites=["no.such.lesson"])
    found = "; ".join(selfcheck_learning.learning_problems(pages, tutorials, capabilities))
    for name in ("no.such.page", "no.such.tutorial", "no.such.feature", "no.such.lesson"):
        assert name in found


def test_an_example_made_elsewhere_is_checked(tmp_path):
    folder = helpers.make_bundle(tmp_path)
    assert "1 vectors of 8 numbers" in selfcheck._example_project(str(folder))
    (folder / "project.zip").write_bytes(b"")
    with pytest.raises(Exception):
        selfcheck._example_project(str(folder))
    with pytest.raises(Exception):
        selfcheck._example_project(str(tmp_path / "missing"))


def test_the_windows_workflow_runs_them():
    jobs = yaml.safe_load((ROOT / ".github/workflows/windows.yml").read_text(encoding="utf-8"))["jobs"]
    made = [step for step in jobs["linux-example"]["steps"] if step.get("uses", "").startswith("actions/upload")]
    fetched = [step for step in jobs["installer"]["steps"] if step.get("uses", "").startswith("actions/download")]
    assert jobs["installer"]["needs"] == "linux-example" and made[0]["with"]["name"] == fetched[0]["with"]["name"]
    check = next(step["run"] for step in jobs["installer"]["steps"] if "--self-check" in step.get("run", ""))
    assert fetched[0]["with"]["path"] in check
