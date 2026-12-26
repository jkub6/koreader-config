"""End-to-end integration tests using stardict-verify, dictzip, and real sdcv."""

from __future__ import annotations

import gzip
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import xml.etree.ElementTree as ET
import zipfile

import pytest

from cdp_stardict.cli import convert
from cdp_stardict.models import ConversionConfig

from test_parser_and_renderer import _make_synthetic_epub


def _sdcv_lookup(data_dir: Path, word: str) -> list[dict]:
    proc = subprocess.run(
        [
            "sdcv",
            "--utf8-input",
            "--utf8-output",
            "--json-output",
            "--non-interactive",
            "--exact-search",
            "--data-dir",
            str(data_dir),
            "--",
            word,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    out = proc.stdout.strip()
    if not out:
        return []
    return json.loads(out)


@pytest.mark.skipif(not shutil.which("sdcv"), reason="sdcv not installed")
def test_synthetic_end_to_end_sdcv(tmp_path: Path) -> None:
    epub_path = _make_synthetic_epub(tmp_path / "synthetic.epub")
    data_dir = tmp_path / "data_dict"
    out_dir = data_dir / "CDP"
    report = convert(
        ConversionConfig(
            epub_path=epub_path,
            output_dir=out_dir,
            include_fonts=False,
            report_path=tmp_path / "report.json",
        )
    )
    assert report.total_idx_words > 0

    verifier = "/usr/lib/stardict-tools/stardict-verify"
    if os.path.isfile(verifier):
        proc = subprocess.run([verifier, str(out_dir / "cambridge_philosophy.ifo")], capture_output=True, text=True)
        assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"

    res = _sdcv_lookup(data_dir, "philosophy of mind")
    assert len(res) == 1
    assert "Mind-body dualism" in res[0]["definition"]
    assert "Brian P. McLaughlin (B.P.M.)" in res[0]["definition"]

    res_syn = _sdcv_lookup(data_dir, "Lukasiewicz")
    assert len(res_syn) == 1
    assert res_syn[0]["word"] == "Łukasiewicz, Jan"

    res_idx = _sdcv_lookup(data_dir, "Giorgio Agamben")
    assert len(res_idx) == 1
    assert "Cited in" in res_idx[0]["definition"]


REAL_EPUB = os.environ.get("CDP_EPUB_PATH")


@pytest.mark.skipif(not REAL_EPUB, reason="Set CDP_EPUB_PATH to run real EPUB verification")
@pytest.mark.skipif(not shutil.which("sdcv"), reason="sdcv not installed")
def test_real_epub_full_verification(tmp_path: Path) -> None:
    assert REAL_EPUB is not None
    data_dir = Path(os.environ.get("CDP_BUILT_DATA_DIR", "")) if os.environ.get("CDP_BUILT_DATA_DIR") else tmp_path / "data"
    if not os.environ.get("CDP_BUILT_DATA_DIR"):
        out_dir = data_dir / "The Cambridge Dictionary of Philosophy"
        report_path = tmp_path / "report.json"
        convert(
            ConversionConfig(
                epub_path=Path(REAL_EPUB),
                output_dir=out_dir,
                report_path=report_path,
            )
        )
    else:
        out_dir = next(p.parent for p in data_dir.rglob("cambridge_philosophy.ifo"))

    ifo_path = out_dir / "cambridge_philosophy.ifo"
    idx_path = out_dir / "cambridge_philosophy.idx"
    dz_path = out_dir / "cambridge_philosophy.dict.dz"
    syn_path = out_dir / "cambridge_philosophy.syn"
    res_dir = out_dir / "res"

    # 1. stardict-verify
    verifier = "/usr/lib/stardict-tools/stardict-verify"
    if os.path.isfile(verifier):
        proc = subprocess.run([verifier, str(ifo_path)], capture_output=True, text=True)
        assert proc.returncode == 0, f"stardict-verify failed:\n{proc.stdout}\n{proc.stderr}"

    # 2. dictzip integrity
    if shutil.which("dictzip"):
        subprocess.run(["dictzip", "-d", "-c", str(dz_path)], capture_output=True, check=True)
    raw_dict = gzip.decompress(dz_path.read_bytes())

    # 3. Parse .idx & .syn to check ALL bword:// links, ALL <img src>, ALL XML validity
    idx_bytes = idx_path.read_bytes()
    headwords: list[str] = []
    entries_html: dict[str, str] = {}
    pos = 0
    while pos < len(idx_bytes):
        nul = idx_bytes.index(b"\x00", pos)
        w = idx_bytes[pos:nul].decode("utf-8")
        off, sz = struct.unpack_from(">II", idx_bytes, nul + 1)
        pos = nul + 9
        headwords.append(w)
        entries_html[w] = raw_dict[off : off + sz].decode("utf-8")

    hw_set = set(headwords)
    syn_set: set[str] = set()
    if syn_path.is_file():
        sb = syn_path.read_bytes()
        pos = 0
        while pos < len(sb):
            nul = sb.index(b"\x00", pos)
            syn_set.add(sb[pos:nul].decode("utf-8"))
            pos = nul + 5

    all_lookup_keys = hw_set | syn_set
    broken_bwords = []
    missing_imgs = []
    bword_re = re.compile(r'href="bword://([^"]+)"')
    img_re = re.compile(r'<img [^>]*src="([^"]+)"')

    for hw, frag in entries_html.items():
        ET.fromstring(f"<div>{frag}</div>")
        for m in bword_re.finditer(frag):
            tgt = (
                m.group(1)
                .replace("&amp;", "&")
                .replace("&quot;", '"')
                .replace("&lt;", "<")
                .replace("&gt;", ">")
            )
            if tgt not in all_lookup_keys:
                broken_bwords.append((hw, tgt))
        for m in img_re.finditer(frag):
            src = m.group(1)
            if not src.startswith("data:") and not (res_dir / src).is_file():
                missing_imgs.append((hw, src))

    assert broken_bwords == [], f"Dead bword:// links: {broken_bwords[:20]}"
    assert missing_imgs == [], f"Missing images in res/: {missing_imgs[:20]}"

    # Verify ZERO duplicate ASCII-case-folded keys in .syn and ZERO .syn -> .idx collisions
    ascii_lower_trans = bytes.maketrans(bytes(range(65, 91)), bytes(range(97, 123)))
    hw_ascii_lower = {w.encode("utf-8").translate(ascii_lower_trans) for w in headwords}
    seen_syn_ascii: set[bytes] = set()
    dup_syn_keys = []
    idx_collisions = []
    if syn_path.is_file():
        sb = syn_path.read_bytes()
        pos = 0
        while pos < len(sb):
            nul = sb.index(b"\x00", pos)
            sw_b = sb[pos:nul]
            pos = nul + 5
            sk = sw_b.translate(ascii_lower_trans)
            if sk in seen_syn_ascii:
                dup_syn_keys.append(sw_b.decode("utf-8"))
            seen_syn_ascii.add(sk)
            if sk in hw_ascii_lower:
                idx_collisions.append(sw_b.decode("utf-8"))
    assert dup_syn_keys == [], f"Duplicate ASCII-folded .syn keys: {dup_syn_keys[:20]}"
    assert idx_collisions == [], f".syn keys colliding with .idx headwords: {idx_collisions[:20]}"

    # 4. Real sdcv exact lookup assertions across 50+ diverse queries
    must_find = [
        "abduction", "a priori", "qualia", "philosophy of mind", "formal fallacy",
        "Kant", "Immanuel Kant", "G. E. M. Anscombe", "John Langshaw Austin",
        "Aquinas", "Ockham", "Ockham's razor", "Russell's paradox",
        "Nagarjuna", "Godel", "Lukasiewicz", "al-Farabi", "epagoge", "nous",
        "Daoism", "Taoism", "Chuang Tzu", "CSR", "act-token", "action-token",
        "li", "Lewis", "Mill", "tacit knowledge", "epistemic logic", "the absolute", "ordinal utility",
        "Pierre Abailard", "oratio obliqua", "Geist", "An Sich", "Lebenswelt",
        "interchangeability salva veritate", "Calvin, John", "Swampman",
        "Alexandrian School", "dominate", "ecofact", "utility function",
        "von Neumann, John", "Taylor, Charles", "PA", "pa",
        "Appendix of Special Symbols and Logical Notation", "verum", "falsum",
        "shriek operator", "a round",
        "Giorgio Agamben", "Agamben", "Jane Addams", "Wilhelm Ackermann",
    ]
    for q in must_find:
        res = _sdcv_lookup(data_dir, q)
        assert len(res) >= 1, f"sdcv returned no results for {q!r}"

    # Specific content assertions
    pom = _sdcv_lookup(data_dir, "philosophy of mind")[0]["definition"]
    for sec in ("Mind-body dualism", "Monism", "Cognitive psychology", "Content", "Consciousness", "Brian P. McLaughlin"):
        assert sec in pom

    ff = _sdcv_lookup(data_dir, "formal fallacy")[0]["definition"]
    assert "W. Kent Wilson (W.K.W.)" in ff
    assert "Fallacies of sentential" in ff
    assert "Fallacies of negation" in ff

    # Exact case-sensitive PA vs pa (must NOT be shadowed by 'wang, ba (wang, pa)')
    pa_upper = _sdcv_lookup(data_dir, "PA")
    assert len(pa_upper) == 1 and pa_upper[0]["word"] == "PA"
    assert "Appendix of Special Symbols" in pa_upper[0]["definition"]
    pa_lower = _sdcv_lookup(data_dir, "pa")
    assert len(pa_lower) == 1 and pa_lower[0]["word"] == "pa"
    assert "wang, ba (wang, pa)" in pa_lower[0]["definition"]

    # Disambiguation entries in natural order
    li_res = _sdcv_lookup(data_dir, "li")
    assert len(li_res) == 1 and li_res[0]["word"] == "li"
    li_def = li_res[0]["definition"]
    assert li_def.index("bword://li¹") < li_def.index("bword://li²") < li_def.index("bword://li³")

    lewis_def = _sdcv_lookup(data_dir, "Lewis")[0]["definition"]
    for target in ("Lewis, C(larence) I(rving)", "Lewis, C(live) S(taples)", "Lewis, David K"):
        assert f"bword://{target}" in lewis_def

    mill_def = _sdcv_lookup(data_dir, "Mill")[0]["definition"]
    assert "bword://Mill, James" in mill_def
    assert "bword://Mill, John Stuart" in mill_def

    assert _sdcv_lookup(data_dir, "Pierre Abailard")[0]["word"] == "Abelard, Peter"
    assert _sdcv_lookup(data_dir, "oratio obliqua")[0]["word"] == "indirect discourse"
    assert "bword://Hegel, Georg Wilhelm Friedrich" in _sdcv_lookup(data_dir, "Geist")[0]["definition"]
    assert "bword://humanism" in _sdcv_lookup(data_dir, "Calvin, John")[0]["definition"]
    assert "bword://hedonism" not in _sdcv_lookup(data_dir, "Calvin, John")[0]["definition"]
    assert "bword://content" in _sdcv_lookup(data_dir, "Swampman")[0]["definition"]
    assert "bword://Marx, Karl" not in _sdcv_lookup(data_dir, "Swampman")[0]["definition"]
    assert "bword://Neoplatonism" in _sdcv_lookup(data_dir, "Alexandrian School")[0]["definition"]
    assert "bword://Schröder-Bernstein theorem" in _sdcv_lookup(data_dir, "dominate")[0]["definition"]
    assert "bword://artifact" in _sdcv_lookup(data_dir, "ecofact")[0]["definition"]
    assert "bword://utilitarianism" in _sdcv_lookup(data_dir, "utility function")[0]["definition"]
    assert "bword://philosophy of mind" in _sdcv_lookup(data_dir, "von Neumann, John")[0]["definition"]
    assert "bword://philosophy of mind" in _sdcv_lookup(data_dir, "Taylor, Charles")[0]["definition"]
