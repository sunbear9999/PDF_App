"""The help pages say true things, link to things that exist, and can be found."""
from __future__ import annotations

import ast
import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.help import markup
from core.help.categories import CATEGORIES
from core.help.content_loader import load_builtin_topics, load_topics_from_file
from core.help.help_registry import HelpRegistry
from core.help.models import HelpTopic
from core.help.walkthrough_loader import WALKTHROUGHS_DIR
from core.help.walkthrough_registry import WalkthroughRegistry

ROOT = Path(__file__).resolve().parents[3]
NOT_TRUE_ANY_MORE = re.compile(r"\bclaude\b|gpt-?4|openai|elevenlabs|crossref|picsum|random photo|pipeline models|\bjcr\b|"
                               r"scimago|predatory|other-docks menu|import/validate|anthropic", re.IGNORECASE)
WRITTEN_BY_THE_SYSTEM = {"Run as administrator"}

QUESTIONS = {
    "install ollama": "core.setup.", "which model should I choose": "core.setup.", "ai model": ("core.setup.", "core.llm."),
    "do I need AI": ("core.setup.", "core.papyrus.", "core.llm."), "embeddings": "core.setup.", "gliner": "core.setup.",
    "geonames": "core.setup.", "uninstall a model": "core.setup.", "download failed": "core.",
    "scan": "core.ocr", "scanned pdf": "core.ocr", "scaned pdf": "core.ocr", "tesseract": "core.",
    "read aloud": "core.tts", "text to speech": "core.tts", "transcribe video": "core.",
    "add a pdf": "core.documents", "import epub": "core.documents", "drag and drop": "core.",
    "move a project to another computer": "core.project", "backup": "core.project", "where are my files saved": "core.",
    "missing files": "core.project", "project is locked": "core.",
    "highlight": "core.", "sticky note": "core.", "scratchpad": "core.notes", "to-do list": "core.todo",
    "find evidence": "core.", "search finds nothing": "core.", "argument map": "core.workspace", "connect cards": "core.workspace",
    "contradictions": "core.", "timeline": "core.intelligence", "wrong entity type": "core.intelligence",
    "methodology": "core.methodology", "brainstorm": "core.", "chat ignores my source": "core.",
    "citation style": "core.citations", "bibliography": "core.citations", "zotero": "core.zotero", "essay": "core.",
    "share templates": "core.packs", "plugin internet": "core.", "privacy": "core.privacy",
    "keyboard shortcuts": "core.", "antivirus": "core.", "retracted paper": "core.sources",
}


@pytest.fixture(scope="module")
def topics():
    registry = HelpRegistry()
    load_builtin_topics(registry)
    return registry


@pytest.fixture(scope="module")
def tutorials():
    registry = WalkthroughRegistry()
    registry.load_folder(WALKTHROUGHS_DIR)
    return registry


def test_every_page_loads_and_has_the_basics(topics):
    pages = topics.all_topics()
    written = sum(path.read_text(encoding="utf-8").count("\n- id:") + path.read_text(encoding="utf-8").startswith("- id:")
                  for path in (ROOT / "core/help/content/topics").glob("*.yaml"))
    assert len(pages) >= written > 0
    for page in pages:
        assert page.title and page.summary and page.body.strip(), page.id
        assert page.level in ("beginner", "advanced"), page.id
        assert not re.match(r"#\s", page.body.strip()), f"{page.id} repeats its title"


def test_categories_in_order(topics):
    assert tuple(name for name, _ in topics.contents()) == CATEGORIES
    assert all(page.subcategory for page in topics.listed())


def test_old_ids_still_open(topics):
    shown = subprocess.run(["git", "show", "e440789:core/help/content/help_topics.json"], cwd=ROOT, capture_output=True)
    if shown.returncode:
        pytest.skip("needs the project's history")
    old = json.loads(shown.stdout)
    old = old if isinstance(old, list) else old["topics"]
    # Pages of features that this release leaves out have no replacement.
    left_out = ("core.slides.", "core.blueprint.", "core.analysis.", "core.research_agent.", "core.workflow.")
    assert [row["id"] for row in old if topics.get(row["id"]) is None and not row["id"].startswith(left_out)] == []


def test_no_page_speaks_of_a_feature_that_is_left_out():
    removed = re.compile(r"blueprint|opendeck|slideshow|research agent|custom tools?\b|analysis (mode|template)|bias lab|"
                         r"workflow step|extract claims|web companion", re.IGNORECASE)
    content = ROOT / "core/help/content"
    found = [(path.name, hit.group()) for path in sorted(content.rglob("*.*")) if path.suffix in (".yaml", ".json")
             for hit in removed.finditer(path.read_text(encoding="utf-8"))]
    assert found == []


def test_links_lead_somewhere(topics, tutorials):
    from core.registries.capability_registry import CapabilityRegistry
    from core.registries.intelligence_stage_registry import builtin_stage_specs
    from core.registries.release_availability import RELEASE
    from core.services.system.capability_builtins import register_builtin_capabilities
    capabilities = CapabilityRegistry()
    register_builtin_capabilities(capabilities, SimpleNamespace(all=builtin_stage_specs))
    broken = []
    for page in topics.all_topics():
        broken += [(page.id, other) for other in page.related_topics if topics.get(other) is None]
        broken += [(page.id, name) for name in page.tutorial_ids if tutorials.get(name) is None]
        broken += [(page.id, name) for name in page.capabilities if capabilities.get(name) is None]
        broken += [(page.id, page.release)] if page.release and page.release not in RELEASE else []
        for scheme, target in markup.LINK.findall(page.body):
            if scheme not in markup.SCHEMES:
                broken.append((page.id, scheme))
            elif scheme == "topic" and topics.get(target) is None or scheme == "tutorial" and tutorials.get(target) is None:
                broken.append((page.id, target))
    assert broken == []


def test_nothing_stale(topics):
    found = {page.id: NOT_TRUE_ANY_MORE.findall(f"{page.title} {page.summary} {page.body}")
             for page in topics.all_topics()}
    assert {name: hits for name, hits in found.items() if hits} == {}


def _interface_text() -> str:
    texts = []
    for folder in ("gui", "core", "plugins"):
        for path in (ROOT / folder).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    texts.append(node.value.replace("&&", "&"))
    return "\n".join(texts)


def test_names_of_buttons_exist_in_the_app(topics):
    interface = _interface_text()
    wrong = {(page.id, label) for page in topics.all_topics() for label in markup.UI_LABEL.findall(page.body)
             if label not in interface and label not in WRITTEN_BY_THE_SYSTEM}
    wrong |= {(path.name, label) for path in Path(WALKTHROUGHS_DIR).glob("*.yaml")
              for label in markup.UI_LABEL.findall(path.read_text(encoding="utf-8")) if label not in interface}
    assert wrong == set()


@pytest.mark.parametrize("question", QUESTIONS)
def test_real_questions_find_their_page(topics, question):
    wanted = QUESTIONS[question]
    found = [page.id for page in topics.search(question)[:3]]
    assert any(name.startswith(wanted) for name in found), found


def test_field_tips_open_by_id_but_are_not_listed(topics):
    tips = [page for page in topics.all_topics() if page.id.startswith("core.intelligence.field.")]
    assert len(tips) > 30 and not any(topics.is_listed(page) for page in tips)


def test_a_broken_file_or_page_is_skipped(tmp_path):
    registry = HelpRegistry()
    (tmp_path / "bad.yaml").write_text("- id: [unclosed", encoding="utf-8")
    (tmp_path / "half.yaml").write_text("- {id: a.one, nonsense: 1}\n- {id: a.two, title: T, summary: S, category: Mine, body: B}\n",
                                        encoding="utf-8")
    assert load_topics_from_file(str(tmp_path / "bad.yaml"), registry, "demo") == 0
    assert load_topics_from_file(str(tmp_path / "half.yaml"), registry, "demo") == 1
    page = registry.get("a.two")
    assert (page.plugin_id, page.category, page.subcategory) == ("demo", CATEGORIES[-1], "Plugins")
    registry.remove_plugin_topics("demo")
    assert registry.search("T") == [] and len(registry) == 0


def test_pages_cannot_carry_yaml_code(tmp_path):
    registry = HelpRegistry()
    (tmp_path / "x.yaml").write_text("- !!python/object/apply:os.system ['true']\n", encoding="utf-8")
    assert load_topics_from_file(str(tmp_path / "x.yaml"), registry) == 0


def test_replaced_ids_and_order():
    registry = HelpRegistry()
    registry.register(HelpTopic(id="n", title="New", summary="s", body="b", category=CATEGORIES[0], replaces=["o"]))
    assert registry.get("o").id == "n" and registry.get("missing") is None
