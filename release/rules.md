# Release rules

Applies to `main.spec`, `release/`, `installer.py`, `.github/workflows/`, `LICENSE` and `THIRD_PARTY_NOTICES.txt`.

Read the [project-wide rules](../rules.md) and the other guides listed for your change.

- **Building:** `pyinstaller main.spec` on the system it is for; there is no cross-building. Then run the built program with `--self-check`. It must pass before anything is published.
- **What the self-check proves:** besides loading everything, it installs, interrupts, cancels and replaces a 1 MB model through the real install queue (`core/selfcheck_install.py`, from a server on this computer), and fails when a help link leads nowhere or a draft or hidden feature can be reached (`core/selfcheck_learning.py`). `--self-check report.json FOLDER` also opens a built example project from FOLDER; the Windows job uses it with one made on Linux.
- **Before a public release**, run `release/usability_test.md` with three new people on Windows, and fix what stops them.
- **Windows is built and tested by `.github/workflows/windows.yml`.** Never describe something as tested on Windows because it passed on Linux.
- **Licenses:** Papyrus is AGPL-3.0 because PyMuPDF is. After changing `requirements.txt`, run `python release/make_notices.py`. The build stops if it holds a package without a notice, or a forbidden one. Do not bring back code obfuscation.
- **A new data file, plugin or hidden import** must reach the packaged program: add it in `main.spec` and to `core/selfcheck.py` if the app needs it to start. The same goes for a package needed only while installing a model: the packaged app has no `pip`, so it can never be added later (GLiNER failed on Windows because `sympy` was excluded).
- **Open data** (journals, retractions, dictionary) is built by `python release/build_data.py`, never by hand. `--update` takes the newest snapshots and rewrites `data_sources.json` (address, version, date, checksum, rows). An empty, shrunken or malformed source stops the build and leaves the old files. Then run `--check` and `python release/make_notices.py`. This needs no code change; a user can also put a newer file in the `journal_data` folder of their data folder.
- **Never ship data without a license that allows it.** `make_notices.check_files` stops a build that holds SCImago ranks, accusations against journals or the withdrawn dictionary. Extend it when another file is withdrawn.
- **The example project** (if there is one) must pass `python -m core.services.example_project validate` before every release, because a newer version may process documents differently. Its documents need written proof that they may be passed on. The Windows job `example-questions` asks `assets/example_project/questions.json` in the installed program with a real embedding model and compares with the results recorded on Linux; a failure blocks the release. Never make it pass by recording again on Windows or by indexing again there.
- **`assets/` is stored without line-ending changes** (`.gitattributes`), because checksums are compared on Windows too.
- **Never change the `AppId`** in `release/windows/papyrus.iss`: upgrades would install a second copy. Installing needs no administrator rights. Uninstalling never deletes projects, settings or models.
- **Double-clicked projects:** the installers (`papyrus.iss`, `installer.py`) register `.pdfproj`, the system passes its path, and `project_to_open` in `main.py` makes it win over the last project.
- **The version lives only in `core/version.py`.**
- **Never tell users to turn off antivirus or Windows protection.** The beta is unsigned; publish its SHA-256 checksum and say so.
- **Which features and plugins ship** is decided in two places (code of unfinished features is ignored by git, and `main.spec` leaves out every module that git ignores): `core/registries/release_availability.py` (on, beta or hidden) and `BUNDLED` in `core/plugins/plugin_folders.py` (only Zotero; the self-check fails if the program contains another). Before a hidden feature returns, fix why it was hidden: the reason is written beside it.
