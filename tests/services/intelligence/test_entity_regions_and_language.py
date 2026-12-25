from core.models.extraction_models import DocumentBlock
from core.models.intelligence_models import EntityMention
from core.registries.pattern_detector_registry import PatternDetectorRegistry
from core.services.extraction.language_id import LanguageIdentifier, foreign_spans
from core.services.extraction.sentence_segmentation_service import SentenceSegmentationService
from core.services.intelligence.entities.language_gate import document_language, gate
from core.services.intelligence.entities.surfaces import eligible, region


def _identifier():
    registry = PatternDetectorRegistry()
    registry.seed_builtin_packs()
    return LanguageIdentifier(registry)


def test_language_vote_and_abstention():
    identify = _identifier().detect
    assert identify("The court held that the statute was not applied to the tribe in this case.")[0] == "en"
    assert identify("Le gouvernement du Canada et la province de l’Ontario sont des partenaires.")[0] == "fr"
    assert identify("Ua hele mai ka poe o Hilo i ka aha a ua ike lakou i keia mea.")[0] == "haw"
    assert identify("Short line.")[0] == "und"


def test_unknown_word_runs_mark_foreign_stretches():
    english = {"the", "people", "unwilling", "to", "deliver", "tribute", "maya"}
    text = "a Maya people unwilling to deliver tribute (manan uinicob ti kuchi yolob u kube)"
    spans = foreign_spans(text, lambda word: word.casefold() in english)
    assert spans and text[spans[0][0]:].startswith("manan")
    assert foreign_spans(text, None) == []


def _row(key, text, block_type="paragraph"):
    return {"storage_ref_id": key, "exact_text": text, "metadata": {"block_type": block_type}}


def _ner(surface, sentence, text):
    start = text.index(surface)
    return EntityMention(surface, "PERSON", sentence_id=sentence, char_start=start, char_end=start + len(surface),
                         extractor_id="general_ner")


def test_model_labels_are_not_trusted_in_another_language_but_repeated_names_survive_untyped():
    texts = {f"s{i}": f"Ua hele mai ka poe i ka aha o Hilo a ua ike lakou i keia mea {i}." for i in range(6)}
    rows = [_row(key, text) for key, text in texts.items()]
    mentions = [_ner("Ua", key, text) for key, text in texts.items()] + [_ner("Hilo", "s1", texts["s1"]),
                                                                         _ner("Hilo", "s2", texts["s2"])]
    kept = gate(mentions, rows, _identifier(), "en", None)
    assert [(m.surface_text, m.entity_type) for m in kept] == [("Hilo", "UNKNOWN"), ("Hilo", "UNKNOWN")]
    assert kept[0].metadata["ner_label"] == "PERSON" and kept[0].metadata["type_unresolved"]


def test_english_text_keeps_model_labels():
    text = "The governor of the territory met Pinkham in the capital of the islands yesterday."
    kept = gate([_ner("Pinkham", "s1", text)], [_row("s1", text)], _identifier(), "en", None)
    assert [(m.surface_text, m.entity_type) for m in kept] == [("Pinkham", "PERSON")]


def test_document_language_needs_agreement():
    assert document_language(["haw"] * 5 + ["en"]) == "haw"
    assert document_language(["haw"] * 3 + ["en"] * 3) == "und"
    assert document_language(["haw"] * 3) == "und"


def test_notes_captions_and_tables_are_mention_regions_listings_are_not():
    assert region(_row("a", "x", "endnote")) == "note"
    assert region(_row("a", "x", "caption")) == "caption"
    assert region(_row("a", "x", "bibliography")) is None
    assert region({"metadata": {"block_type": "paragraph", "structure": {"region": "contents"}}}) is None
    assert eligible(_row("a", "x", "footnote")) and not eligible(_row("a", "x", "heading"))


def test_endnotes_are_segmented_into_sentences():
    text = "1. Lockhart 1992: 176. On the cah see Farriss."
    block = DocumentBlock("d_p0_b1", "d", 0, "endnote", text, text)
    assert [s["text"] for s in SentenceSegmentationService().segment([block], "d")]


def test_multiword_names_keep_their_label_in_another_language():
    text = "Rua Ovídio Pires de Campos, Instituto de Psiquiatria, São Paulo, Brasil, com o apoio da equipe."
    english = [_row(f"e{i}", "The court held that the statute was not applied to the tribe in this case.")
               for i in range(5)]
    rows = [_row("s1", text)] + english
    kept = gate([_ner("Instituto de Psiquiatria", "s1", text), _ner("Rua", "s1", text)], rows, _identifier(), "en", None)
    assert [(m.surface_text, m.entity_type) for m in kept] == [("Instituto de Psiquiatria", "PERSON")]
    assert kept[0].metadata["language_untrusted"]
    alone = gate([_ner("Instituto de Psiquiatria", "s1", text)], [_row("s1", text)] * 6, _identifier(), "en", None)
    assert alone == []                       # a Portuguese document: the English model is not trusted
    hawaiian = "Ua hele mai ka poe i ka aha o Hilo a ua ike lakou i keia mea nui."
    assert gate([_ner("Ka Poe", "s2", hawaiian.replace("ka poe", "Ka Poe"))],
                [_row("s2", hawaiian.replace("ka poe", "Ka Poe"))], _identifier(), "en", None) == []


def test_sentences_do_not_copy_block_line_geometry():
    text = "One sentence here. Another sentence there."
    block = DocumentBlock("d_p0_b1", "d", 0, "paragraph", text, text)
    block.structure = {"line_rects": [[0, 0, 1, 1]] * 1000, "region": "body"}
    for sentence in SentenceSegmentationService().segment([block], "d"):
        assert sentence["structure"] == {"region": "body"}
