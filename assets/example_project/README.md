# The example project: how to make, check and replace it

This folder holds the example project that ships with Papyrus. Until it holds a finished one, Papyrus says "not included in this version" and hides the example's tutorial. Nothing else needs changing in the program or the installer: the whole `assets` folder is packaged.

| File | Made by | Contents |
|---|---|---|
| `manifest.json` | You fill in `id`, `version`, `title`, `summary`; `build` adds the rest | Embedding model, versions, document checksums |
| `project.zip` | `build` | An ordinary Papyrus project: the `.pdfproj` file, its search index (`_chroma_db`) and its documents (`_assets`). Extraction results are inside the `.pdfproj` file |
| `objects.json` | You | Names for things the tutorial points at |
| `SOURCES.json` | `build` lists the documents; you fill in the rest | Where each document is from and its licence |
| `NOTICE.txt` | You | Credits, in plain words |

Run all commands in the project's main folder, with its environment active.

## Before you import anything

Put the documents **and** the project in a folder that does not contain your name, for example `/var/tmp/papyrus-example` on Linux or `C:\PapyrusExample` on Windows. (On Linux, not `/tmp`: it is emptied when you restart.)

Papyrus uses a document's first location inside the ids of its results. Those ids cannot be changed later, so a document first added from `/home/yourname/…` keeps your name in it. `validate` refuses such a project, and the only cure is adding the documents again.

Use only documents you may pass on. "Free to read" is not enough: look for a licence such as CC BY, a public-domain statement, or written permission.

## Make it

1. `python -m core.services.example_project init` writes the files to fill in. Fill in `title` and `summary` in `manifest.json`; the Welcome Center shows the summary.
2. Work in the project as usual. Use **one** embedding model throughout, preferably the one AI Setup suggests, because users need the same one for new searches by meaning.
3. Highlight first and process afterwards. Highlights are saved into the PDF, which changes the file; results made before that count as out of date.
   If the project was processed with a version from before 27 December 2026, process its documents again; otherwise its results count as out of date in every copy.
4. Close the project in Papyrus.
5. `python -m core.services.example_project build /var/tmp/papyrus-example/Name.pdfproj` packs and checks it. Your project is only read. Saved chats, prompt traces and your model choices are left out; `--keep-chats` keeps the chats.
6. Fill in `SOURCES.json` and `NOTICE.txt`. Set `may_be_redistributed` to `true` only for documents you have checked.
7. `python -m core.services.example_project validate` until it says "Ready for release".

Each line of the check is a problem, which stops a release, or a warning, which you can accept. It makes a real copy in another folder, opens it, links the documents, reads the index and looks up every named object.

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

It is `core/help/content/walkthroughs/example_project.yaml`; the top of the file explains the steps. Check it with `python -m tools.walkthroughs check core/help/content/walkthroughs/example_project.yaml`, and see your drafts with `PAPYRUS_WALKTHROUGH_DRAFTS=1 python main.py`.

## Replace it in a later version

Change the project (keep your original; do not edit `project.zip`), raise `version` in `manifest.json`, then build and validate again. People keep the copies they have. "Make another copy" and "Start over" give them the new version.

Check again before every release, because a newer Papyrus may process documents differently. `validate` then warns that some results are from an older version. They stay readable, but Papyrus calls them out of date. To avoid that, process the documents again and rebuild.

The search index is made to be opened on another system, but opening one built on Linux in Windows has not been tested yet. If Windows cannot read it, Papyrus sets it aside and offers to index again; everything else keeps working.
