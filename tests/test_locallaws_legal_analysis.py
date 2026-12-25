"""The legal plugin's extractors: cited authorities as LAW entities and the Legal analysis stage."""
from types import SimpleNamespace

from core.models.intelligence_models import EntityMention
from core.registries.intelligence_stage_registry import IntelligenceStageRegistry
from core.registries.intelligence_view_registry import IntelligenceViewRegistry
from core.services.intelligence.entities import abbreviation_names
from plugins.locallaws.legal_analysis.analysis import analyze, display_text
from plugins.locallaws.legal_analysis.authorities import LegalAuthorityExtractor

OPINION = [
    "HERRERA v. WYOMING, Supreme Court of the United States, on writ of certiorari.",
    "JUSTICE SOTOMAYOR delivered the opinion of the Court.",
    "The question presented is whether the Crow Tribe's hunting right survived statehood.",
    "Under the doctrine of issue preclusion, a prior judgment forecloses relitigation of an issue.",
    "Here, the Tribe would have understood the word unoccupied to mean free of settlement.",
    "We hold that the treaty right did not expire upon statehood.",
    "Mille Lacs undercut Ward v. Race Horse, 163 U.S. 504 (1896), which we now hold was overruled.",
    "The judgment of the District Court is vacated, and the case is remanded.",
    "JUSTICE ALITO, with whom THE CHIEF JUSTICE, JUSTICE THOMAS, and JUSTICE KAVANAUGH join, dissenting.",
    "Under 25 U.S.C. § 1911 the petitioner and respondent dispute jurisdiction; the dissenting view is remanded.",
    "We conclude that the majority errs.",
]


def rows(texts):
    return [{"artifact_id": f"s{i}", "exact_text": t, "locator": {"page": 0}} for i, t in enumerate(texts)]


def test_authorities_are_found_with_citations_and_without_leading_signals():
    found = {m.surface_text: m for m in LegalAuthorityExtractor().extract(
        "See Herrera v. Wyoming, 587 U.S. 329 (2019); 25 U.S.C. § 1911(a); U.S. Const., Art. I, § 8; the Indian Child Welfare Act.")}
    assert found["Herrera v. Wyoming"].metadata["reporter"] == "587 U.S. 329"
    assert found["Herrera v. Wyoming"].metadata["year"] == "2019"
    assert found["25 U.S.C. § 1911(a)"].metadata["authority_kind"] == "statute"
    assert found["U.S. Const., Art. I, § 8"].metadata["authority_kind"] == "constitution"
    assert found["Indian Child Welfare Act"].metadata["authority_kind"] == "act"
    assert all(m.entity_type == "LAW" and m.metadata["authoritative"] for m in found.values())
    assert found["Herrera v. Wyoming"].metadata["suppress_only"] and "suppress_only" not in found["Indian Child Welfare Act"].metadata
    assert "The Act" not in {m.surface_text for m in LegalAuthorityExtractor().extract("The Act applies. The Treaty too.")}


def test_an_opinion_is_read_into_parts_reasoning_disposition_and_treatment():
    found = analyze(rows(OPINION))
    kinds = [(f.kind, f.metadata.get("opinion")) for f in found]
    assert ("opinion_part", "majority") in kinds and ("issue", "majority") in kinds and ("rule", "majority") in kinds
    assert ("application", "majority") in kinds and ("holding", "majority") in kinds and ("disposition", "majority") in kinds
    dissent = next(f for f in found if f.kind == "opinion_part" and f.metadata["kind"] == "dissent")
    assert dissent.metadata["author"] == "ALITO" and dissent.metadata["joined_by"] == ["The Chief Justice", "THOMAS", "KAVANAUGH"]
    assert ("holding", "dissent") in kinds                      # "We conclude" inside the dissent is the dissent's
    cited = {f.metadata["authority"]: f for f in found if f.kind == "authority"}
    assert display_text(cited["Ward v. Race Horse"]) == "Ward v. Race Horse, 163 U.S. 504 (1896) — overruled"
    assert "25 U.S.C. § 1911" in cited and "HERRERA v. WYOMING" not in cited        # the case itself is not cited


def test_essays_are_not_read_as_opinions():
    assert analyze(rows(["We conclude that the archive is incomplete.", "Under the standard of care, nurses must chart."])) == []


def test_case_names_hide_the_parties_inside_them_but_are_not_entities():
    case = EntityMention("Herrera v. Wyoming", "LAW", sentence_id="s", char_start=0, char_end=18,
                         extractor_id="locallaws.legal_authority", metadata={"authoritative": True, "suppress_only": True})
    act = EntityMention("Indian Child Welfare Act", "LAW", sentence_id="s", char_start=30, char_end=54,
                        extractor_id="locallaws.legal_authority", metadata={"authoritative": True})
    person = EntityMention("Herrera", "PERSON", sentence_id="s", char_start=0, char_end=7)
    others, keyed = abbreviation_names.split([case, act, person])
    assert abbreviation_names.merge(others, keyed) == [act]


def test_plugin_registers_its_stage_view_types_and_extractor_and_joins_presets():
    from core.plugins.papyrus_api import _PluginIntelligenceNamespace
    from core.registries.intelligence_producer_registry import IntelligenceProducerRegistry
    from core.services.intelligence.entity_extractor import EntityExtractorRegistry
    from core.services.intelligence.processing_policy_service import ProcessingPolicyService
    from plugins.locallaws.plugin import Plugin
    producers = IntelligenceProducerRegistry()
    stages = IntelligenceStageRegistry(producer_registry=producers)
    types = {}
    core = SimpleNamespace(intelligence_stage_registry=stages, intelligence_producer_registry=producers,
                           intelligence_view_registry=IntelligenceViewRegistry(), entity_extractor_registry=EntityExtractorRegistry(),
                           artifact_service=SimpleNamespace(register_artifact_type=types.__setitem__), help_service=None)
    Plugin()._register_legal_analysis(SimpleNamespace(intelligence=_PluginIntelligenceNamespace(core, "locallaws", [], [])))
    assert stages.get("locallaws_legal_analysis").default_presets == ["balanced", "deep"]
    assert core.intelligence_view_registry.get("locallaws.case_analysis").label == "Case analysis"
    assert "locallaws.holding" in types and core.entity_extractor_registry.get("locallaws.legal_authority") is not None
    policy = ProcessingPolicyService(stage_registry=stages)
    assert "locallaws_legal_analysis" in policy.stages_for_preset("balanced", "document", settings={}, expand=False)
    assert "locallaws_legal_analysis" not in policy.stages_for_preset("fast", "document", settings={}, expand=False)


def test_the_stage_writes_findings_on_their_sentences_and_replaces_them_on_rerun():
    import sqlite3
    from core.db.intelligence_db import IntelligenceDB
    from core.models.intelligence_models import ArtifactRecord
    from core.models.producer_contract import ProducerContext
    from core.plugins.papyrus_api import _PluginIntelligenceNamespace
    from core.services.intelligence.artifact_service import ArtifactService
    from plugins.locallaws.legal_analysis.producer import LegalAnalysisProducer
    pm = SimpleNamespace(_conn=sqlite3.connect(":memory:", check_same_thread=False))
    pm.db_intelligence = IntelligenceDB(pm)
    pm.db_intelligence.init_tables()
    service = ArtifactService(pm)
    pm.db_intelligence.upsert_artifacts([
        ArtifactRecord(artifact_id=f"s{i}", source_id="src", artifact_type="sentence", exact_text=text,
                       locator={"page": 0, "block_id": f"src_p0_b{i}", "char_start": 0})
        for i, text in enumerate(OPINION)])
    api = _PluginIntelligenceNamespace(SimpleNamespace(artifact_service=service, project_manager=pm), "locallaws", [], [])
    context = ProducerContext(source={"id": "src", "path": "/x.pdf"}, source_id="src", stage="locallaws_legal_analysis",
                              category="document")
    result = LegalAnalysisProducer(api).run(context)
    holdings = service.get_all_artifacts("src", {"artifact_type": "locallaws.holding"})
    assert result.diagnostics["legal_document"] and len(holdings) == 2
    assert {row["parent_artifact_id"] for row in holdings} == {"s5", "s10"}
    assert holdings[0]["metadata"]["display_kind"] == "Holding"
    pm.db_intelligence.upsert_artifacts([ArtifactRecord(artifact_id="s10", source_id="src", artifact_type="sentence",
                                                        exact_text="The dissent adds nothing.", locator={"page": 0})])
    LegalAnalysisProducer(api).run(context)
    current = [r for r in service.get_all_artifacts("src", {"artifact_type": "locallaws.holding"}) if r["status"] == "complete"]
    assert [r["parent_artifact_id"] for r in current] == ["s5"]
