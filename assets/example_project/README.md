# The example project: how to make, check and replace it

This folder holds the example project that ships with Papyrus. Until it holds a finished one, Papyrus says "not included in this version" and hides the example's tutorial. Nothing else needs changing in the program or the installer: the whole `assets` folder is packaged.

| File | Made by | Contents |
|---|---|---|
| `manifest.json` | You fill in `id`, `version`, `title`, `summary`; `build` adds the rest | Embedding model, versions, document checksums |
| `project.zip` | `build` | An ordinary Papyrus project: the `.pdfproj` file, its search index (`_chroma_db`) and its documents (`_assets`). Extraction results are inside the `.pdfproj` file |
| `objects.json` | You | Names for things the tutorial points at |
| `SOURCES.json` | `build` lists the documents; you fill in the rest | Where each document is from and its license |
| `NOTICE.txt` | You | Credits, in plain words |
| `questions.json` | You write the questions; `ask --record` adds the results | Questions that the Windows check asks again |

Run all commands in the project's main folder, with its environment active.

## Before you start

Use only documents you may pass on. "Free to read" is not enough: look for a license such as CC BY, a public-domain statement, or written permission.

Your own folder names do not matter. `prepare` and `build` work on copies, give the documents short names, and replace your folders everywhere: in the project, its search index and its saved history. `validate` refuses a bundle that still contains one.

## Make it

1. `python -m core.services.example_project init` writes the files to fill in. Fill in `title` and `summary` in `manifest.json`; the Welcome Center shows the summary.
2. Work in the project as usual. Use **one** embedding model throughout, preferably the one AI Setup suggests, because users need the same one for new searches by meaning.
3. Highlight first and process afterwards. Highlights are saved into the PDF, which changes the file; results made before that count as out of date.
   If the project was processed with a version from before 27 December 2026, process its documents again; otherwise its results count as out of date in every copy.
   Process with what the released program has: only the bundled plugin (Zotero), and without the optional spaCy language model. Otherwise the results differ from what users can make, and count as out of date for them.
4. Close the project in Papyrus.
5. `python -m core.services.example_project propose Name.pdfproj /another/folder` writes `documents.json` there: title, authors, year, DOI and license as each document states them, and a short file name. Correct the list by hand (files often name only the first author; put `;` between authors) and set `"checked"` to `true` at the top.
6. `python -m core.services.example_project prepare Name.pdfproj /another/folder`, with the same folder, makes a copy there with those names and details. Your project is only read.
7. `python -m core.services.example_project build /another/folder/Name.pdfproj` packs and checks the copy. Saved chats, prompt traces and your model choices are left out; `--keep-chats` keeps the chats.
8. Fill in `SOURCES.json` and `NOTICE.txt`. `licence_proof` says where the license is stated, for example "page 1". Set `may_be_redistributed` to `true` only for documents you have checked. Each entry holds the checksum of its document, so an entry cannot stand for a changed file.
9. `python -m core.services.example_project validate` until it says "Ready for release".

10. `python -m core.services.example_project ask --record` asks the questions in `questions.json` with your embedding model (Ollama must be running) and stores what they find. Do this after every build. `ask` alone compares.

Each line of the check is a problem, which stops a release, or a warning, which you can accept. It makes a real copy in another folder, opens it, links the documents, looks up every named object, and checks that every passage is in the search index. File names must also be allowed on Windows and short enough for it.

`project.zip` must stay below 95 MB, because GitHub refuses larger files.

## Name things for the tutorial

`python -m core.services.example_project objects Name.pdfproj` lists what can be named, with ids. Add a word to search, or `--kind card`. Then write in `objects.json`:

```json
{
  "main-claim": {"kind": "card", "id": "the id from the list", "label": "the main claim"}
}
```

| Kind | What it is | What "Show …" does |
|---|---|---|
| `document` | A source | Opens it |
| `highlight` | A highlight or annotation | Opens the document there |
| `card` | A claim, concept or piece of evidence on a board | Opens the board and selects the card |
| `link` | A connection between cards | Selects the card it starts from |
| `extracted` | A passage, claim or citation found by processing | Opens the document there |
| `entity` | A person, organization, place or concept | Opens it in the Intelligence Dock |

Ids are the same in every copy, on every system. A name uses small letters, digits, `-` and `_`. The label completes the button text "Show …".

After changing `objects.json`, run `validate`; you do not need to build again. Processing a document again can replace results and their ids; `validate` then names what is gone.

## Write the tutorial

It has four parts in `core/help/content/walkthroughs/`: `example_project.yaml` (the core, no models needed), `example_look_wider.yaml`, `example_new_literature.yaml` and `example_write_up.yaml`. The top of `research_walkthrough.yaml` explains the fields. Check them with `python -m tools.walkthroughs check`, and see them by opening the example with `python main.py`: from the source folder, parts that are drafts are shown too, marked "(draft)". You can also edit them with `python main.py --edit-help`.

All four are published. To hide them again while you rework them, put `status: draft` near the top of **all four at once**, because each part links to the next. `tests/gui/test_example_tutorial.py` plays them to the end on this example; run it after changing steps or names.

## Replace it in a later version

Change the project (keep your original; do not edit `project.zip`), raise `version` in `manifest.json`, then build and validate again. People keep the copies they have. "Make another copy" and "Start over" give them the new version.

Check again before every release, because a newer Papyrus may process documents differently. `validate` then warns that some results are from an older version. They stay readable, but Papyrus calls them out of date. To avoid that, process the documents again and rebuild.

The search index is made to be opened on another system. `build` records twelve searches with how close their results are, and `validate` repeats them; the Windows workflow runs `validate` in the packaged program, so it shows whether the index works there. A second Windows job installs Ollama with the same model and asks `questions.json` there, without indexing again. Neither has run yet. If Windows cannot read it, Papyrus sets it aside and offers to index again; everything else keeps working.
