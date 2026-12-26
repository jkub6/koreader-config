# Cambridge Dictionary of Philosophy → KOReader StarDict Converter

A zero-dependency Python (3.10+ stdlib only) converter that transforms the *The Cambridge Dictionary of Philosophy* (3rd ed., Audi & Audi, Cambridge University Press, 2015) EPUB into a clean, KOReader-optimized StarDict dictionary.

> **Copyright notice:** This directory contains **only** the converter code, tests, and documentation. Do **not** commit the source EPUB, extracted text/images/fonts, or generated StarDict binaries into this public repository.

## Features

- **KOReader-ready HTML & CSS (`sametypesequence=h`)**:
  - Balanced XHTML validated on every entry for MuPDF's `HtmlBoxWidget`.
  - Night-mode-safe companion `.css` (no hardcoded text/background colors).
  - Bare `<img src="foo.png"/>` paths resolving directly against `<dict_dir>/res/` (matching KOReader 2024.11+), plus optional `--embed-images` base64 mode.
  - Bundled `DejaVuSans` and `GFSNeohellenicStd` fonts in `res/` (disable with `--no-fonts`) so Greek, math, and diacritical symbols render faithfully.
  - Unencoded `bword://` cross-reference links (KOReader passes `bword://` targets verbatim to `sdcv --exact-search`).
  - Converts `<br/>` into `<div class="line-break"></div>` to avoid MuPDF bug 698351 blank-line doubling.
- **EPUB Defect Repairs (all logged in `--report`)**:
  - Merges the split `philosophy of mind` subsections (`c01505-3651`..`c01505-3655`) back into `philosophy of mind` (`c01505-3650`).
  - Flattens nested `formal fallacy` subsections (`h5`/`h6`) and hoists trailing cross-references and author attribution.
  - Repairs the split headword `interchangeability salva veritate` (`c01505-2424`) and keeps `interchangeability` as a synonym.
  - Deduplicates exact duplicate `knowledge, tacit` stubs while redirecting links cleanly.
  - Repairs corrupted `dict-see` hyperlinks (self-links like `ecofact → Antifact` and wrong targets like `Calvin, John → hedonism`, `Swampman → Marx, Karl`, `utility function → utility, ordinal`, etc.), and unlinks unresolvable corrupted targets like `Huainanzi → humanism`.
  - Preserves `.tail` text when stripping `<a id="page_..."/>` page anchors.
  - Resolves contributor initials to full names using `contributors.html`, normalizing `β`/`ß` typos and whitespace/punctuation variants, with an entry-list fallback for publisher typos (`F.L.`, `S.P.`).
- **Smart Synonym Indexing (`.syn`)**:
  - Exact StarDict sorting (`g_ascii_strcasecmp` tie-broken by UTF-8 `strcmp`).
  - Hybrid `See`-only handling (`--see-mode hybrid`, default): true aliases, spellings, comma inversions, morphological variants, and opening-gloss aliases become direct `.syn` redirects; conceptual `See` entries remain clickable `bword://` stubs.
  - Biographical name expansion (`Anscombe, G(ertrude) E(lizabeth) M(argaret)` → `G. E. M. Anscombe`, `G.E.M. Anscombe`, `Gertrude Elizabeth Margaret Anscombe`, `Anscombe`, etc.).
  - Diacritic folding (`Godel`, `Lukasiewicz`, `al-Farabi`, `Nagarjuna`, `nous`, `epagoge`), Unicode lowercase variants for `sdcv`, smart-quote normalization, superscript homograph stripping (`li¹` → `li`, `li1`), parenthetical/acronym/romanization expansions (`Daoism`, `Taoism`, `Chuang Tzu`, `CSR`, `act-token`, `action-token`), and unambiguous editor-curated `dict-see` labels.
- **Supplementary Sections**:
  - Includes the `Appendix of Special Symbols and Logical Notation` (so all in-text Appendix links resolve) — disable with `--no-appendix`.
  - Includes non-overlapping thinkers from the `Index of Selected Names` with clean `Cited in` links — disable with `--no-name-index`.
- **Pure-Python Dictzip Compressor**:
  - Generates seekable RFC 1952 `.dict.dz` archives directly with Python stdlib `zlib` (`Z_FULL_FLUSH` chunks + `RA` extra header), requiring no external `dictzip` binary at runtime.

## Usage

Run directly without installing (from `tools/cambridge-philosophy-stardict`):

```bash
PYTHONPATH=src python3 -m cdp_stardict \
  "/path/to/The_Cambridge_Dictionary_of_Philosophy.epub" \
  -o "/path/to/output/The Cambridge Dictionary of Philosophy" \
  --zip "/path/to/output/The_Cambridge_Dictionary_of_Philosophy_StarDict.zip" \
  --report "/path/to/output/build_report.json" \
  -v
```

Or install in editable mode:

```bash
pip install -e .
cdp-to-stardict input.epub -o "output/The Cambridge Dictionary of Philosophy"
```

### Options

| Flag | Default | Description |
| --- | --- | --- |
| `-o`, `--output-dir` | (required) | Directory to write `.ifo`, `.idx`, `.dict.dz`, `.syn`, `.css`, and `res/` |
| `--bookname` | `The Cambridge Dictionary of Philosophy (3rd ed.)` | Display name written to `.ifo` |
| `--stem` | `cambridge_philosophy` | Filename stem for StarDict files |
| `--see-mode` | `hybrid` | `hybrid`, `synonym` (all single-target See entries become `.syn`), or `entry` (all remain clickable stubs) |
| `--author-mode` | `full` | `full` (e.g. `Karl Ameriks (K.A.)`) or `initials` (`K.A.`) |
| `--no-appendix` | off | Exclude the Appendix of Special Symbols and Logical Notation |
| `--no-name-index` | off | Exclude the Index of Selected Names |
| `--no-compress` | off | Write uncompressed `.dict` instead of `.dict.dz` |
| `--embed-images` | off | Inline PNG images as base64 data URIs instead of copying to `res/` |
| `--no-fonts` | off | Do not copy font files into `res/` |
| `--zip PATH` | none | Also create an install-ready `.zip` archive |
| `--report PATH` | none | Write a JSON build and repair audit report |
| `-v`, `--verbose` | off | Print repaired entries, repaired links, and unresolved authors |

### Installing in KOReader

Copy the generated folder `The Cambridge Dictionary of Philosophy/` (containing `.ifo`, `.idx`, `.dict.dz`, `.syn`, `.css`, and `res/`) into your KOReader dictionary directory:

- **Kindle**: `koreader/data/dict/`
- **Kobo**: `.adds/koreader/data/dict/`
- **PocketBook**: `applications/koreader/data/dict/`
- **Android**: `/sdcard/koreader/data/dict/`
- **Linux**: `$HOME/.config/koreader/data/dict/`
- **macOS**: `$HOME/Library/Application Support/koreader/data/dict/`

## Testing

```bash
python3 -m pytest -v
```

To also run full end-to-end verification against a local copy of the real EPUB (requires `sdcv`, `dictzip`, and `stardict-tools`):

```bash
CDP_EPUB_PATH="/path/to/The_Cambridge_Dictionary_of_Philosophy.epub" python3 -m pytest -v
```
