"""Ground SEC excerpts in Papyrus artifacts without replacing source text."""
from collections import defaultdict

from core.models.intelligence_models import ArtifactRecord, EntityMention

from .filing_sections import clean, containing_section
from .filing_signals import names_in
from .storage import PARSER_VERSION, digest

EXCERPT = "stock_research.filing_excerpt"
SIGNAL = "stock_research.filing_signal"
TYPES = (EXCERPT, SIGNAL)
SNIPPET_CHARS = 1800
BATCH_SIZE = 200


def _canonical_locations(blocks):
    locations = defaultdict(list)
    for row in blocks:
        exact = row.get("exact_text") or ""
        locator = row.get("locator") or {}
        if exact and locator.get("block_id"):
            locations[clean(exact)].append((row, exact))
    return locations


def locate(block, locations):
    raw = {"filing_char_start": block.start, "filing_char_end": block.end,
           "raw_start": block.raw_start, "line": block.line}
    if block.block_id:
        return {**raw, "block_id": block.block_id, "page": block.page}, ""
    candidates = locations.get(block.text, ())
    if len(candidates) > 1:
        indexed = [candidate for candidate in candidates
                   if (candidate[0].get("metadata") or {}).get("filing_char_start") == block.start]
        if indexed:
            candidates = indexed
    if len(candidates) != 1:
        return raw, ""
    row, exact = candidates[0]
    if exact != block.text:
        return raw, ""
    loc = row["locator"]
    return {**raw, "block_id": loc["block_id"], "page": loc.get("page"),
            "char_start": 0, "char_end": len(exact)}, row["artifact_id"]


def make_excerpts(source, accession, ticker, blocks, sections, signals, canonical):
    locations = _canonical_locations(canonical)
    tagged = defaultdict(set)
    for signal in signals:
        tagged[signal["block_start"]].add(signal["kind"])
    excerpts, anchors = [], {}
    words = 0
    for block in blocks:
        section = containing_section(sections, block.start)
        kind = section.kind if section else "document"
        loc, evidence = locate(block, locations)
        text = block.text[:SNIPPET_CHARS]
        if loc.get("char_end") is not None and len(text) != len(block.text):
            loc["char_end"] = len(text)
        metadata = {"accession_number": accession, "ticker": ticker, "item_code": section.code if section else "",
                    "section_kind": kind, "signal_tags": sorted(tagged[block.start]), "word_offset": words,
                    "region": "notes" if kind == "note" else "body", "evidence_artifact_id": evidence,
                    "full_text_hash": digest(block.text)}
        artifact = _artifact(source, EXCERPT, block.start, text, loc, section, metadata)
        receipts = {"artifact_id": artifact.artifact_id, "source_id": source["id"],
                    "section": section.code if section else "", "locator": loc, "quote": text}
        anchors[block.start] = receipts
        if "boilerplate" not in tagged[block.start]:
            excerpts.append(artifact)
        words += len(block.text.split())
    return excerpts, anchors


def _artifact(source, kind, identity, text, locator, section, metadata, **kwargs):
    return ArtifactRecord(
        artifact_id=ArtifactRecord.stable_id(source["id"], kind, "stock_filing", str(identity)),
        source_id=source["id"], source_path=source["path"], source_type=source["source_type"],
        artifact_type=kind, storage_ref_type="stock_filing", storage_ref_id=str(identity),
        exact_text=text, normalized_text=text.casefold(), locator=locator,
        section_path=[section.code, section.title] if section else [],
        metadata=metadata, created_by="plugin:stock_research", extractor_name="stock_filing",
        extractor_version=PARSER_VERSION, **kwargs,
    )


def signal_artifacts(source, accession, signals, anchors, sections, encode):
    for signal in signals:
        start, end = signal["char_start"], signal["char_end"]
        section = containing_section(sections, start)
        anchor = anchors[signal["block_start"]]
        loc = dict(anchor["locator"], filing_char_start=start, filing_char_end=end)
        if loc.get("char_start") is not None:
            loc.update(char_start=start - signal["block_start"], char_end=end - signal["block_start"])
        identity = f"{signal['kind']}:{start}:{end}"
        metadata = encode({**signal, "accession_number": accession, "evidence_artifact_id": anchor["artifact_id"]})
        artifact = _artifact(source, SIGNAL, identity, signal["text"], loc, section, metadata,
                             parent_artifact_id=anchor["artifact_id"])
        yield artifact, {**signal, "id": artifact.artifact_id, "locator": loc}


class FilingEntities:
    id = "stock_research.filing_entities"
    version = PARSER_VERSION
    entity_types = ["PERSON", "ORG"]
    layer = 35

    def __init__(self, eligible):
        self.eligible = eligible

    def applies_to_source(self, source_id):
        return bool(source_id and self.eligible(source_id))

    def extract_batch(self, texts, contexts):
        allowed = bool(contexts and self.eligible(contexts[0].doc_id))
        return [self._mentions(text) if allowed else [] for text in texts]

    def extract(self, text, context):
        return self._mentions(text) if self.eligible(context.doc_id) else []

    def _mentions(self, text):
        return [EntityMention(name.name, "PERSON" if name.entity_type == "person" else "ORG",
                              char_start=name.start, char_end=name.end,
                              extractor_id=self.id, metadata={"filing_role": name.kind})
                for name in names_in(text)]
