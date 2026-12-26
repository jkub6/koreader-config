"""Pure-Python StarDict 2.4.2 writer and RFC 1952 dictzip (.dict.dz) compressor."""

from __future__ import annotations

from pathlib import Path
import shutil
import struct
import zipfile
import zlib

from cdp_stardict.models import BookMetadata, ConversionConfig, DictRecord
from cdp_stardict.synonyms import stardict_sort_key

DICTZIP_CHLEN = 58315


def compress_dictzip(raw_bytes: bytes, chlen: int = DICTZIP_CHLEN) -> bytes:
    """Compress ``raw_bytes`` into a seekable RFC 1952 dictzip (``.dict.dz``) stream.

    Each chunk is compressed with ``Z_FULL_FLUSH`` (and ``Z_FINISH`` on the final
    chunk) so readers such as ``sdcv`` and ``dictzip`` can perform O(1) random
    access using the ``RA`` extra header subfield.
    """
    if chlen <= 0 or chlen > 65535:
        raise ValueError(f"Invalid dictzip chunk length: {chlen}")

    chunks: list[bytes] = []
    chunk_sizes: list[int] = []
    compressor = zlib.compressobj(level=9, method=zlib.DEFLATED, wbits=-zlib.MAX_WBITS)

    if raw_bytes:
        total = len(raw_bytes)
        for offset in range(0, total, chlen):
            piece = raw_bytes[offset : offset + chlen]
            comp = compressor.compress(piece) + compressor.flush(zlib.Z_FULL_FLUSH)
            if len(comp) > 65535:
                raise ValueError(
                    f"Compressed dictzip chunk exceeds 65535 bytes ({len(comp)}); lower chlen."
                )
            chunks.append(comp)
            chunk_sizes.append(len(comp))
    final_tail = compressor.flush(zlib.Z_FINISH)

    chcnt = len(chunk_sizes)
    slen = 6 + 2 * chcnt
    xlen = 4 + slen

    header = bytearray()
    # RFC 1952 fixed 10-byte header with FEXTRA (0x04), XFL=2 (max compression), OS=3 (Unix)
    header.extend(struct.pack("<BBBBIBB", 0x1F, 0x8B, 0x08, 0x04, 0, 0x02, 0x03))
    header.extend(struct.pack("<H", xlen))
    header.extend(b"RA")
    header.extend(struct.pack("<HHHH", slen, 1, chlen, chcnt))
    for sz in chunk_sizes:
        header.extend(struct.pack("<H", sz))

    crc = zlib.crc32(raw_bytes) & 0xFFFFFFFF
    isize = len(raw_bytes) & 0xFFFFFFFF
    trailer = struct.pack("<II", crc, isize)

    return bytes(header) + b"".join(chunks) + final_tail + trailer


def build_css(include_fonts: bool = True) -> str:
    """Generate clean, night-mode-safe CSS tailored for KOReader's MuPDF renderer."""
    font_block = ""
    if include_fonts:
        font_block = """@font-face {
  font-family: 'DejaVuSans';
  font-weight: normal;
  font-style: normal;
  src: url('DejaVuSans.ttf');
}
@font-face {
  font-family: 'DejaVuSans';
  font-weight: bold;
  font-style: normal;
  src: url('DejaVuSans-Bold.ttf');
}
@font-face {
  font-family: 'DejaVuSans';
  font-weight: normal;
  font-style: italic;
  src: url('DejaVuSans-Italic.ttf');
}
@font-face {
  font-family: 'DejaVuSans';
  font-weight: bold;
  font-style: italic;
  src: url('DejaVuSans-BoldItalic.ttf');
}
@font-face {
  font-family: 'GFSNeohellenicStd';
  font-weight: normal;
  font-style: normal;
  src: url('GFSNeohellenicStd.ttf');
}

"""
    return font_block + """.entry-body {
  margin: 0;
  padding: 0;
}

.entry-body p {
  margin: 0 0 0.55em 0;
  text-indent: 0;
}

.entry-body p:last-child {
  margin-bottom: 0;
}

.entry-body h3 {
  font-size: 1.05em;
  font-weight: bold;
  margin: 0.8em 0 0.35em 0;
}

.entry-body h4 {
  font-size: 1.0em;
  font-weight: bold;
  font-style: italic;
  margin: 0.65em 0 0.3em 0;
}

.sym {
  font-family: 'DejaVuSans', 'Noto Sans', sans-serif;
}

.grc {
  font-family: 'GFSNeohellenicStd', 'DejaVuSans', 'Noto Sans', sans-serif;
}

.u {
  text-decoration: underline;
}

.sans {
  font-family: 'DejaVuSans', 'Noto Sans', sans-serif;
}

.url {
  font-family: 'DejaVuSans', monospace;
  font-size: 0.92em;
}

blockquote {
  margin: 0.5em 0 0.5em 1.2em;
}

.list {
  margin: 0.45em 0 0.55em 0;
  padding-left: 0;
}

.list .li {
  margin: 0.2em 0 0.2em 1.4em;
  text-indent: -1.4em;
}

.def-list {
  margin: 0.5em 0;
}

dl.def-item {
  margin: 0.35em 0;
}

dl.def-item dt.term {
  font-weight: bold;
  margin: 0;
}

dl.def-item dd.def {
  margin: 0.15em 0 0.35em 1.2em;
}

.disp-formula {
  text-align: center;
  margin: 0.55em 0;
}

dl.disp-formula {
  text-align: center;
  margin: 0.55em 0;
}

dl.disp-formula dt {
  margin: 0;
  text-align: center;
}

dl.disp-formula dd.label {
  margin: 0.15em 0 0 0;
  text-align: center;
  font-size: 0.9em;
}

.fig {
  text-align: center;
  margin: 0.55em 0;
}

img {
  max-width: 100%;
  height: auto;
}

.inline-math img {
  vertical-align: middle;
}

.inline-mime img {
  vertical-align: text-bottom;
}

.table-wrap {
  margin: 0.55em 0;
}

table.tbl, table.sym-table {
  width: 100%;
  border-collapse: collapse;
  margin: 0.45em 0;
  font-size: 0.92em;
}

table.tbl th, table.tbl td,
table.sym-table th, table.sym-table td {
  vertical-align: top;
  padding: 0.2em 0.35em;
  text-align: left;
}

table.tbl thead tr {
  font-weight: bold;
  border-bottom: 1px solid currentColor;
}

table.sym-table tr {
  border-bottom: 1px solid currentColor;
}

table.sym-table td:first-child {
  white-space: nowrap;
  padding-right: 0.6em;
}

.border-bottom {
  border-bottom: 1px solid currentColor;
}

.border-right {
  border-right: 1px solid currentColor;
}

.center {
  text-align: center;
}

.line-break {
  height: 0.15em;
}

.see-entry {
  margin: 0;
}

.see-also {
  margin-top: 0.7em;
  padding-top: 0.35em;
  border-top: 1px solid currentColor;
  font-size: 0.95em;
}

.see-label {
  font-weight: bold;
}

.author {
  margin-top: 0.55em;
  text-align: right;
  font-style: italic;
  font-size: 0.9em;
}

a {
  color: inherit;
  text-decoration: underline;
}
"""


def _extract_resources(
    epub_path: Path,
    res_dir: Path,
    referenced_images: set[str],
    include_fonts: bool,
) -> tuple[int, int]:
    """Copy referenced images (and optionally embedded fonts) into ``res_dir``."""
    img_count = 0
    font_count = 0
    if not referenced_images and not include_fonts:
        return 0, 0

    res_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(epub_path, "r") as zf:
        by_basename: dict[str, str] = {}
        font_members: list[str] = []
        for name in zf.namelist():
            if name.startswith("OEBPS/Images/"):
                by_basename[name.split("/")[-1]] = name
            elif include_fonts and name.startswith("OEBPS/Fonts/") and name.lower().endswith((".ttf", ".otf")):
                font_members.append(name)

        for img_name in sorted(referenced_images):
            member = by_basename.get(img_name)
            if not member:
                continue
            target = res_dir / img_name
            target.write_bytes(zf.read(member))
            img_count += 1

        for member in sorted(font_members):
            fname = member.split("/")[-1]
            target = res_dir / fname
            target.write_bytes(zf.read(member))
            font_count += 1

    return img_count, font_count


def _dedupe_records(records: list[DictRecord]) -> list[DictRecord]:
    """Ensure exact headword uniqueness before writing ``.idx``."""
    by_hw: dict[str, DictRecord] = {}
    for rec in records:
        if rec.headword not in by_hw:
            by_hw[rec.headword] = rec
        else:
            existing = by_hw[rec.headword]
            if rec.html_body not in existing.html_body:
                existing.html_body = existing.html_body + '<hr class="sep"/>' + rec.html_body
            for s in rec.synonyms:
                if s not in existing.synonyms:
                    existing.synonyms.append(s)
    return list(by_hw.values())


def write_stardict(
    records: list[DictRecord],
    config: ConversionConfig,
    metadata: BookMetadata,
    referenced_images: set[str],
) -> tuple[int, int, int, int]:
    """Write ``.ifo``, ``.idx``, ``.dict[.dz]``, ``.syn``, ``.css``, and ``res/``.

    Returns ``(wordcount, synwordcount, images_extracted, fonts_extracted)``.
    """
    out_dir = config.output_dir
    if out_dir.exists():
        # Clean previous artifacts with the same stem and res/ directory safely
        for ext in (".ifo", ".idx", ".dict", ".dict.dz", ".syn", ".css", ".idx.oft", ".syn.oft"):
            p = out_dir / f"{config.stem}{ext}"
            if p.exists():
                p.unlink()
        res_existing = out_dir / "res"
        if res_existing.exists():
            shutil.rmtree(res_existing)
    out_dir.mkdir(parents=True, exist_ok=True)

    deduped = _dedupe_records(records)
    sorted_records = sorted(deduped, key=lambda r: stardict_sort_key(r.headword))

    dict_buf = bytearray()
    idx_buf = bytearray()
    syn_pairs: list[tuple[str, int]] = []

    for idx_i, rec in enumerate(sorted_records):
        data = rec.html_body.encode("utf-8")
        offset = len(dict_buf)
        size = len(data)
        dict_buf.extend(data)

        word_bytes = rec.headword.encode("utf-8")
        if b"\x00" in word_bytes:
            raise ValueError(f"Headword contains NUL byte: {rec.headword!r}")
        idx_buf.extend(word_bytes + b"\x00" + struct.pack(">II", offset, size))

        for syn in rec.synonyms:
            syn_pairs.append((syn, idx_i))

    # Deduplicate and sort .syn strictly by (stardict_sort_key(syn), idx_i)
    unique_syn_pairs = sorted(
        set(syn_pairs),
        key=lambda pair: (stardict_sort_key(pair[0]), pair[1]),
    )
    syn_buf = bytearray()
    for syn, idx_i in unique_syn_pairs:
        sb = syn.encode("utf-8")
        if b"\x00" in sb or len(sb) >= 256:
            continue
        syn_buf.extend(sb + b"\x00" + struct.pack(">I", idx_i))

    stem = config.stem
    dict_raw = bytes(dict_buf)
    idx_bytes = bytes(idx_buf)
    syn_bytes = bytes(syn_buf)

    if config.compress:
        dz_bytes = compress_dictzip(dict_raw)
        (out_dir / f"{stem}.dict.dz").write_bytes(dz_bytes)
    else:
        (out_dir / f"{stem}.dict").write_bytes(dict_raw)

    (out_dir / f"{stem}.idx").write_bytes(idx_bytes)
    if unique_syn_pairs:
        (out_dir / f"{stem}.syn").write_bytes(syn_bytes)

    ifo_lines = [
        "StarDict's dict ifo file",
        "version=2.4.2",
        f"bookname={config.bookname}",
        f"wordcount={len(sorted_records)}",
    ]
    if unique_syn_pairs:
        ifo_lines.append(f"synwordcount={len(unique_syn_pairs)}")
    ifo_lines.extend([
        f"idxfilesize={len(idx_bytes)}",
        "sametypesequence=h",
        f"author={metadata.author}",
        f"description={metadata.description}",
        f"lang={metadata.lang}",
    ])
    (out_dir / f"{stem}.ifo").write_text("\n".join(ifo_lines) + "\n", encoding="utf-8")

    css_text = build_css(include_fonts=config.include_fonts)
    (out_dir / f"{stem}.css").write_text(css_text, encoding="utf-8")

    imgs_to_extract = set() if config.embed_images else referenced_images
    img_count, font_count = _extract_resources(
        config.epub_path,
        out_dir / "res",
        imgs_to_extract,
        include_fonts=config.include_fonts,
    )

    if config.zip_path is not None:
        create_zip_bundle(out_dir, config.zip_path)

    return len(sorted_records), len(unique_syn_pairs), img_count, font_count


def create_zip_bundle(dict_dir: Path, zip_path: Path) -> None:
    """Create a zip archive containing ``dict_dir`` ready to unpack into ``koreader/data/dict/``."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    folder_name = dict_dir.name
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(dict_dir.rglob("*")):
            if file_path.is_file():
                rel = file_path.relative_to(dict_dir)
                arcname = f"{folder_name}/{rel.as_posix()}"
                zf.write(file_path, arcname)
