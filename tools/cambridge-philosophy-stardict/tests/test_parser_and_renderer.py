"""Tests for EPUB parsing defect repairs and clean XHTML rendering."""

from __future__ import annotations

from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

from cdp_stardict.epub_parser import parse_epub
from cdp_stardict.html_renderer import EntryRenderer
from cdp_stardict.models import ConversionReport

XHTML_HEAD = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Test</title></head><body>'
)
XHTML_TAIL = "</body></html>"


def _make_synthetic_epub(path: Path) -> Path:
    contributors = XHTML_HEAD + """
    <div class="contributors"><div class="author-group">
      <div class="contrib"><div class="bio"><span class="contrib-name">Brian P. McLaughlin (B.P.M.)</span> <span class="italic">Rutgers:</span> philosophy of mind</div></div>
      <div class="contrib"><div class="bio"><span class="contrib-name">William K. Wilson (W.K.W.)</span> <span class="italic">Harvard:</span> formal fallacy</div></div>
      <div class="contrib"><div class="bio"><span class="contrib-name">Paul Hoβfeld (P.Hoβ.)</span> <span class="italic">Bonn:</span> Albertus Magnus</div></div>
      <div class="contrib"><div class="bio"><span class="contrib-name">Florian Steinberger (F.St.)</span> <span class="italic">LMU:</span> bootstrapping</div></div>
      <div class="contrib"><div class="bio"><span class="contrib-name">Stefano Poggi (S.D.)</span> <span class="italic">Firenze:</span> Renaissance philosophy</div></div>
      <div class="contrib"><div class="bio"><span class="contrib-name">George F. Schumm (G.F.S.)</span> <span class="italic">OSU:</span> appendix</div></div>
    </div></div>
    """ + XHTML_TAIL

    letter1 = XHTML_HEAD + """
    <div class="dictionary-letter">
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="c1"><span class="title">Albertus Magnus</span></h4>
        <div class="dictionary-content"><p class="dict-p">hello <a id="page_2"/>world and <span class="italic">being</span>.</p></div>
        <span class="dict-see"><a href="#c2">Artifact</a></span><span class="dict-see"><a href="dictionary-letter6.html#c3">Formal Fallacy</a></span>
        <div class="author">P. Hoß.</div>
      </div>
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="c2"><span class="title">artifact</span></h4>
        <div class="dictionary-content"><p class="dict-p">An intentionally made object.</p></div>
        <div class="author">W.K.W.</div>
      </div>
    </div>
    """ + XHTML_TAIL

    letter2 = XHTML_HEAD + """
    <div class="dictionary-letter">
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="cb1"><span class="title">bootstrapping</span></h4>
        <div class="dictionary-content"><p class="dict-p">Confirmation theory. See <a href="#cb1">self</a>.</p></div>
        <div class="author">F.L.</div>
      </div>
    </div>
    """ + XHTML_TAIL

    letter5 = XHTML_HEAD + """
    <div class="dictionary-letter">
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="ce1"><span class="title">ecofact</span></h4>
        See <span class="dict-see"><a href="#ce1">Antifact</a></span>
      </div>
    </div>
    """ + XHTML_TAIL

    letter6 = XHTML_HEAD + """
    <div class="dictionary-letter">
      <div class="dictionary-entry">
        <h4 class="dictionary-entry1" id="c3"><span class="title">formal fallacy</span></h4>
        <div class="dictionary-content"><p class="dict-p">Main intro.<br/>Line two.</p></div>
        <div class="dictionary-entry">
          <h5 class="dictionary-entry2" id="c3a"><span class="title">Sentential fallacies</span></h5>
          <div class="dictionary-content"><p class="dict-p">Affirming the consequent.</p></div>
          <div class="dictionary-entry">
            <h6 class="dictionary-entry3" id="c3b"><span class="title">Negation</span></h6>
            <div class="dictionary-content"><p class="dict-p">Two negative premises.</p></div>
            <span class="dict-see"><a href="dictionary-letter1.html#c2">Artifact</a></span>
            <div class="author">W.K.W.</div>
          </div>
        </div>
      </div>
    </div>
    """ + XHTML_TAIL

    letter9 = XHTML_HEAD + """
    <div class="dictionary-letter">
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="ci1"><span class="title">interchangeability</span></h4>
        <div class="dictionary-content"><p class="dict-p"><span class="bolditalic">salva veritate</span>.</p></div>
        See <span class="dict-see"><a href="dictionary-letter1.html#c2">Artifact</a></span>
      </div>
    </div>
    """ + XHTML_TAIL

    letter11 = XHTML_HEAD + """
    <div class="dictionary-letter">
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="ck1"><span class="title">knowledge, tacit</span></h4>
        See <span class="dict-see"><a href="dictionary-letter1.html#c2">Artifact</a></span>
      </div>
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="ck2"><span class="title">knowledge, tacit</span></h4>
        See <span class="dict-see"><a href="dictionary-letter1.html#c2">Artifact</a></span>
      </div>
    </div>
    """ + XHTML_TAIL

    letter12 = XHTML_HEAD + """
    <div class="dictionary-letter">
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="cl1"><span class="title">Łukasiewicz, Jan</span></h4>
        <div class="dictionary-content"><p class="dict-p">Polish logician (1878–1956).</p></div>
        <div class="author">W.K.W.</div>
      </div>
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="cl2"><span class="title">Lushichunqiu</span></h4>
        <div class="dictionary-content"><p class="dict-p">Chinese anthology.</p></div>
        <span class="dict-see"><a href="dictionary-letter1.html#c2">Huainanzi</a></span>
        <div class="author">W.K.W.</div>
      </div>
    </div>
    """ + XHTML_TAIL

    letter16 = XHTML_HEAD + """
    <div class="dictionary-letter">
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="cp1"><span class="title">philosophy of mind</span></h4>
        <div class="dictionary-content"><p class="dict-p">Branch of philosophy.</p></div>
      </div>
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="cp2"><span class="title">Mind-body dualism</span></h4>
        <div class="dictionary-content"><p class="dict-p">Dualism section.</p></div>
      </div>
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="cp3"><span class="title">Consciousness</span></h4>
        <div class="dictionary-content"><p class="dict-p">Consciousness section.</p></div>
        <span class="dict-see"><a href="dictionary-letter1.html#c2">Artifact</a></span>
        <div class="author">B.P.M.</div>
      </div>
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="cp4"><span class="title">philosophy of science</span></h4>
        <div class="dictionary-content"><p class="dict-p">Science section. <a href="http://example.com">example.com</a></p></div>
        <div class="author">W.K.W.</div>
      </div>
    </div>
    """ + XHTML_TAIL

    letter18 = XHTML_HEAD + """
    <div class="dictionary-letter">
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="cr1"><span class="title">Renaissance philosophy</span></h4>
        <div class="dictionary-content"><p class="dict-p">Renaissance thought.</p></div>
        <div class="author">S.P.</div>
      </div>
      <div class="dictionary-entry">
        <h4 class="dictionary-entry" id="cr2"><span class="title">wrong link test</span></h4>
        See <span class="dict-see"><a href="dictionary-letter16.html#cp4">Artifact</a></span>
      </div>
    </div>
    """ + XHTML_TAIL

    appendix = XHTML_HEAD + """
    <div class="appendix">
      <h2 class="appendix" id="capp"><span class="title">Appendix of Special Symbols and Logical Notation</span></h2>
      <p class="noindent">Common symbols.</p>
      <div class="table-wrap"><table><tbody>
        <tr><td><img src="../Images/sym1.png" alt="sym"/></td><td>See <a href="dictionary-letter1.html#c2">Artifact</a>.</td></tr>
      </tbody></table></div>
      <div class="author">G.F.S.</div>
    </div>
    """ + XHTML_TAIL

    name_index = XHTML_HEAD + """
    <div class="index-list">
      <div class="index0"><span class="index-entry" id="idx1"><span class="bold">Agamben, Giorgio</span>:</span> <a class="nounder" href="dictionary-letter16.html#cp1"><small>PHILOSOPHY OF MIND</small></a></div>
      <div class="index0"><span class="index-entry" id="idx2"><span class="bold">artifact</span>:</span> <a class="nounder" href="dictionary-letter1.html#c2"><small>ARTIFACT</small></a></div>
    </div>
    """ + XHTML_TAIL

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("OEBPS/Text/contributors.html", contributors)
        zf.writestr("OEBPS/Text/dictionary-letter1.html", letter1)
        zf.writestr("OEBPS/Text/dictionary-letter2.html", letter2)
        zf.writestr("OEBPS/Text/dictionary-letter5.html", letter5)
        zf.writestr("OEBPS/Text/dictionary-letter6.html", letter6)
        zf.writestr("OEBPS/Text/dictionary-letter9.html", letter9)
        zf.writestr("OEBPS/Text/dictionary-letter11.html", letter11)
        zf.writestr("OEBPS/Text/dictionary-letter12.html", letter12)
        zf.writestr("OEBPS/Text/dictionary-letter16.html", letter16)
        zf.writestr("OEBPS/Text/dictionary-letter18.html", letter18)
        zf.writestr("OEBPS/Text/appendix.html", appendix)
        zf.writestr("OEBPS/Text/index.html", name_index)
        zf.writestr("OEBPS/Images/sym1.png", b"\x89PNG\r\n\x1a\n")
    return path


def test_parser_repairs_and_renderer_output(tmp_path: Path) -> None:
    epub_path = _make_synthetic_epub(tmp_path / "synthetic.epub")
    report = ConversionReport()
    entries, id_to_entry, id_redirects, _ = parse_epub(epub_path, report=report)

    assert report.unresolved_authors == []
    by_hw = {e.headword: e for e in entries}

    # 1. Contributor β/ß and entry-list fallback
    assert by_hw["Albertus Magnus"].author_resolved == "Paul Hoßfeld (P. Hoß.)"
    assert by_hw["bootstrapping"].author_resolved == "Florian Steinberger (F.L.)"
    assert by_hw["Renaissance philosophy"].author_resolved == "Stefano Poggi (S.P.)"

    # 2. Nested formal fallacy flattened + hoisted see/author
    ff = by_hw["formal fallacy"]
    assert len(ff.subsections) == 2
    assert ff.author_resolved == "William K. Wilson (W.K.W.)"
    assert [r.display for r in ff.see_refs] == ["Artifact"]

    # 3. Split philosophy of mind merged + Łukasiewicz untouched
    pom = by_hw["philosophy of mind"]
    assert [s.title_text for s in pom.subsections] == ["Mind-body dualism", "Consciousness"]
    assert pom.author_resolved == "Brian P. McLaughlin (B.P.M.)"
    assert id_redirects["cp2"] == "cp1"
    assert id_redirects["cp3"] == "cp1"
    assert "Łukasiewicz, Jan" in by_hw

    # 4. Split headword repaired
    assert "interchangeability salva veritate" in by_hw
    assert "interchangeability" in by_hw["interchangeability salva veritate"].extra_synonyms
    assert by_hw["interchangeability salva veritate"].is_see_only is True

    # 5. Exact duplicate deduplicated
    assert sum(1 for e in entries if e.headword == "knowledge, tacit") == 1
    assert id_redirects["ck2"] == "ck1"

    # 6. Link repairs: self-link ecofact->artifact, wrong-target Artifact, zero-overlap Huainanzi unlinked
    assert id_to_entry[by_hw["ecofact"].see_refs[0].resolved_target_id].headword == "artifact"
    assert id_to_entry[by_hw["wrong link test"].see_refs[0].resolved_target_id].headword == "artifact"
    assert by_hw["Lushichunqiu"].see_refs[0].resolved_target_id is None

    # 7. Index overlap skipped
    assert "Agamben, Giorgio" in by_hw
    assert report.name_index_skipped_overlap == 1

    # 8. Renderer checks: .tail preservation, missing comma separator, bare image src, bword://, external url, <br/>
    id_to_hw = {e.entry_id: e.headword for e in entries}
    renderer = EntryRenderer(id_to_hw, id_redirects)

    alb_html = renderer.render_entry(by_hw["Albertus Magnus"])
    assert "hello world" in alb_html  # page_2 tail preserved!
    assert 'href="bword://artifact">Artifact</a>, <a href="bword://formal fallacy">Formal Fallacy</a>' in alb_html

    ff_html = renderer.render_entry(ff)
    assert "<h3>Sentential fallacies</h3>" in ff_html
    assert "<h4>Negation</h4>" in ff_html
    assert '<div class="line-break"></div>' in ff_html
    assert "<br" not in ff_html

    sci_html = renderer.render_entry(by_hw["philosophy of science"])
    assert '<span class="url">example.com</span>' in sci_html
    assert "http://" not in sci_html

    app_html = renderer.render_entry(by_hw["Appendix of Special Symbols and Logical Notation"])
    assert '<img src="sym1.png"' in app_html
    assert "sym1.png" in renderer.referenced_images
    assert 'href="bword://artifact"' in app_html

    lushi_html = renderer.render_entry(by_hw["Lushichunqiu"])
    assert "Huainanzi" in lushi_html
    assert "bword://artifact" not in lushi_html
    assert "bword://philosophy of science" not in lushi_html

    # Confirm every rendered fragment parses as valid XML
    for e in entries:
        frag = renderer.render_entry(e)
        ET.fromstring(f"<div>{frag}</div>")
