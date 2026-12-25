Journal and retraction data in Papyrus

openalex_journals.sqlite   OpenAlex, https://openalex.org/ (OurResearch)
doaj_journals.sqlite       Directory of Open Access Journals, https://doaj.org/
retraction_watch.sqlite    Retraction Watch database, https://gitlab.com/crossref/retraction-watch-data
                           (Crossref and Retraction Watch)

All three are published under CC0 1.0, a dedication to the public domain
(https://creativecommons.org/publicdomain/zero/1.0/). Licence statements:
  https://openalex.s3.amazonaws.com/LICENSE.txt
  https://doaj.org/terms/  (journal metadata)
  https://www.crossref.org/documentation/retrieve-metadata/

Each file says in its table "dataset_info" which version it holds, from what day, with which checksum
the original was read, and under which licence.

What was changed: the files are selections. OpenAlex: journals, conference series and book series with an
ISSN, including those that ended, and without abstracts, topics or works. DOAJ: titles, ISSNs, publisher,
licence and date added. Retraction Watch: DOI, kind, date and reason of each notice; author names,
institutions and free-text notes were left out, and so were notices without a DOI.

What the data does not say: a journal that is missing here is not a bad journal. The citation figures are
OpenAlex's own; they are not Impact Factors and not SCImago ranks. The mark "is_core" comes from OpenAlex and
follows the core sources of CWTS, Leiden University. None of these organisations endorses Papyrus.

Newer data without a new Papyrus version: put a newer file of the same name in the folder "journal_data"
inside your Papyrus data folder and restart. Papyrus uses the newest valid file.
