"""Tests for hybrid See-entry classification and synonym expansion rules."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from cdp_stardict.models import ParsedEntry, SeeRef
from cdp_stardict.synonyms import classify_see_entry, generate_synonyms

NS = "{http://www.w3.org/1999/xhtml}"


def _p(text: str) -> ET.Element:
    el = ET.Element(f"{NS}p")
    el.text = text
    return el


def _see_entry(eid: str, hw: str, target_id: str, display: str) -> ParsedEntry:
    return ParsedEntry(
        entry_id=eid,
        source_file="dictionary-letter1.html",
        headword=hw,
        headword_html=hw,
        see_refs=[SeeRef(display=display, href_file="dictionary-letter1.html", href_id=target_id, resolved_target_id=target_id)],
        is_see_only=True,
    )


def _full_entry(eid: str, hw: str, text: str = "A concept.", is_bio: bool = False) -> ParsedEntry:
    return ParsedEntry(
        entry_id=eid,
        source_file="dictionary-letter1.html",
        headword=hw,
        headword_html=hw,
        content_elements=[_p(text)],
        is_see_only=False,
        is_biography=is_bio,
    )


def test_classify_see_aliases_vs_conceptual() -> None:
    # Comma inversion
    assert classify_see_entry(
        _see_entry("1", "logic, epistemic", "2", "Epistemic Logic"),
        _full_entry("2", "epistemic logic"),
    )[0] is True

    # Parenthetical Wade-Giles variant
    assert classify_see_entry(
        _see_entry("3", "Chuang Tzu", "4", "Zhuangzi"),
        _full_entry("4", "Zhuangzi (Chuang Tzu)"),
    )[0] is True

    # Token reorder
    assert classify_see_entry(
        _see_entry("5", "Skolem-Löwenheim theorem", "6", "Löwenheim-Skolem theorem"),
        _full_entry("6", "Löwenheim-Skolem theorem"),
    )[0] is True

    # Morphological irregular pair
    assert classify_see_entry(
        _see_entry("7", "quale", "8", "Qualia"),
        _full_entry("8", "qualia"),
    )[0] is True

    # Opening-gloss explicit alias
    assert classify_see_entry(
        _see_entry("9", "Abailard, Pierre", "10", "Abelard"),
        _full_entry("10", "Abelard, Peter", "in French, Pierre Abailard or Abélard (1079–1144), French theologian.", is_bio=True),
    )[0] is True

    # Conceptual See entries must NOT be collapsed into direct synonyms
    assert classify_see_entry(
        _see_entry("11", "Geist", "12", "Hegel"),
        _full_entry("12", "Hegel, Georg Wilhelm Friedrich", "(1770–1831), German idealist philosopher.", is_bio=True),
    )[0] is False

    assert classify_see_entry(
        _see_entry("13", "knowledge, tacit", "14", "Epistemology"),
        _full_entry("14", "epistemology", "the theory of knowledge and justification."),
    )[0] is False

    # Contrasting paired concept must NOT match on 'or' earlier in the sentence
    assert classify_see_entry(
        _see_entry("15", "a posteriori", "16", "A Priori"),
        _full_entry("16", "a priori", "prior to or independent of experience; contrasted with ‘a posteriori’ (empirical)."),
    )[0] is False


def test_generate_synonyms_comprehensive_expansions() -> None:
    entries = [
        _full_entry("e1", "Anscombe, G(ertrude) E(lizabeth) M(argaret)", "(1919–2001), British philosopher.", is_bio=True),
        _full_entry("e2", "Dennett, Daniel C(lement)", "(b.1942), American philosopher.", is_bio=True),
        _full_entry("e3", "Daoism (Taoism)"),
        _full_entry("e4", "cognitive science of religion (CSR)"),
        _full_entry("e5", "act(ion)-token"),
        _full_entry("e6", "li¹"),
        _full_entry("e7", "Łukasiewicz, Jan", "(1878–1956), Polish logician.", is_bio=True),
        _full_entry("e8", "absolute, the"),
        _full_entry("e9", "sat/chit/ānanda"),
        _full_entry("e10", "Cheng Hao (Ch’eng Hao) (1032–85), Cheng Yi (Ch’eng Yi) (1033–1107)", is_bio=True),
        _full_entry("e11", "Aristotle", "(384–322 B.C.), Greek philosopher.", is_bio=True),
        _full_entry("e12", "justice"),
        # Collision guardrail: bio surname "Justice" must NOT claim non-bio headword "justice"
        _full_entry("e13", "Justice, Thomas", "(b.1950), American philosopher.", is_bio=True),
    ]
    syns = generate_synonyms(
        final_entries=entries,
        aliased_by_target_id={"e11": ["Stagirite"]},
        dict_see_labels_by_target_id={"e1": ["Anscombe"], "e11": ["Aristotle", "Shared Label"], "e12": ["Shared Label"]},
    )

    assert "G. E. M. Anscombe" in syns["e1"]
    assert "G.E.M. Anscombe" in syns["e1"]
    assert "Gertrude Elizabeth Margaret Anscombe" in syns["e1"]
    assert "Anscombe" in syns["e1"]

    assert "Daniel Dennett" in syns["e2"]
    assert "Daniel C. Dennett" in syns["e2"]
    assert "Daniel Clement Dennett" in syns["e2"]

    assert "Daoism" in syns["e3"]
    assert "Taoism" in syns["e3"]

    assert "CSR" in syns["e4"]
    assert "cognitive science of religion" in syns["e4"]

    assert "act-token" in syns["e5"]
    assert "action-token" in syns["e5"]

    assert "li" in syns["e6"]
    assert "li1" in syns["e6"]

    assert "Lukasiewicz, Jan" in syns["e7"]
    assert "Jan Lukasiewicz" in syns["e7"]
    assert "Lukasiewicz" in syns["e7"]

    assert "the absolute" in syns["e8"]
    assert "absolute" in syns["e8"]

    assert "sat" in syns["e9"]
    assert "ananda" in syns["e9"]

    assert "Cheng Hao" in syns["e10"]
    assert "Cheng Yi" in syns["e10"]

    assert "Stagirite" in syns["e11"]
    # Ambiguous label pointing to multiple targets must be skipped
    assert "Shared Label" not in syns["e11"]
    assert "Shared Label" not in syns["e12"]

    # Non-bio collision guardrail
    assert "Justice" not in syns["e13"]
    assert "Thomas Justice" in syns["e13"]


def test_generate_synonyms_guardrails_and_unicode_lowercase() -> None:
    entries = [
        _full_entry("u1", "Übermensch"),
        _full_entry("u2", "long"),
        _full_entry("u3", "seven emotions (the)"),
        _full_entry("u4", "PA"),
        _full_entry("u5", "wang, ba (wang, pa)"),
    ]
    dropped: list[str] = []
    syns = generate_synonyms(
        final_entries=entries,
        aliased_by_target_id={"u2": ["x" * 260, "bad\nsyn", "valid alias"]},
        dict_see_labels_by_target_id={},
        dropped_log=dropped,
    )
    assert "übermensch" in syns["u1"]
    assert "Ubermensch" in syns["u1"]
    assert "valid alias" in syns["u2"]
    assert len(dropped) == 2

    # Leading article parenthetical expands cleanly without emitting bare stopword 'the'
    assert "seven emotions" in syns["u3"]
    assert "the seven emotions" in syns["u3"]
    assert "the" not in syns["u3"]

    # Synonym colliding ASCII-case-insensitively with an existing .idx headword ('PA') must be dropped
    assert all(s.lower() != "pa" for s in syns["u5"])


def test_resolve_multi_target_synonyms_disambiguates_in_natural_order() -> None:
    from cdp_stardict.synonyms import resolve_multi_target_synonyms

    entries = [
        _full_entry("l2", "li²"),
        _full_entry("l3", "li³"),
        _full_entry("l1", "li¹"),
        _full_entry("lw1", "Lewis, C(larence) I(rving)", is_bio=True),
        _full_entry("lw2", "Lewis, C(live) S(taples)", is_bio=True),
        _full_entry("lw3", "Lewis, David K", is_bio=True),
        _full_entry("m1", "Mill, James", is_bio=True),
        _full_entry("m2", "Mill, John Stuart", is_bio=True),
    ]
    syns = generate_synonyms(entries, {}, {})
    updated, specs = resolve_multi_target_synonyms(entries, syns)

    spec_map = {hw: targets for hw, targets, _ in specs}
    assert spec_map["li"] == ["li¹", "li²", "li³"]
    assert spec_map["Lewis"] == [
        "Lewis, C(larence) I(rving)",
        "Lewis, C(live) S(taples)",
        "Lewis, David K",
    ]
    assert spec_map["Mill"] == ["Mill, James", "Mill, John Stuart"]
    # Ambiguous keys removed from individual entries' .syn lists
    for eid in ("l1", "l2", "l3"):
        assert "li" not in updated[eid]
    for eid in ("lw1", "lw2", "lw3"):
        assert "Lewis" not in updated[eid]
