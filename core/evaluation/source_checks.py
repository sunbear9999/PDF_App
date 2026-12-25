"""The built-in checks and indicators of a source evaluation.

Three checks look at the document itself and give points. Everything about the journal is an
indicator without points: being listed, cited or known says something about a venue, not whether
this source is right, and a journal that is not listed is simply "not assessed". Only a retraction
that still holds sets the result to zero.
"""
from __future__ import annotations

from typing import List, Tuple

from core.evaluation import journal_data as J
from core.evaluation.identifiers import name_key, normalize_doi, show_issn
from core.registries.source_scoring_registry import BaseScoringMetric, MetricResult, SourceFacts

MET, NOT_MET, INFORMATION, CITES_RETRACTED = "met", "not_met", "information", "cites_retracted"
NOTICES_ID, CITED_ID = "notices", "cited_papers"
MAX_NAMED = 5
NEUTRAL = "This says nothing against the journal."


class _DocumentCheck(BaseScoringMetric):
    yes = no = ""

    def _holds(self, facts: SourceFacts) -> bool:
        raise NotImplementedError

    def assess(self, facts: SourceFacts) -> MetricResult:
        good = self._holds(facts)
        return MetricResult(self.metric_id, self.label, self.max_points if good else 0, self.max_points,
                            (self.yes if good else self.no).format(doi=facts.doi), None, MET if good else NOT_MET)


class MetadataCheck(_DocumentCheck):
    metric_id, label, max_points = "metadata", "File details", 10
    description = "The file states a title, author or program."
    yes, no = "The file carries its own details, such as a title or author.", "The file carries no details about itself."

    def _holds(self, facts):
        return facts.has_meta


class BibliographyCheck(_DocumentCheck):
    metric_id, label, max_points = "structure", "Bibliography", 15
    description = "The document has a list of references."
    yes, no = "A list of references was found.", "No list of references was found."

    def _holds(self, facts):
        return facts.has_references


class DoiCheck(_DocumentCheck):
    metric_id, label, max_points = "doi", "DOI", 15
    description = "A DOI is known, so the document can be identified."
    yes, no = "The DOI is {doi}", "No DOI is known. You can add one below."

    def _holds(self, facts):
        return bool(facts.doi)


class _JournalIndicator(BaseScoringMetric):
    dataset = "openalex"

    def _result(self, facts: SourceFacts, status: str, text: str) -> MetricResult:
        return MetricResult(self.metric_id, self.label, 0, 0, text, facts.data.label(self.dataset), status)

    def _without_answer(self, facts: SourceFacts, status: str) -> MetricResult:
        """The four ways a lookup can end without a single journal, each said for what it is."""
        name = J.NAMES[self.dataset]
        text = {
            J.NO_INPUT: "Not looked up: neither a journal name nor an ISSN is known.",
            J.UNAVAILABLE: f"Not looked up: the {name} data could not be read "
                           f"({facts.data.problems.get(self.dataset, 'unknown reason')}).",
            J.AMBIGUOUS: "Not assessed: several journals share this name. Add the ISSN to tell them apart.",
            J.NOT_FOUND: f"Not assessed: the journal was not found in {name}. {NEUTRAL}"}[status]
        return self._result(facts, status, text)


def _describe(journal: J.Journal) -> str:
    years = f"{journal.first_year}–{journal.last_year}" if journal.first_year and journal.last_year else ""
    details = [journal.publisher, "ISSN " + ", ".join(map(show_issn, journal.issns)) if journal.issns else "",
               f"works from {years}" if years else ""]
    return f"{journal.name} ({'; '.join(filter(None, details))})"


class JournalIdentity(_JournalIndicator):
    metric_id, label = "journal", "Journal"
    description = "Which journal this is, by ISSN or by its whole name."

    def assess(self, facts):
        match = facts.journal_match
        if match.status == J.AMBIGUOUS:
            what = "ISSN" if match.matched_by == "issn" else "name"
            return self._result(facts, match.status, f"Several journals share this {what}, so none was chosen: "
                                + "; ".join(map(_describe, match.items)) + ". Add the ISSN to tell them apart.")
        if match.status == J.NOT_FOUND:
            return self._result(facts, match.status, f"“{facts.journal or ', '.join(map(show_issn, facts.issns))}” was not "
                                f"found under this exact name or ISSN. Abbreviated names are often not found. {NEUTRAL}")
        if match.item is None:
            return self._without_answer(facts, match.status)
        text = f"Matched by {'ISSN' if match.matched_by == 'issn' else 'name'}: {_describe(match.item)}."
        if match.matched_by == "issn" and facts.journal and name_key(facts.journal) != name_key(match.item.name):
            text += f" The document's record calls it “{facts.journal}”; check the ISSN if these are not the same journal."
        return self._result(facts, J.FOUND, text)


class DoajListing(_JournalIndicator):
    metric_id, label, dataset = "doaj", "Listed in DOAJ", "doaj"
    description = "Whether the Directory of Open Access Journals lists it. Only open-access journals can be listed."

    def assess(self, facts):
        known, issns = facts.journal_match, facts.issns
        if not issns and known.item:
            issns = known.item.issns
        if not issns and known.status == J.AMBIGUOUS:
            return self._without_answer(facts, J.AMBIGUOUS)
        match = facts.data.find_in_doaj(facts.journal, issns)
        if match.status == J.NOT_FOUND:
            return self._result(facts, match.status, "Not listed. DOAJ lists only open-access journals that applied, so many "
                                f"established journals are missing. {NEUTRAL}")
        if match.item is None:
            return self._without_answer(facts, match.status)
        entry = match.item
        since = f" since {entry['added'][:10]}" if entry["added"] else ""
        licence = f" Licence stated there: {entry['licence']}." if entry["licence"] else ""
        return self._result(facts, J.FOUND, f"Listed as “{entry['title']}”{since}.{licence} "
                                            "DOAJ checks publishing practice, not single articles.")


class CoreListing(_JournalIndicator):
    metric_id, label = "core_list", "CWTS core list"
    description = "Whether the Leiden ranking centre (CWTS) counts it among its core sources, as reported by OpenAlex."

    def assess(self, facts):
        journal = facts.journal_match.item
        if journal is None:
            return self._without_answer(facts, facts.journal_match.status)
        if journal.is_core:
            return self._result(facts, J.FOUND, "On the list. CWTS uses it to compare universities: international journals "
                                "in fields suited to citation analysis. It is not a quality mark.")
        return self._result(facts, J.NOT_FOUND, "Not on the list. It leaves out many national, humanities and newer "
                            f"journals. {NEUTRAL}")


class CitationFigures(_JournalIndicator):
    metric_id, label = "citation_figures", "Citation figures"
    description = "How often the journal's works are cited, as counted by OpenAlex."

    def assess(self, facts):
        journal = facts.journal_match.item
        if journal is None:
            return self._without_answer(facts, facts.journal_match.status)
        parts = [f"{journal.works:,} works", f"cited {journal.cited_by:,} times"]
        if journal.h_index is not None:
            parts.append(f"h-index {journal.h_index:,}")
        if journal.mean_citedness is not None:
            parts.append(f"2-year mean citedness {journal.mean_citedness:.2f}")
        return self._result(facts, INFORMATION, "OpenAlex counts " + ", ".join(parts) + ". These depend strongly on field, "
                            "size and age. They are not an Impact Factor or a SCImago rank, and give no points.")


def _notice(notice: J.Notice) -> str:
    text = (notice.nature or "notice").capitalize() + (f" of {notice.date}" if notice.date else " (no date)")
    if notice.reason:
        text += f", reason given: {notice.reason}"
    return text + (f" (notice: {notice.notice_doi})" if notice.notice_doi else "")


class PaperNotices(_JournalIndicator):
    metric_id, label, dataset = NOTICES_ID, "Retraction notices", "retractions"
    description = "Retractions, corrections, concerns and reinstatements for this document. A retraction that still holds sets the result to 0."

    def assess(self, facts):
        match = facts.data.notices(facts.doi)
        if match.status == J.NO_INPUT:
            return self._result(facts, match.status, "Not looked up: no valid DOI is known for this document.")
        if match.status == J.UNAVAILABLE:
            return self._without_answer(facts, match.status)
        if match.status == J.NOT_FOUND:
            day = facts.data.info(self.dataset).get("data_date", "an unknown date")
            return self._result(facts, J.CLEAR, f"No notice found for {facts.doi} in data dated {day}. "
                                                "A newer or unrecorded notice is still possible.")
        status = J.paper_status(match.items)
        day = max((found.date for found in match.items if found.nature == "retraction"), default="")
        intro = {J.RETRACTED: f"This paper was retracted{f' on {day}' if day else ''}.", J.REINSTATED: "This paper was reinstated after a retraction.",
                 J.UNCLEAR: "The records disagree on whether the retraction still holds. Check the publisher's page.",
                 J.NOTED: "This paper is not retracted, but notices exist."}[status]
        return self._result(facts, status, f"{intro} {'; '.join(map(_notice, reversed(match.items)))}. DOI checked: {facts.doi}")


class CitedPapers(_JournalIndicator):
    metric_id, label, dataset = CITED_ID, "Cited papers", "retractions"
    description = "Whether papers in the bibliography were retracted. Gives no points and takes none away."

    def assess(self, facts):
        if not facts.citations:
            return self._result(facts, J.NO_INPUT, "Not looked up: no cited papers are known for this document.")
        retracted, noted, checked = self._look_up(facts)
        if checked < 0:
            return self._without_answer(facts, J.UNAVAILABLE)
        text = f"{checked} of {len(facts.citations)} cited papers have a DOI and were looked up. "
        if noted:
            text += f"{noted} of them have a correction, concern or reinstatement. "
        if not retracted:
            status = J.CLEAR if checked else J.NO_INPUT
            return self._result(facts, status, text + ("None is recorded as retracted." if checked else ""))
        more = f" and {len(retracted) - MAX_NAMED} more" if len(retracted) > MAX_NAMED else ""
        return self._result(facts, CITES_RETRACTED, f"{text}Retracted: {len(retracted)} ({'; '.join(retracted[:MAX_NAMED])}"
                            f"{more}). A paper may cite retracted work on purpose, or before it was retracted.")

    @staticmethod
    def _look_up(facts: SourceFacts) -> Tuple[List[str], int, int]:
        retracted, noted, seen = [], 0, set()
        for cited in facts.citations:
            doi = normalize_doi(cited.get("doi"))
            if not doi or doi in seen:
                continue
            match = facts.data.notices(doi)
            if match.status == J.UNAVAILABLE:
                return [], 0, -1
            seen.add(doi)
            status = J.paper_status(match.items)
            if status == J.RETRACTED:
                retracted.append(f"{cited.get('title') or cited.get('citation_key') or 'untitled'}, {doi}")
            elif status != J.CLEAR:
                noted += 1
        return retracted, noted, len(seen)


BUILT_IN = (PaperNotices, MetadataCheck, BibliographyCheck, DoiCheck, JournalIdentity, DoajListing, CoreListing,
            CitationFigures, CitedPapers)
