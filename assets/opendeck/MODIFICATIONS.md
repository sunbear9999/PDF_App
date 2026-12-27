# OpenDeck in Papyrus

This folder holds a changed copy of **OpenDeck 2.1.3** by **Chris Glaske**,
from https://github.com/chrisglaske/opendeck (files as of 1 April 2026). The original files name their author in the
README and in `index.html` and carry no separate copyright line.
OpenDeck and these changes are free software under the GNU Affero General Public License, version 3 (`LICENSE`).
They come without any warranty. The original author is not responsible for the changes.

## Changes

| Date | Files | What changed |
|---|---|---|
| 2026-05-08 to 2026-05-26 | `index.html`, `styles.css`, `js/editor.js`, `js/ui.js` | Research slide types and backgrounds, pictures as icons, own templates, link to Papyrus |
| 2026-05-08 | `js/template_builder.js` (new) | The template builder |
| 2026-12-24 | `index.html`, `js/export.js`, `js/offline_assets.js` (new), `vendor/` (new) | Fonts, icons and styles come from this folder; exported decks carry them inside the file |
| 2026-12-24 | `index.html`, `js/ui.js` | Analytics notice and settings removed (Papyrus has no analytics); fonts from the computer instead of Google Fonts; larger decks can be saved as `.odeck` |
| 2026-12-24 | `og-image.png`, `sitemap.xml`, `robots.txt` | Left out; only the website needs them |
| 2026-12-24 | `index.html` | html2canvas and jsPDF removed; nothing used them |
| 2026-12-25 | `js/editor.js`, `index.html` | The random photo buttons, which used picsum.photos, are removed |
| 2026-12-24 | `js/storage.js` | One symbol in a message |
| 2026-12-24 | `tailwind.config.js`, `tailwind-build.css` | Styles rebuilt with Tailwind CSS 3.4.1, so that every slide type is styled |

## Bundled work of others

| Part | Version | Licence |
|---|---|---|
| Tailwind CSS (`tailwind-build.css`) | 3.4.1 | MIT |
| Font Awesome Free (`vendor/fontawesome`) | 6.4.0 | Icons CC BY 4.0, fonts SIL OFL 1.1, code MIT; see its `LICENSE.txt` |
| Inter, from @fontsource/inter | 5.3.2 | SIL OFL 1.1, `vendor/fonts/inter/LICENSE.txt` |
| Roboto, from @fontsource/roboto | 5.3.1 | SIL OFL 1.1, `vendor/fonts/roboto/LICENSE.txt` |
| Playfair Display, from @fontsource/playfair-display | 5.3.1 | SIL OFL 1.1, `vendor/fonts/playfair-display/LICENSE.txt` |
| Space Grotesk, from @fontsource/space-grotesk | 5.3.1 | SIL OFL 1.1, `vendor/fonts/space-grotesk/LICENSE.txt` |
| Space Mono, from @fontsource/space-mono | 5.3.1 | SIL OFL 1.1, `vendor/fonts/space-mono/LICENSE.txt` |

The font files are unchanged; only the weights OpenDeck uses are included.
