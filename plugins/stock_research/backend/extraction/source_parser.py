"""Papyrus DocumentBlock adapter for opted-in SEC HTML and exhibit sources."""
from core.models.extraction_models import DocumentBlock, ExtractionProvenance

from .filing_sections import containing_section, html_blocks, sections_for
from .filing_signals import BOILERPLATE
from .storage import Archive, PARSER_VERSION

PARSER = "stock_research.sec_html"


def parse_document(path, doc_id, source):
    metadata = source.get("metadata") or {}
    if (metadata.get("archive_provenance") or {}).get("provider") != "sec_edgar":
        return []
    raw = Archive.read(path).decode("utf-8-sig", errors="replace")
    _, blocks, _ = html_blocks(raw)
    sections = sections_for(blocks, str(metadata.get("form_type") or ""), len(raw))
    starts = {section.start: section for section in sections if section.code not in {"DOCUMENT", "COVER"}}
    provenance = ExtractionProvenance(extractor_name="plugin:stock_research.sec_html",
                                      extractor_version=PARSER_VERSION, parser_provider=PARSER, method="layout")
    result = []
    for index, block in enumerate(blocks):
        section = starts.get(block.start) or containing_section(sections, block.start)
        heading = block.start in starts
        structure = {"filing_char_start": block.start, "filing_char_end": block.end,
                     "filing_line": block.line, "filing_raw_start": block.raw_start,
                     "accession_number": metadata.get("accession_number", ""),
                     "item_code": section.code if section else ""}
        if section and section.kind == "note":
            structure["region"] = "notes"
        if BOILERPLATE.search(block.text):
            structure["region"] = "boilerplate"
        result.append(DocumentBlock(
            block_id=f"{doc_id}_sec_{index}", doc_id=doc_id, page_num=None, exact_text=block.text,
            normalized_text=block.text.casefold(), block_type=(
                "heading" if heading else "boilerplate" if structure.get("region") == "boilerplate" else "paragraph"),
            heading_level=(2 if section.kind == "note" else 1) if heading else None,
            provenance=provenance, structure=structure,
        ))
    return result
