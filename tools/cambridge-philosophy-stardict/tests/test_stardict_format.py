"""Tests for StarDict binary format invariants, sorting, and pure-Python dictzip."""

from __future__ import annotations

import gzip
import os
from pathlib import Path
import shutil
import struct
import subprocess

from cdp_stardict.models import BookMetadata, ConversionConfig, DictRecord
from cdp_stardict.stardict_writer import DICTZIP_CHLEN, compress_dictzip, write_stardict
from cdp_stardict.synonyms import stardict_sort_key


def test_stardict_sort_key_matches_ascii_strcasecmp() -> None:
    words = ["zebra", "Apple", "apple", "Łukasiewicz", "a priori", "A priori", "álgebra", "Beta"]
    sorted_words = sorted(words, key=stardict_sort_key)

    # ASCII 'A' (65) == 'a' (97) under g_ascii_strcasecmp, tie-broken by raw strcmp ('A' < 'a')
    assert sorted_words.index("A priori") < sorted_words.index("a priori")
    assert sorted_words.index("Apple") < sorted_words.index("apple")
    # Non-ASCII UTF-8 lead bytes (>= 0xC2) sort strictly AFTER all ASCII letters ('z' = 0x7A)
    assert sorted_words.index("zebra") < sorted_words.index("álgebra")
    assert sorted_words.index("zebra") < sorted_words.index("Łukasiewicz")


def test_dictzip_roundtrip_multi_chunk_gzip_and_dictzip(tmp_path: Path) -> None:
    # Build > 220 KB of semi-random/varied HTML so we exercise at least 4 dictzip chunks
    chunk_parts = []
    for i in range(4500):
        chunk_parts.append(f"<p>Entry {i}: philosophy, logic, epistemology, metaphysics, ethics ({i * 7919 % 99991}).</p>")
    raw = "".join(chunk_parts).encode("utf-8")
    assert len(raw) > DICTZIP_CHLEN * 3

    dz = compress_dictzip(raw)

    # Check RFC 1952 + RA header structure
    assert dz[:4] == b"\x1f\x8b\x08\x04"
    xlen = struct.unpack_from("<H", dz, 10)[0]
    assert dz[12:14] == b"RA"
    slen, ver, chlen, chcnt = struct.unpack_from("<HHHH", dz, 14)
    assert xlen == 4 + slen
    assert ver == 1
    assert chlen == DICTZIP_CHLEN
    expected_chunks = (len(raw) + DICTZIP_CHLEN - 1) // DICTZIP_CHLEN
    assert chcnt == expected_chunks
    chunk_sizes = struct.unpack_from(f"<{chcnt}H", dz, 22)
    assert all(0 < s < 65536 for s in chunk_sizes)

    # Verify against Python gzip
    assert gzip.decompress(dz) == raw

    # Verify against real dictzip CLI if installed
    if shutil.which("dictzip"):
        dz_path = tmp_path / "test.dict.dz"
        dz_path.write_bytes(dz)
        proc = subprocess.run(
            ["dictzip", "-d", "-c", str(dz_path)],
            capture_output=True,
            check=True,
        )
        assert proc.stdout == raw


def test_dictzip_empty_payload() -> None:
    dz = compress_dictzip(b"")
    assert gzip.decompress(dz) == b""


def test_write_stardict_binary_invariants(tmp_path: Path) -> None:
    epub_stub = tmp_path / "dummy.epub"
    import zipfile
    with zipfile.ZipFile(epub_stub, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")

    out_dir = tmp_path / "dict"
    zip_path = tmp_path / "bundle.zip"
    config = ConversionConfig(
        epub_path=epub_stub,
        output_dir=out_dir,
        bookname="Test Philosophy Dict",
        stem="test_phil",
        compress=True,
        include_fonts=False,
        zip_path=zip_path,
    )
    records = [
        DictRecord(headword="qualia", html_body="<p>Phenomenal feel.</p>", synonyms=["quale"]),
        DictRecord(headword="Kant, Immanuel", html_body="<p>German philosopher.</p>", synonyms=["Kant", "Immanuel Kant"]),
        DictRecord(headword="PA", html_body="<p>Peano arithmetic.</p>", synonyms=[]),
        DictRecord(headword="pa", html_body="<p>See Wang.</p>", synonyms=[]),
    ]
    wc, sc, ic, fc = write_stardict(records, config, BookMetadata(), set())
    assert wc == 4
    assert sc == 3
    assert ic == 0
    assert fc == 0

    ifo = (out_dir / "test_phil.ifo").read_text(encoding="utf-8")
    assert "version=2.4.2\n" in ifo
    assert "bookname=Test Philosophy Dict\n" in ifo
    assert "wordcount=4\n" in ifo
    assert "synwordcount=3\n" in ifo
    assert "sametypesequence=h\n" in ifo

    idx_bytes = (out_dir / "test_phil.idx").read_bytes()
    assert f"idxfilesize={len(idx_bytes)}\n" in ifo

    # Parse .idx and verify exact order & offsets against decompressed .dict.dz
    raw_dict = gzip.decompress((out_dir / "test_phil.dict.dz").read_bytes())
    pos = 0
    parsed_idx = []
    while pos < len(idx_bytes):
        nul = idx_bytes.index(b"\x00", pos)
        word = idx_bytes[pos:nul].decode("utf-8")
        offset, size = struct.unpack_from(">II", idx_bytes, nul + 1)
        pos = nul + 9
        parsed_idx.append((word, raw_dict[offset : offset + size].decode("utf-8")))

    words = [w for w, _ in parsed_idx]
    assert words == sorted(words, key=stardict_sort_key)
    assert words.index("PA") < words.index("pa")

    # Parse .syn and verify indices point to valid .idx entries
    syn_bytes = (out_dir / "test_phil.syn").read_bytes()
    pos = 0
    parsed_syn = []
    while pos < len(syn_bytes):
        nul = syn_bytes.index(b"\x00", pos)
        sw = syn_bytes[pos:nul].decode("utf-8")
        idx_i = struct.unpack_from(">I", syn_bytes, nul + 1)[0]
        pos = nul + 5
        assert 0 <= idx_i < len(parsed_idx)
        parsed_syn.append((sw, words[idx_i]))

    assert [s for s, _ in parsed_syn] == sorted([s for s, _ in parsed_syn], key=stardict_sort_key)
    assert ("quale", "qualia") in parsed_syn
    assert ("Immanuel Kant", "Kant, Immanuel") in parsed_syn
    assert zip_path.is_file()

    # Check stardict-verify if present
    verifier = "/usr/lib/stardict-tools/stardict-verify"
    if os.path.isfile(verifier):
        proc = subprocess.run([verifier, str(out_dir / "test_phil.ifo")], capture_output=True, text=True)
        assert proc.returncode == 0, f"stardict-verify failed:\n{proc.stdout}\n{proc.stderr}"
