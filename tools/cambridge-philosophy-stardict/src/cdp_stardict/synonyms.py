"""Hybrid See-entry classification and StarDict synonym generation."""

from __future__ import annotations

from collections import Counter, defaultdict
import re
import unicodedata

from cdp_stardict.models import ParsedEntry

_SPECIAL_FOLD_MAP = str.maketrans({
    "ł": "l",
    "Ł": "l",
    "ø": "o",
    "Ø": "o",
    "ß": "ss",
    "β": "ss",  # handles occasional publisher Greek beta typo for German eszett
    "æ": "ae",
    "Æ": "ae",
    "œ": "oe",
    "Œ": "oe",
    "đ": "d",
    "Đ": "d",
    "ð": "d",
    "Ð": "d",
    "þ": "th",
    "Þ": "th",
    "’": "'",
    "‘": "'",
    "“": '"',
    "”": '"',
    "–": "-",
    "—": "-",
    "¹": "1",
    "²": "2",
    "³": "3",
    "⁴": "4",
    "⁵": "5",
})

_TYPO_NORM_MAP = str.maketrans({
    "’": "'",
    "‘": "'",
    "“": '"',
    "”": '"',
    "–": "-",
    "—": "-",
})

_SUPERSCRIPT_TO_ASCII = str.maketrans("¹²³⁴⁵⁶⁷⁸⁹⁰", "1234567890")
_SUPERSCRIPT_RE = re.compile(r"[¹²³⁴⁵⁶⁷⁸⁹⁰]+")

_PAREN_RE = re.compile(r"\(([^()]*)\)")
_NAME_PARTICLE_RE = re.compile(r"^(?:al-|el-|von |van |de |del |della |di |d'|la |le |ibn |ben )", re.I)

_ALIAS_CONTEXT_RE = re.compile(
    r"(?:"
    r"also\s+(?:called|known\s+as|termed|referred\s+to\s+as|spelled)|"
    r"pen\s+name\s+of|"
    r"pseudonym\s+(?:of|for)|"
    r"in\s+(?:french|german|latin|greek|chinese|japanese|sanskrit|arabic|italian|spanish|polish|russian|hebrew|english),?|"
    r"or\s+|"
    r"called\s+|"
    r"i\.e\.,?\s+|"
    r"originally\s+(?:named\s+|called\s+)?|"
    r"properly\s+|"
    r"né(?:e)?\s+"
    r")",
    re.I,
)

# Irregular philosophical Latin/Greek singular <-> plural pairs
_IRREGULAR_PAIRS = {
    ("quale", "qualia"),
    ("datum", "data"),
    ("criterion", "criteria"),
    ("phenomenon", "phenomena"),
    ("schema", "schemata"),
    ("dictum", "dicta"),
    ("stratum", "strata"),
    ("medium", "media"),
    ("referendum", "referenda"),
    ("syllogism", "syllogisms"),
    ("axiom", "axioms"),
    ("lemma", "lemmata"),
    ("lemma", "lemmas"),
    ("dogma", "dogmata"),
    ("episteme", "epistemes"),
    ("noumenon", "noumena"),
    ("prolegomenon", "prolegomena"),
    ("desideratum", "desiderata"),
    ("explanandum", "explananda"),
    ("explanans", "explanantia"),
    ("definiendum", "definienda"),
    ("definiens", "definientia"),
    ("analysandum", "analysanda"),
    ("analysans", "analysantia"),
    ("relatum", "relata"),
    ("perceptum", "percepta"),
    ("sensum", "sensa"),
    ("abstractum", "abstracta"),
    ("concretum", "concreta"),
    ("universale", "universalia"),
    ("index", "indices"),
    ("vertex", "vertices"),
    ("matrix", "matrices"),
    ("thesis", "theses"),
    ("antithesis", "antitheses"),
    ("hypothesis", "hypotheses"),
    ("synthesis", "syntheses"),
    ("analysis", "analyses"),
    ("basis", "bases"),
    ("modus", "modi"),
    ("locus", "loci"),
    ("genus", "genera"),
    ("corpus", "corpora"),
    ("opus", "opera"),
}
_IRREGULAR_SET = {frozenset(pair) for pair in _IRREGULAR_PAIRS}


_FOLD_KEEP_CASE_MAP = str.maketrans({
    "ł": "l",
    "Ł": "L",
    "ø": "o",
    "Ø": "O",
    "ß": "ss",
    "β": "ss",
    "æ": "ae",
    "Æ": "AE",
    "œ": "oe",
    "Œ": "OE",
    "đ": "d",
    "Đ": "D",
    "ð": "d",
    "Ð": "D",
    "þ": "th",
    "Þ": "Th",
})


def normalize_nfc(text: str) -> str:
    """Normalize text to Unicode NFC and collapse horizontal whitespace."""
    return re.sub(r"[ \t\f\v]+", " ", unicodedata.normalize("NFC", text)).strip()


def fold_text(text: str) -> str:
    """Lowercase, strip diacritics and punctuation, for fuzzy/alias matching."""
    text = unicodedata.normalize("NFC", text).translate(_SPECIAL_FOLD_MAP)
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    stripped = re.sub(r"[^a-zA-Z0-9 ]+", " ", stripped)
    return re.sub(r"\s+", " ", stripped).strip().lower()


def fold_diacritics_keep_case(text: str) -> str:
    """Strip diacritics and special letters while preserving case and punctuation."""
    decomposed = unicodedata.normalize("NFKD", text)
    out: list[str] = []
    for ch in decomposed:
        if unicodedata.combining(ch):
            continue
        if ch in "łŁøØßβæÆœŒđĐðÐþÞ":
            out.append(ch.translate(_FOLD_KEEP_CASE_MAP))
        else:
            out.append(ch)
    return unicodedata.normalize("NFC", "".join(out))


def strip_parens(text: str) -> str:
    """Remove parenthetical groups and collapse extra spaces."""
    prev = text
    while True:
        nxt = _PAREN_RE.sub("", prev)
        if nxt == prev:
            break
        prev = nxt
    return normalize_nfc(prev)


def uninvert_comma(text: str) -> str | None:
    """Un-invert a single-comma phrase like 'logic, epistemic' -> 'epistemic logic'."""
    if text.count(",") != 1:
        return None
    left, right = (part.strip() for part in text.split(",", 1))
    if not left or not right:
        return None
    return normalize_nfc(f"{right} {left}")


def _morphological_match(a: str, b: str) -> bool:
    """Return True if ``a`` and ``b`` are strict singular/plural variants."""
    if a == b:
        return False
    if frozenset((a, b)) in _IRREGULAR_SET:
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) < 4:
        return False
    if " " in short or " " in long_:
        # Allow pluralizing only the final word of identical multi-word phrases
        sw = short.split()
        lw = long_.split()
        if len(sw) != len(lw) or sw[:-1] != lw[:-1]:
            return False
        return _morphological_match(sw[-1], lw[-1])
    if long_ == short + "s":
        return True
    if long_ == short + "es" and short.endswith(("s", "x", "z", "ch", "sh", "o")):
        return True
    if short.endswith("y") and len(short) >= 4 and long_ == short[:-1] + "ies":
        return True
    if short.endswith("is") and len(short) >= 5 and long_ == short[:-2] + "es":
        return True
    if short.endswith("um") and len(short) >= 5 and long_ == short[:-2] + "a":
        return True
    if short.endswith("on") and len(short) >= 5 and long_ == short[:-2] + "a":
        return True
    return False


def _opening_plain_text(entry: ParsedEntry, limit: int = 240) -> str:
    """Extract the opening plain text of a parsed entry's body."""
    chunks: list[str] = []
    total = 0
    for el in entry.content_elements:
        txt = "".join(el.itertext())
        chunks.append(txt)
        total += len(txt)
        if total >= limit:
            break
    joined = re.sub(r"\s+", " ", " ".join(chunks)).strip()
    return joined[:limit]


def classify_see_entry(
    entry: ParsedEntry,
    target: ParsedEntry,
) -> tuple[bool, str]:
    """Decide whether a single-target See-only entry is a direct alias.

    Returns ``(is_alias, reason)``. Conceptual ``See`` entries return
    ``(False, "")`` so they remain readable clickable stubs.
    """
    if not entry.is_see_only or len(entry.see_refs) != 1:
        return False, ""
    if target.is_see_only or target.kind == "appendix":
        return False, ""

    hw = entry.headword
    tgt = target.headword
    f_hw = fold_text(hw)
    f_tgt = fold_text(tgt)
    f_hw_noparen = fold_text(strip_parens(hw))
    f_tgt_noparen = fold_text(strip_parens(tgt))

    if not f_hw or not f_tgt:
        return False, ""

    # 1. Exact fold / typography / diacritic equivalence
    if f_hw == f_tgt or f_hw == f_tgt_noparen:
        return True, "exact-fold"
    if f_hw_noparen and f_hw_noparen == f_tgt_noparen:
        return True, "noparen-fold"

    # 2. Comma inversion match (e.g. "logic, epistemic" -> "epistemic logic")
    uninv = uninvert_comma(hw)
    if uninv:
        f_uninv = fold_text(uninv)
        if f_uninv == f_tgt or f_uninv == f_tgt_noparen:
            return True, "comma-inversion"
        if _morphological_match(f_uninv, f_tgt_noparen):
            return True, "comma-inversion-plural"

    # 3. Parenthetical variant inside target headword (e.g. "Chuang Tzu" -> "Zhuangzi (Chuang Tzu)")
    for grp in _PAREN_RE.findall(tgt):
        f_grp = fold_text(grp)
        if f_grp and (f_grp == f_hw or (f_hw_noparen and f_grp == f_hw_noparen)):
            return True, "paren-variant"

    # 4. Parenthetical variant inside source headword matching target
    for grp in _PAREN_RE.findall(hw):
        f_grp = fold_text(grp)
        if f_grp and (f_grp == f_tgt or f_grp == f_tgt_noparen):
            return True, "source-paren-variant"

    # 5. Token reorder or spacing/hyphen equivalence
    if f_hw.replace(" ", "") == f_tgt_noparen.replace(" ", ""):
        return True, "spacing-hyphen"
    w_hw = set(f_hw.split())
    w_tgt = set(f_tgt_noparen.split())
    if len(w_hw) >= 2 and w_hw == w_tgt:
        return True, "token-reorder"

    # 6. Strict singular/plural morphological variant (e.g. "quale" -> "qualia")
    if _morphological_match(f_hw, f_tgt_noparen) or _morphological_match(f_hw, f_tgt):
        return True, "singular-plural"

    # 7. Opening-gloss explicit alias match in target entry
    opening = _opening_plain_text(target, limit=240)
    if opening:
        # Restrict to first sentence (before first sentence-ending period followed by space+cap)
        sent_match = re.split(r"(?<=[a-z0-9\)'\"’”])\.\s+(?=[A-Z])", opening, maxsplit=1)
        lead = sent_match[0]
        f_lead = fold_text(lead)

        # Build candidate alias strings from the See entry headword
        candidates = [f_hw]
        if uninv:
            candidates.append(fold_text(uninv))
        if f_hw_noparen and f_hw_noparen != f_hw:
            candidates.append(f_hw_noparen)

        # Also check surname-stripped forms only when full name is >= 2 words
        # e.g. "Abailard, Pierre" -> "pierre abailard" (in "in French, Pierre Abailard or Abélard")
        for cand in candidates:
            if len(cand) < 4:
                continue
            # Match whole-word boundary in folded lead
            pat = re.compile(rf"(?<![a-z0-9]){re.escape(cand)}(?![a-z0-9])")
            m = pat.search(f_lead)
            if not m:
                continue
            # Check if inside opening parenthetical (first 140 chars)
            first_paren = _PAREN_RE.search(lead[:140])
            if first_paren and pat.search(fold_text(first_paren.group(1))):
                return True, "opening-paren-alias"
            # Check explicit alias trigger IMMEDIATELY preceding candidate (avoid matching contrasts like 'contrasted with a posteriori')
            if re.search(
                r"(?:also\s+(?:called|known\s+as|termed|referred\s+to\s+as|spelled)|"
                r"pen\s+name\s+of|pseudonym\s+(?:of|for)|"
                r"in\s+(?:french|german|latin|greek|chinese|japanese|sanskrit|arabic|italian|spanish|polish|russian|hebrew|english),?|"
                r"called|i\s+e|originally(?:\s+(?:named|called))?|properly|nee)\s+"
                rf"(?:the\s+)?{re.escape(cand)}(?![a-z0-9])",
                f_lead,
            ):
                return True, "opening-gloss-alias"
            # Allow bare 'or <cand>' only near the start of the opening phrase and without a semicolon/contrast marker
            head_clause = lead.split(";", 1)[0][:100]
            if not re.search(r"\b(?:contrast|oppos|unlike|distinct|versus|vs\.)\b", head_clause, re.I):
                if re.search(rf"\bor\s+{re.escape(cand)}(?![a-z0-9])", fold_text(head_clause)):
                    return True, "opening-gloss-alias"
            # Check bare appositive at start of lead (e.g. "Henri-Benjamin Constant de Rebecque (1767–1830)")
            if m.start() == 0:
                return True, "opening-appositive"

    return False, ""


def _add_with_variants(out: list[str], candidate: str) -> None:
    """Append candidate plus typography, diacritic-folded, and Unicode-lower variants."""
    cand = normalize_nfc(candidate)
    if not cand:
        return
    out.append(cand)

    # Typography normalized (straight apostrophe, hyphen, stripped curly quotes)
    typo = normalize_nfc(cand.translate(_TYPO_NORM_MAP))
    if typo and typo != cand:
        out.append(typo)
    stripped_quotes = normalize_nfc(typo.replace('"', ""))
    if stripped_quotes and stripped_quotes != typo:
        out.append(stripped_quotes)

    # Diacritic-folded forms (handles ł->l, ø->o, ß->ss, ā->a, ö->o, etc.)
    for form in (cand, typo, stripped_quotes):
        if any(ord(ch) > 127 for ch in form):
            folded = normalize_nfc(fold_diacritics_keep_case(form))
            if folded and folded != form:
                out.append(folded)
            # sdcv only does ASCII case-folding, so add Unicode lowercase when non-ASCII uppercase exists
            if any(ch.isupper() and ord(ch) > 127 for ch in form):
                out.append(form.lower())


def _expand_person_parens(name_part: str) -> list[str]:
    """Expand inline parentheses in biographical given names.

    Examples:
        ``G(ertrude) E(lizabeth) M(argaret)`` ->
            ``['G. E. M.', 'G.E.M.', 'Gertrude Elizabeth Margaret', 'G E M']``
        ``Daniel C(lement)`` ->
            ``['Daniel C.', 'Daniel Clement', 'Daniel']``
        ``H. P(aul)`` ->
            ``['H. P.', 'H. Paul', 'Paul']``
        ``(Sir) Anthony John Patrick`` ->
            ``['Anthony John Patrick', 'Sir Anthony John Patrick', 'Anthony']``
    """
    if "(" not in name_part:
        return [name_part]

    results: list[str] = []

    # 1. Fully expanded (strip parens characters only)
    expanded = normalize_nfc(name_part.replace("(", "").replace(")", ""))
    results.append(expanded)

    # 2. Abbreviated (drop parenthetical contents; turn bare single letter into initial with period)
    tokens = name_part.split()
    abbrev_tokens: list[str] = []
    compact_initials = True
    for tok in tokens:
        if re.fullmatch(r"\([^)]+\)", tok):
            # Optional title like (Sir)
            continue
        m = re.fullmatch(r"([A-Za-zÀ-ÖØ-Þ])\([^)]+\)(\.?)", tok)
        if m:
            abbrev_tokens.append(f"{m.group(1)}.")
        else:
            cleaned = _PAREN_RE.sub("", tok).strip()
            if cleaned:
                abbrev_tokens.append(cleaned)
                if not re.fullmatch(r"[A-Za-z]\.", cleaned):
                    compact_initials = False
    if abbrev_tokens:
        abbrev = normalize_nfc(" ".join(abbrev_tokens))
        results.append(abbrev)
        if compact_initials and len(abbrev_tokens) >= 2:
            results.append("".join(abbrev_tokens))
        # Also without trailing dots
        results.append(normalize_nfc(abbrev.replace(".", "")))

    # 3. Dropped optional title e.g. "(Sir) Anthony" -> "Sir Anthony" already in expanded, add bare first+last helper
    if len(expanded.split()) >= 2:
        results.append(expanded)

    return results


def _expand_parentheticals(hw: str, is_biography: bool) -> list[str]:
    """Expand parenthetical groups in headwords into natural lookup variants."""
    if "(" not in hw or ")" not in hw:
        return []

    variants: list[str] = []

    # Special case: multi-person Chinese compound like
    # "Cheng Hao (Ch’eng Hao) (1032–85), Cheng Yi (Ch’eng Yi) (1033–1107)"
    if re.search(r"\(\d{3,4}[–-]\d{2,4}\)", hw):
        for chunk in hw.split(","):
            chunk = chunk.strip()
            no_dates = normalize_nfc(re.sub(r"\(\s*(?:c\.|fl\.|d\.|b\.)?\s*\d{2,4}[–-](?:c\.)?\d{2,4}\s*\)", "", chunk))
            if not no_dates:
                continue
            base = strip_parens(no_dates)
            if base:
                variants.append(base)
            for grp in _PAREN_RE.findall(no_dates):
                if grp.strip():
                    variants.append(grp.strip())
        return variants

    # Special case: multi-term Chinese pair like "daoxin, renxin (tao-hsin, jen-hsin)"
    if "," in hw and not is_biography:
        paren_groups = _PAREN_RE.findall(hw)
        base = strip_parens(hw)
        if len(paren_groups) == 1 and "," in base and re.fullmatch(r"[\w\s’'\-āēīōūü]+(?:,\s*[\w\s’'\-āēīōūü]+)+", base):
            for part in base.split(","):
                part = part.strip()
                if len(part) >= 2:
                    variants.append(part)
            for part in paren_groups[0].split(","):
                part = part.strip()
                if len(part) >= 2:
                    variants.append(part)
            variants.append(base)
            return variants

    # Special case: single qualifier "(or X)" e.g. "Agrippan modes (or tropes)"
    m_or = re.fullmatch(r"(.+?)\s*\(or\s+([^()]+)\)\s*$", hw, re.I)
    if m_or:
        base = m_or.group(1).strip()
        alt = m_or.group(2).strip()
        variants.append(base)
        words = base.split()
        if words:
            variants.append(normalize_nfc(" ".join(words[:-1] + [alt])))
        return variants

    # Special case: optional morpheme glued inside word, e.g. "act(ion)-token"
    if re.search(r"[A-Za-z]\([A-Za-z]+\)", hw) and not is_biography:
        variants.append(normalize_nfc(hw.replace("(", "").replace(")", "")))
        variants.append(normalize_nfc(_PAREN_RE.sub("", hw)))
        return variants

    # General non-biographical headword with parenthetical(s)
    if not is_biography:
        groups = _PAREN_RE.findall(hw)
        base = strip_parens(hw)
        if len(groups) == 1:
            grp = groups[0].strip()
            # Acronym: "cognitive science of religion (CSR)"
            if re.fullmatch(r"[A-Z][A-Z0-9\-]{1,10}", grp):
                variants.append(grp)
                if base:
                    variants.append(base)
            # Leading article qualifier: "seven emotions (the)" -> "seven emotions", "the seven emotions"
            elif grp.lower() in {"the", "a", "an"}:
                if base:
                    variants.append(base)
                    variants.append(normalize_nfc(f"{grp} {base}"))
            # Qualifier "(of ...)" e.g. "Chicago School (of Pragmatism)"
            elif grp.lower().startswith("of "):
                variants.append(normalize_nfc(f"{base} {grp}"))
                if len(base.split()) >= 2 or (base and base[0].isupper()):
                    variants.append(base)
            else:
                # Alternate spelling / romanization e.g. "Daoism (Taoism)", "qi (ch’i)"
                if base:
                    variants.append(base)
                if grp:
                    variants.append(grp)
                    # Also handle "qian, kun (k’un)"
                    if "," in base:
                        for part in base.split(","):
                            p = part.strip()
                            if len(p) >= 2:
                                variants.append(p)
        else:
            # Multiple parens, e.g. "shi¹ (shih¹)" or complex entries
            if base:
                variants.append(base)
            for grp in groups:
                if grp.strip():
                    variants.append(grp.strip())

    return variants


def _expand_biography_name(hw: str) -> list[tuple[str, bool]]:
    """Expand biographical headwords into ``(variant, is_bare_surname)`` pairs."""
    if re.search(r"\(\d{3,4}[–-]\d{2,4}\)", hw):
        # Multi-person entry handled in _expand_parentheticals
        return []

    variants: list[tuple[str, bool]] = []
    parts = [p.strip() for p in hw.split(",")]
    if len(parts) < 2:
        return variants

    surname = parts[0]
    suffix = ""
    if len(parts) >= 3 and re.fullmatch(r"(?:Jr\.?|Sr\.?|II|III|IV|S\.J\.?|O\.P\.?|O\.F\.M\.?)", parts[-1], re.I):
        suffix = parts[-1].rstrip(".") + "." if parts[-1].lower() in {"jr", "sr"} else parts[-1]
        given_raw = ", ".join(parts[1:-1])
    else:
        given_raw = ", ".join(parts[1:])

    given_forms = _expand_person_parens(given_raw)
    suffix_str = f" {suffix}" if suffix else ""

    for gf in given_forms:
        gf_clean = normalize_nfc(gf)
        if not gf_clean:
            continue
        variants.append((f"{gf_clean} {surname}{suffix_str}", False))
        if suffix_str:
            variants.append((f"{gf_clean} {surname}", False))
        variants.append((f"{surname}, {gf_clean}{suffix_str}", False))
        # Also First + Surname for 3+ word given names (e.g. "John Austin" from "John Langshaw Austin")
        g_tokens = gf_clean.split()
        if len(g_tokens) >= 2 and not re.fullmatch(r"[A-Za-z]\.?", g_tokens[0]):
            first = g_tokens[0]
            if first.lower() not in {"sir", "saint", "st.", "st", "lord", "lady", "baron", "count", "meister"}:
                variants.append((f"{first} {surname}", False))
            elif len(g_tokens) >= 3:
                variants.append((f"{g_tokens[1]} {surname}", False))

    # Bare surname (guarded later against non-bio headword collisions)
    if len(surname) >= 3 and "(" not in surname:
        variants.append((surname, True))
        # Particle-stripped surname e.g. "al-Fārābī" -> "Fārābī", "d’Holbach" -> "Holbach"
        stripped_surname = _NAME_PARTICLE_RE.sub("", surname.replace("’", "'")).strip()
        if stripped_surname != surname and len(stripped_surname) >= 4:
            variants.append((stripped_surname, True))

    return variants


def _strip_superscripts(hw: str) -> list[str]:
    """Generate homograph-stripped and ASCII-digit variants for superscript headwords."""
    if not _SUPERSCRIPT_RE.search(hw):
        return []
    out = [
        normalize_nfc(_SUPERSCRIPT_RE.sub("", hw)),
        normalize_nfc(hw.translate(_SUPERSCRIPT_TO_ASCII)),
    ]
    return [x for x in out if x]


_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "in", "on", "to", "for", "by", "as", "at", "from", "with",
}


def _generate_entry_candidates(
    entry: ParsedEntry,
    non_bio_headwords_lower: set[str],
    main_headwords_lower: set[str],
) -> list[str]:
    """Generate all raw synonym candidates for a single final entry."""
    hw = entry.headword
    raw: list[str] = []

    # Always include base headword so typography/diacritic/superscript variants are emitted
    _add_with_variants(raw, hw)

    # Extra synonyms injected during parsing/repairs (e.g. "interchangeability", Appendix aliases)
    for es in entry.extra_synonyms:
        _add_with_variants(raw, es)

    # Superscript homograph stripping ("li¹" -> "li", "li1")
    for sv in _strip_superscripts(hw):
        _add_with_variants(raw, sv)
        if "(" in sv:
            for pv in _expand_parentheticals(sv, entry.is_biography):
                _add_with_variants(raw, pv)

    # Slash compounds ("sat/chit/ānanda")
    if "/" in hw and entry.kind == "main":
        parts = [p.strip() for p in hw.split("/") if p.strip()]
        for p in parts:
            _add_with_variants(raw, p)
        _add_with_variants(raw, "-".join(parts))
        _add_with_variants(raw, " ".join(parts))
        _add_with_variants(raw, "".join(parts))

    # Parenthetical expansions
    for pv in _expand_parentheticals(hw, entry.is_biography):
        _add_with_variants(raw, pv)

    # Biographical comma un-inversion and bare surname
    if entry.is_biography and "," in hw:
        for bvar, is_bare_surname in _expand_biography_name(hw):
            if is_bare_surname and bvar.lower() in non_bio_headwords_lower:
                continue
            if is_bare_surname and fold_text(bvar) in non_bio_headwords_lower:
                continue
            _add_with_variants(raw, bvar)
    elif not entry.is_biography and hw.count(",") == 1 and entry.kind == "main":
        # Concept inversion: "knowledge, tacit" -> "tacit knowledge"
        uninv = uninvert_comma(hw)
        if uninv:
            _add_with_variants(raw, uninv)
            # "absolute, the" -> bare "absolute" if not colliding with another main headword
            left, right = (part.strip() for part in hw.split(",", 1))
            if right.lower() == "the" and left.lower() not in main_headwords_lower:
                _add_with_variants(raw, left)

    # Also apply simple typo/diacritic expansion for non-ASCII or smart-punct headwords in index entries
    if entry.kind == "name_index" and "," in hw:
        for bvar, is_bare_surname in _expand_biography_name(hw):
            if is_bare_surname and (
                bvar.lower() in non_bio_headwords_lower
                or fold_text(bvar) in non_bio_headwords_lower
            ):
                continue
            _add_with_variants(raw, bvar)

    return raw


def generate_synonyms(
    final_entries: list[ParsedEntry],
    aliased_by_target_id: dict[str, list[str]],
    dict_see_labels_by_target_id: dict[str, list[str]],
    dropped_log: list[str] | None = None,
) -> dict[str, list[str]]:
    """Build validated, deduplicated synonym lists keyed by ``entry.entry_id``.

    Applies guardrails:
    - UTF-8 byte length < 256, no NUL/CR/LF, NFC normalized
    - Drops bare stopwords (e.g. "the", "a", "an")
    - Drops any synonym colliding ASCII-case-insensitively with an existing .idx headword
    - Deduplicates pure ASCII case variants pointing to the same target
    - Skips ambiguous or colliding ``dict-see`` display labels
    """
    main_headwords_lower = {e.headword.lower() for e in final_entries}
    main_headwords_ascii = {
        fold_text(e.headword) for e in final_entries if not e.is_biography and e.kind == "main"
    }
    non_bio_headwords_lower = {
        e.headword.lower() for e in final_entries if not e.is_biography and e.kind == "main"
    } | main_headwords_ascii
    idx_ascii_lower: set[bytes] = {
        e.headword.encode("utf-8").translate(_ASCII_LOWER_TRANS) for e in final_entries
    }

    # Determine which dict-see display labels map unambiguously to a single target_id
    label_targets: dict[str, set[str]] = defaultdict(set)
    label_canon: dict[str, str] = {}
    for target_id, labels in dict_see_labels_by_target_id.items():
        for lbl in labels:
            clean = normalize_nfc(lbl)
            if not clean or ", " in clean:
                continue
            key = fold_text(clean)
            if not key:
                continue
            label_targets[key].add(target_id)
            label_canon.setdefault(key, clean)

    raw_by_entry: dict[str, list[str]] = {}
    for entry in final_entries:
        cands = _generate_entry_candidates(
            entry,
            non_bio_headwords_lower=non_bio_headwords_lower,
            main_headwords_lower=main_headwords_lower,
        )

        # Redirected See-only alias headwords
        for alias_hw in aliased_by_target_id.get(entry.entry_id, []):
            _add_with_variants(cands, alias_hw)
            uninv = uninvert_comma(alias_hw)
            if uninv:
                _add_with_variants(cands, uninv)
            for pv in _expand_parentheticals(alias_hw, entry.is_biography):
                _add_with_variants(cands, pv)

        # Unambiguous editor-curated dict-see display labels
        for lbl in dict_see_labels_by_target_id.get(entry.entry_id, []):
            clean = normalize_nfc(lbl)
            if not clean or ", " in clean:
                continue
            key = fold_text(clean)
            if len(label_targets.get(key, set())) == 1:
                if clean.lower() not in main_headwords_lower or clean.lower() == entry.headword.lower():
                    _add_with_variants(cands, clean)

        raw_by_entry[entry.entry_id] = cands

    # Validate & deduplicate per entry (preferring first/canonical casing for ASCII case-equivalent strings)
    final_map: dict[str, list[str]] = {}
    for entry in final_entries:
        seen_ascii: set[bytes] = set()
        valid: list[str] = []

        for cand in raw_by_entry.get(entry.entry_id, []):
            norm = normalize_nfc(cand)
            if not norm:
                continue
            if any(ch in norm for ch in ("\x00", "\r", "\n")):
                if dropped_log is not None:
                    dropped_log.append(f"{entry.headword}: control char in {norm!r}")
                continue
            b = norm.encode("utf-8")
            if len(b) >= 256:
                if dropped_log is not None:
                    dropped_log.append(f"{entry.headword}: syn >= 256 bytes ({len(b)}): {norm[:80]!r}")
                continue
            if norm.lower() in _STOPWORDS:
                continue
            if norm == entry.headword:
                continue
            key_ascii = b.translate(_ASCII_LOWER_TRANS)
            # Never shadow any existing .idx headword (e.g. 'pa' from 'wang, ba' shadowing 'PA')
            if key_ascii in idx_ascii_lower:
                continue
            if key_ascii in seen_ascii:
                continue
            seen_ascii.add(key_ascii)
            valid.append(norm)

        final_map[entry.entry_id] = valid

    return final_map


_ASCII_LOWER_TRANS = bytes.maketrans(
    bytes(range(65, 91)),
    bytes(range(97, 123)),
)


def _entry_kind_rank(entry: ParsedEntry) -> int:
    if entry.kind == "main" and not entry.is_see_only:
        return 0
    if entry.kind == "main" and entry.is_see_only:
        return 1
    if entry.kind == "appendix":
        return 2
    return 3


def _natural_sort_key(word: str) -> tuple[str, str]:
    """Sort naturally with superscript digits mapped to ASCII digits (li¹ < li² < li³)."""
    return (fold_text(word), word.translate(_SUPERSCRIPT_TO_ASCII).lower())


def resolve_multi_target_synonyms(
    final_entries: list[ParsedEntry],
    synonyms_map: dict[str, list[str]],
) -> tuple[dict[str, list[str]], list[tuple[str, list[str], list[str]]]]:
    """Convert multi-target ``.syn`` keys into crisp ``.idx`` disambiguation entries.

    Because ``sdcv 0.5.2`` (used by KOReader) returns only a single entry for
    duplicate ``.syn`` keys, ambiguous keys pointing to 2+ distinct entries are
    removed from ``.syn`` and emitted as clickable disambiguation entries in ``.idx``.

    Returns ``(updated_synonyms_map, disambiguation_specs)`` where each spec is
    ``(canonical_headword, ordered_target_headwords, extra_synonyms)``.
    """
    entry_by_id: dict[str, ParsedEntry] = {e.entry_id: e for e in final_entries}
    used_ascii_keys: set[bytes] = {
        e.headword.encode("utf-8").translate(_ASCII_LOWER_TRANS) for e in final_entries
    }

    key_to_items: dict[bytes, list[tuple[str, str]]] = defaultdict(list)
    for entry in final_entries:
        for syn in synonyms_map.get(entry.entry_id, []):
            k = syn.encode("utf-8").translate(_ASCII_LOWER_TRANS)
            key_to_items[k].append((syn, entry.entry_id))

    # Track keys removed from individual entries and keys reserved for disambiguation
    removed_keys: set[bytes] = set()
    keep_only_target: dict[bytes, str] = {}
    disambig_raw: list[tuple[bytes, str, list[str]]] = []

    for k, items in key_to_items.items():
        unique_ids = list(dict.fromkeys(eid for _, eid in items))
        if len(unique_ids) <= 1:
            continue

        # Collapse trivial duplicates where all targets resolve to the same single underlying entry
        root_ids: set[str] = set()
        for eid in unique_ids:
            e = entry_by_id[eid]
            if e.is_see_only and len(e.see_refs) == 1 and e.see_refs[0].resolved_target_id in entry_by_id:
                root_ids.add(e.see_refs[0].resolved_target_id)  # type: ignore[arg-type]
            else:
                root_ids.add(eid)
        if len(root_ids) == 1:
            winner = next(iter(root_ids))
            keep_only_target[k] = winner
            continue

        removed_keys.add(k)
        # Prefer canonical form with uppercase letters and diacritics (e.g. 'Lewis', 'Mill', 'ar-Rāzī')
        forms = [syn for syn, _ in items]
        canonical = max(
            forms,
            key=lambda s: (
                sum(1 for c in s if c.isupper()),
                sum(1 for c in s if ord(c) > 127),
                -forms.index(s),
            ),
        )
        ordered_entries = sorted(
            (entry_by_id[eid] for eid in unique_ids),
            key=lambda e: (_entry_kind_rank(e), _natural_sort_key(e.headword)),
        )
        disambig_raw.append((k, canonical, [e.headword for e in ordered_entries]))

    # Rebuild per-entry synonym lists without removed or shadowed duplicate keys
    updated_map: dict[str, list[str]] = {}
    remaining_syn_keys: set[bytes] = set()
    for entry in final_entries:
        new_syns: list[str] = []
        for syn in synonyms_map.get(entry.entry_id, []):
            k = syn.encode("utf-8").translate(_ASCII_LOWER_TRANS)
            if k in removed_keys:
                continue
            if k in keep_only_target and keep_only_target[k] != entry.entry_id:
                continue
            new_syns.append(syn)
            remaining_syn_keys.add(k)
        updated_map[entry.entry_id] = new_syns

    # Reserve canonical disambiguation keys before assigning optional lower/folded aliases
    for k, _, _ in disambig_raw:
        used_ascii_keys.add(k)

    disambig_specs: list[tuple[str, list[str], list[str]]] = []
    for _, canonical, targets in sorted(disambig_raw, key=lambda item: _natural_sort_key(item[1])):
        extras: list[str] = []
        candidates: list[str] = []
        if any(c.isupper() and ord(c) > 127 for c in canonical):
            candidates.append(canonical.lower())
        if any(ord(c) > 127 for c in canonical):
            folded = normalize_nfc(fold_diacritics_keep_case(canonical))
            if folded and folded != canonical:
                candidates.append(folded)
        for cand in candidates:
            ck = cand.encode("utf-8").translate(_ASCII_LOWER_TRANS)
            if ck not in used_ascii_keys and ck not in remaining_syn_keys:
                extras.append(cand)
                remaining_syn_keys.add(ck)
        disambig_specs.append((canonical, targets, extras))

    return updated_map, disambig_specs


def stardict_sort_key(word: str) -> tuple[bytes, bytes]:
    """Exact StarDict sort order matching C ``g_ascii_strcasecmp`` + ``strcmp``."""
    b = word.encode("utf-8")
    return (b.translate(_ASCII_LOWER_TRANS), b)


def count_see_reasons(aliased_see_map: list[dict[str, str]]) -> dict[str, int]:
    """Summarize hybrid See-alias reasons for reporting."""
    return dict(Counter(item["reason"] for item in aliased_see_map))
