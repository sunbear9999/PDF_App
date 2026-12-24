"""Resolve only unambiguous internal note references within an accession."""
import re

from .filing_sections import containing_section

REF = re.compile(r"\bnotes?\s+(\d{1,3}[a-z]?)\b", re.I)


def resolve_references(blocks, sections):
    note_sections = {s.code: s for s in sections if s.kind == "note"}
    definitions = {s.start for s in note_sections.values()}
    for block in blocks:
        source = containing_section(sections, block.start)
        for match in REF.finditer(block.text):
            code = f"NOTE.{match[1].upper()}"
            if match.start() == 0 and block.start in definitions and source and source.code == code:
                continue
            target = note_sections.get(code)
            yield {"section": source.code if source else "", "note": code,
                   "char_start": block.start + match.start(), "char_end": block.start + match.end(),
                   "text": match[0], "block_start": block.start, "target": target.code if target else "",
                   "target_char_start": target.start if target else None}
