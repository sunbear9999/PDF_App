"""KeySpecs and hover descriptions for the Methodology Library and grounded Brainstorm."""
from __future__ import annotations

from typing import Dict, List

SCOPE = "methodology"

# (action_id, label, scope, description, default_key)
_SPECS = (
    ("methodology.open_library", "Open Methodology Library", "global",
     "Open the library of research-methods books and the profiles that use them.", ""),
    ("methodology.toggle_grounding", "Toggle Methods Guidance", SCOPE,
     "Turn guidance from the methods books on or off for Brainstorm answers.", ""),
    ("methodology.toggle_evidence", "Toggle Project Evidence", SCOPE,
     "Also search this project's sources for Brainstorm answers.", ""),
    ("methodology.add_documents", "Add Methodology Documents", SCOPE,
     "Copy PDF, EPUB, Word, HTML or text files into the Methodology Library.", ""),
    ("methodology.search", "Search Inside Methodology Library", SCOPE,
     "Search the text of every library document.", "Ctrl+F"),
    ("methodology.new_profile", "New Methodology Profile", SCOPE, "Make an empty profile.", ""),
    ("methodology.export_profile", "Export Methodology Profile", SCOPE,
     "Save the selected profile as a Papyrus pack (.ppack).", ""),
    ("methodology.import_profile", "Import Methodology Profiles", SCOPE,
     "Bring in profiles from a Papyrus pack (.ppack).", ""),
)

TIPS: Dict[str, str] = {
    "methodology.toggle_grounding": "Papyrus works out what kind of research help you need, finds passages in your methods "
                                    "books, and answers from them with checked citations.",
    "methodology.toggle_evidence": "Also give the answer passages from this project's sources (marked P1, P2…), kept apart "
                                   "from the methods books (M1, M2…).",
}


def methodology_key_specs(spec_class) -> List:
    return [spec_class(*spec) for spec in _SPECS]
