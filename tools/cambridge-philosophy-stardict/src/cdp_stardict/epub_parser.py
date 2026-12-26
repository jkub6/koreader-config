"""Parse The Cambridge Dictionary of Philosophy EPUB into structured entries."""

from __future__ import annotations

import copy
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from cdp_stardict.models import (
    BookMetadata,
    ConversionReport,
    ParsedEntry,
    SeeRef,
    Subsection,
)
from cdp_stardict.synonyms import fold_text, normalize_nfc, strip_parens

XHTML_NS = "http://www.w3.org/1999/xhtml"
NS = f"{{{XHTML_NS}}}"

_SUP_DIGIT_MAP = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
_BIO_DATE_RE = re.compile(r"\(\s*(?:c\.|fl\.|d\.|b\.)?\s*\d{2,4}")
_BIO_WORD_RE = re.compile(
    r"\b(?:philosopher|theologian|logician|mathematician|physicist|psychologist|"
    r"economist|jurist|historian|writer|scholar|professor|thinker|moralist|"
    r"scientist|linguist|novelist|poet|statesman|mystic|bishop|friar|monk|"
    r"priest|cardinal|saint|founder|exponent|defender|advocate|author|born|"
    r"pen name|also called|called\s+[A-Z]|biologist|astronomer|sociologist|"
    r"critic|essayist|educator|humanist|physician|chemist|politician|activist|"
    r"reformer|hermeneuticist|phenomenologist|epistemologist|metaphysician|"
    r"ethicist|classicist|orientalist|commentator|rhetorician|grammarian)\b",
    re.I,
)
_AUTHOR_SPLIT_RE = re.compile(r"(,\s*and\s+|,\s+|\s+and\s+|\s*&\s*)")
_LETTER_FILE_RE = re.compile(r"(?:^|/)dictionary-letter(\d+)\.html$")
_TYPO_LINK_ALIASES = {
    "antifact": "artifact",
    "mill j s": "mill john stuart",
}


def strip_ns(tag: str) -> str:
    """Strip the XHTML namespace prefix from an ElementTree tag."""
    if tag.startswith(NS):
        return tag[len(NS) :]
    return tag


def element_text(el: ET.Element) -> str:
    """Extract normalized plain text from an element."""
    return re.sub(r"\s+", " ", normalize_nfc("".join(el.itertext()))).strip()


def _extract_headword(heading_el: ET.Element) -> tuple[str, str]:
    """Return ``(plain_headword, inner_html)`` converting ``<sup>`` digits to Unicode."""
    parts_plain: list[str] = []
    parts_html: list[str] = []

    def walk(node: ET.Element, in_sup: bool = False) -> None:
        tag = strip_ns(node.tag)
        if tag == "sup":
            if node.text:
                parts_plain.append(node.text.translate(_SUP_DIGIT_MAP))
                parts_html.append(f"<sup>{_esc(node.text)}</sup>")
            for ch in node:
                walk(ch, in_sup=True)
                if ch.tail:
                    parts_plain.append(ch.tail.translate(_SUP_DIGIT_MAP))
                    parts_html.append(f"<sup>{_esc(ch.tail)}</sup>")
            return

        html_open = ""
        html_close = ""
        cls = node.attrib.get("class", "")
        if tag == "span" and cls == "italic":
            html_open, html_close = "<i>", "</i>"
        elif tag == "span" and cls == "bold":
            html_open, html_close = "<b>", "</b>"
        elif tag == "span" and cls == "bolditalic":
            html_open, html_close = "<b><i>", "</i></b>"

        if html_open:
            parts_html.append(html_open)
        if node.text:
            parts_plain.append(node.text.translate(_SUP_DIGIT_MAP) if in_sup else node.text)
            parts_html.append(_esc(node.text))
        for ch in node:
            walk(ch, in_sup=in_sup)
            if ch.tail:
                parts_plain.append(ch.tail.translate(_SUP_DIGIT_MAP) if in_sup else ch.tail)
                parts_html.append(_esc(ch.tail))
        if html_close:
            parts_html.append(html_close)

    walk(heading_el)
    plain = normalize_nfc("".join(parts_plain))
    inner_html = re.sub(r"\s+", " ", "".join(parts_html)).strip()
    return plain, inner_html


def _esc(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _norm_initial_key(token: str, lower: bool = True) -> str:
    """Normalize contributor initials for robust matching."""
    t = token.strip()
    t = t.replace("β", "ss").replace("ß", "ss")
    t = re.sub(r"[\s.]+", "", t)
    return t.lower() if lower else t


def _fix_name_typos(name: str) -> str:
    """Fix publisher character typo where Greek beta was used for German eszett."""
    return normalize_nfc(name.replace("β", "ß"))


def _split_contributor_entries(text: str) -> list[str]:
    """Split a contributor's trailing article list into lowercase entry titles."""
    items: list[str] = []
    for raw in re.split(r"[;,]", text):
        cleaned = fold_text(raw)
        if cleaned:
            items.append(cleaned)
    return items


class ContributorResolver:
    """Maps contributor initial tokens to full names using ``contributors.html``."""

    def __init__(self) -> None:
        self.by_exact_key: dict[str, list[str]] = {}
        self.by_key: dict[str, list[str]] = {}
        self.by_entry: dict[str, list[tuple[str, str]]] = {}

    @classmethod
    def from_epub(cls, zf: zipfile.ZipFile) -> "ContributorResolver":
        resolver = cls()
        contrib_path = _find_member(zf, "OEBPS/Text/contributors.html")
        if not contrib_path:
            return resolver

        root = ET.fromstring(zf.read(contrib_path))
        for bio in root.iter(f"{NS}div"):
            if bio.attrib.get("class") != "bio":
                continue
            name_span = bio.find(f"{NS}span[@class='contrib-name']")
            if name_span is None:
                continue
            raw_text = element_text(name_span)
            m = re.match(r"^(.+?)\s*\(([^)]+)\)\s*$", raw_text)
            if not m:
                continue
            full_name = _fix_name_typos(m.group(1))
            orig_init = _fix_name_typos(m.group(2))
            exact_key = _norm_initial_key(orig_init, lower=False)
            exact_names = resolver.by_exact_key.setdefault(exact_key, [])
            if full_name not in exact_names:
                exact_names.append(full_name)
            key = _norm_initial_key(orig_init, lower=True)
            names = resolver.by_key.setdefault(key, [])
            if full_name not in names:
                names.append(full_name)

            # Extract trailing entry list after the institution span.italic (or after contrib-name)
            inst_span = bio.find(f"{NS}span[@class='italic']")
            trailing = ""
            if inst_span is not None and inst_span.tail:
                trailing = inst_span.tail
            elif name_span.tail:
                trailing = name_span.tail
            if trailing:
                for item in _split_contributor_entries(trailing):
                    entries_list = resolver.by_entry.setdefault(item, [])
                    pair = (full_name, orig_init)
                    if pair not in entries_list:
                        entries_list.append(pair)

        return resolver

    def resolve(
        self,
        author_raw: str | None,
        headword: str,
        mode: str,
        unresolved_log: list[str] | None = None,
    ) -> str | None:
        if not author_raw:
            return None
        cleaned = re.sub(r"\s+", " ", normalize_nfc(author_raw)).strip()
        if mode == "initials":
            return cleaned.replace("β", "ß")

        parts = _AUTHOR_SPLIT_RE.split(cleaned)
        out: list[str] = []
        hw_key = fold_text(headword)
        hw_base_key = fold_text(strip_parens(headword))

        for idx, part in enumerate(parts):
            if idx % 2 == 1:
                sep = part
                if "&" in sep:
                    sep = " and "
                out.append(sep)
                continue
            token = part.strip()
            if not token:
                continue
            display_tok = token.replace("β", "ß")
            exact_key = _norm_initial_key(token, lower=False)
            key = _norm_initial_key(token, lower=True)
            matched_name: str | None = None

            if exact_key in self.by_exact_key and len(self.by_exact_key[exact_key]) == 1:
                matched_name = self.by_exact_key[exact_key][0]
            elif key in self.by_key and len(self.by_key[key]) == 1:
                matched_name = self.by_key[key][0]
            else:
                # Entry-list fallback for publisher typos like F.L. -> Florian Steinberger, S.P. -> Stefano Poggi
                candidates = self.by_entry.get(hw_key) or self.by_entry.get(hw_base_key) or []
                if len(candidates) == 1:
                    matched_name = candidates[0][0]
                elif len(candidates) > 1:
                    best = max(
                        candidates,
                        key=lambda pair: len(set(key) & set(_norm_initial_key(pair[1]))),
                    )
                    if set(key) & set(_norm_initial_key(best[1])):
                        matched_name = best[0]

            if matched_name:
                out.append(f"{matched_name} ({display_tok})")
            else:
                out.append(display_tok)
                if unresolved_log is not None:
                    unresolved_log.append(f"{headword}: {token!r} (from {cleaned!r})")

        return normalize_nfc("".join(out))


def _find_member(zf: zipfile.ZipFile, suffix: str) -> str | None:
    names = zf.namelist()
    if suffix in names:
        return suffix
    base = suffix.split("/")[-1]
    for name in names:
        if name.endswith("/" + base) or name == base:
            return name
    return None


def parse_metadata(zf: zipfile.ZipFile) -> BookMetadata:
    """Extract bibliographic metadata from OPF and imprints page."""
    meta = BookMetadata()
    opf_candidates = [n for n in zf.namelist() if n.endswith(".opf")]
    if opf_candidates:
        opf = zf.read(opf_candidates[0]).decode("utf-8", errors="replace")
        m_title = re.search(r"<dc:title[^>]*>(.*?)</dc:title>", opf, re.S)
        if m_title:
            meta.title = normalize_nfc(m_title.group(1))
        creators = [normalize_nfc(c) for c in re.findall(r"<dc:creator[^>]*>(.*?)</dc:creator>", opf, re.S)]
        if creators:
            meta.author = " & ".join(creators) + " (eds.)"
        m_pub = re.search(r"<dc:publisher[^>]*>(.*?)</dc:publisher>", opf, re.S)
        if m_pub:
            meta.publisher = normalize_nfc(m_pub.group(1))
        m_date = re.search(r"<dc:date[^>]*>(\d{4})", opf)
        if m_date:
            meta.year = m_date.group(1)

    title_info = _find_member(zf, "OEBPS/Text/title-info.html")
    if title_info:
        body_text = element_text(ET.fromstring(zf.read(title_info)).find(f"{NS}body") or ET.Element("body"))
        m_ed = re.search(r"(First|Second|Third|Fourth|Fifth)\s+Edition", body_text, re.I)
        if m_ed:
            meta.edition = m_ed.group(0)
    return meta


def _parse_see_span(span: ET.Element, source_basename: str) -> SeeRef | None:
    a = span.find(f"{NS}a")
    if a is None:
        return None
    display = element_text(a)
    href = a.attrib.get("href", "")
    if href.startswith("#"):
        return SeeRef(display=display, href_file=source_basename, href_id=href[1:])
    if "#" in href:
        hf, hid = href.split("#", 1)
        return SeeRef(display=display, href_file=hf.split("/")[-1], href_id=hid)
    return SeeRef(display=display, href_file=href.split("/")[-1], href_id="")


def _collect_nested_entry(
    div: ET.Element,
    source_basename: str,
    level: int,
    subsections: list[Subsection],
    see_refs: list[SeeRef],
    author_holder: list[str | None],
    absorbed_ids: list[str],
) -> None:
    """Recursively flatten nested ``div.dictionary-entry`` nodes into subsections."""
    for ch in div:
        tag = strip_ns(ch.tag)
        cls = ch.attrib.get("class", "")
        if tag in ("h4", "h5", "h6"):
            eid = ch.attrib.get("id")
            if eid:
                absorbed_ids.append(eid)
            title_text, title_html = _extract_headword(ch)
            subsections.append(Subsection(level=level, title_text=title_text, title_html=title_html))
        elif tag == "div" and cls == "dictionary-content":
            if not subsections:
                subsections.append(Subsection(level=level, title_text="", title_html=""))
            for child in ch:
                subsections[-1].content_elements.append(copy.deepcopy(child))
        elif tag == "div" and cls == "dictionary-entry":
            _collect_nested_entry(
                ch,
                source_basename,
                min(level + 1, 4),
                subsections,
                see_refs,
                author_holder,
                absorbed_ids,
            )
        elif tag == "span" and cls == "dict-see":
            ref = _parse_see_span(ch, source_basename)
            if ref is not None:
                see_refs.append(ref)
        elif tag == "div" and cls == "author":
            author_holder[0] = element_text(ch)


def _first_folded_letter(headword: str) -> str:
    folded = fold_text(headword)
    for ch in folded:
        if "a" <= ch <= "z":
            return ch
    return ""


def _detect_biography(entry: ParsedEntry) -> bool:
    """Classify whether a full entry is biographical."""
    if entry.kind != "main" or entry.is_see_only:
        return False
    hw = entry.headword
    opening = normalize_nfc(" ".join("".join(el.itertext()) for el in entry.content_elements))[:200]
    if re.search(r",\s*the$", hw, re.I):
        return False
    if _BIO_DATE_RE.search(opening[:160]):
        # Exclude historical eras/texts like "Lushichunqiu ... (403–221 B.C.)" when single-token lowercase
        if "," in hw or (hw and hw[0].isupper() and _BIO_WORD_RE.search(opening)):
            # Double check non-bio comma concepts like "adverbs, logic of"
            if "," in hw:
                left, right = (p.strip() for p in hw.split(",", 1))
                if left and left[0].islower() and not left.startswith(("al-", "d’", "d'", "de ", "di ", "van ", "von ")):
                    return False
                if right and right[0].islower():
                    return False
            return True
    if "," in hw:
        left, right = (p.strip() for p in hw.split(",", 1))
        starts_person_like = (
            left
            and (left[0].isupper() or left.startswith(("al-", "d’", "d'", "de ", "di ", "van ", "von ")))
            and right
            and (right[0].isupper() or right.startswith("("))
        )
        if starts_person_like and _BIO_WORD_RE.search(opening):
            return True
    return False


def _parse_letter_file(
    zf: zipfile.ZipFile,
    member_name: str,
    expected_letter: str,
    id_redirects: dict[str, str],
    report: ConversionReport,
) -> list[ParsedEntry]:
    source_basename = member_name.split("/")[-1]
    root = ET.fromstring(zf.read(member_name))
    body = root.find(f"{NS}body")
    if body is None:
        return []

    raw_entries: list[ParsedEntry] = []
    for dl in body.iter(f"{NS}div"):
        if dl.attrib.get("class") != "dictionary-letter":
            continue
        for div in dl:
            if strip_ns(div.tag) != "div" or div.attrib.get("class") != "dictionary-entry":
                continue

            heading: ET.Element | None = None
            content_elements: list[ET.Element] = []
            subsections: list[Subsection] = []
            see_refs: list[SeeRef] = []
            author_holder: list[str | None] = [None]
            absorbed_ids: list[str] = []

            for ch in div:
                tag = strip_ns(ch.tag)
                cls = ch.attrib.get("class", "")
                if tag == "h4" and heading is None:
                    heading = ch
                elif tag == "div" and cls == "dictionary-content":
                    for sub in ch:
                        content_elements.append(copy.deepcopy(sub))
                elif tag == "div" and cls == "dictionary-entry":
                    _collect_nested_entry(
                        ch,
                        source_basename,
                        level=3,
                        subsections=subsections,
                        see_refs=see_refs,
                        author_holder=author_holder,
                        absorbed_ids=absorbed_ids,
                    )
                elif tag == "span" and cls == "dict-see":
                    ref = _parse_see_span(ch, source_basename)
                    if ref is not None:
                        see_refs.append(ref)
                elif tag == "div" and cls == "author":
                    author_holder[0] = element_text(ch)

            if heading is None:
                continue

            entry_id = heading.attrib.get("id", "")
            hw, hw_html = _extract_headword(heading)
            for aid in absorbed_ids:
                if entry_id:
                    id_redirects[aid] = entry_id
            if subsections:
                report.repaired_entries.append(
                    f"Flattened {len(subsections)} nested subsection(s) into '{hw}' ({entry_id})"
                )

            is_see_only = not content_elements and not subsections and bool(see_refs)
            entry = ParsedEntry(
                entry_id=entry_id,
                source_file=source_basename,
                headword=hw,
                headword_html=hw_html,
                content_elements=content_elements,
                subsections=subsections,
                see_refs=see_refs,
                author_raw=author_holder[0],
                is_see_only=is_see_only,
                kind="main",
            )

            # Repair broken split headword: e.g. "interchangeability" + <p><span class="bolditalic">salva veritate</span>.</p> + See ...
            if (
                len(entry.content_elements) == 1
                and not entry.subsections
                and entry.see_refs
                and entry.author_raw is None
            ):
                only_p = entry.content_elements[0]
                if strip_ns(only_p.tag) == "p":
                    bi = only_p.find(f"{NS}span[@class='bolditalic']")
                    p_text = element_text(only_p).rstrip(".").strip()
                    if bi is not None and len(p_text) <= 40 and element_text(bi).rstrip(".").strip() == p_text:
                        orig_hw = entry.headword
                        entry.extra_synonyms.append(orig_hw)
                        entry.headword = normalize_nfc(f"{orig_hw} {p_text}")
                        entry.headword_html = f"{entry.headword_html} <b><i>{_esc(p_text)}</i></b>"
                        entry.content_elements = []
                        entry.is_see_only = True
                        report.repaired_entries.append(
                            f"Merged split headword '{orig_hw}' -> '{entry.headword}' ({entry.entry_id})"
                        )

            raw_entries.append(entry)

    # Repair broken split subsections (e.g. philosophy of mind c01505-3650..c01505-3655)
    merged: list[ParsedEntry] = []
    i = 0
    while i < len(raw_entries):
        cur = raw_entries[i]
        if (
            cur.content_elements
            and cur.author_raw is None
            and not cur.see_refs
            and not cur.is_see_only
            and i + 1 < len(raw_entries)
            and _first_folded_letter(raw_entries[i + 1].headword) != expected_letter
        ):
            j = i + 1
            absorbed_names: list[str] = []
            while j < len(raw_entries):
                nxt = raw_entries[j]
                if _first_folded_letter(nxt.headword) == expected_letter:
                    break
                cur.subsections.append(
                    Subsection(
                        level=3,
                        title_text=nxt.headword,
                        title_html=nxt.headword_html,
                        content_elements=nxt.content_elements,
                    )
                )
                for sub in nxt.subsections:
                    cur.subsections.append(sub)
                if nxt.entry_id:
                    id_redirects[nxt.entry_id] = cur.entry_id
                absorbed_names.append(f"{nxt.headword} ({nxt.entry_id})")
                j += 1
                if nxt.see_refs or nxt.author_raw is not None:
                    cur.see_refs.extend(nxt.see_refs)
                    cur.author_raw = nxt.author_raw
                    break
            report.repaired_entries.append(
                f"Merged {len(absorbed_names)} split subsection(s) into '{cur.headword}' ({cur.entry_id}): "
                + ", ".join(absorbed_names)
            )
            merged.append(cur)
            i = j
            continue
        merged.append(cur)
        i += 1

    for entry in merged:
        entry.is_biography = _detect_biography(entry)

    return merged


def _parse_appendix(zf: zipfile.ZipFile) -> ParsedEntry | None:
    app_path = _find_member(zf, "OEBPS/Text/appendix.html")
    if not app_path:
        return None
    root = ET.fromstring(zf.read(app_path))
    body = root.find(f"{NS}body")
    if body is None:
        return None

    h2 = body.find(f".//{NS}h2[@class='appendix']")
    entry_id = h2.attrib.get("id", "c01505-5343") if h2 is not None else "c01505-5343"
    headword = element_text(h2) if h2 is not None else "Appendix of Special Symbols and Logical Notation"
    content_elements: list[ET.Element] = []

    app_div = body.find(f".//{NS}div[@class='appendix']")
    container = app_div if app_div is not None else body
    author_raw: str | None = None
    for ch in container:
        tag = strip_ns(ch.tag)
        cls = ch.attrib.get("class", "")
        if tag == "h2":
            continue
        if tag == "div" and cls == "author":
            author_raw = element_text(ch)
            continue
        content_elements.append(copy.deepcopy(ch))

    return ParsedEntry(
        entry_id=entry_id,
        source_file=app_path.split("/")[-1],
        headword=headword,
        headword_html=_esc(headword),
        content_elements=content_elements,
        author_raw=author_raw,
        is_see_only=False,
        is_biography=False,
        kind="appendix",
        extra_synonyms=[
            "Appendix of Special Symbols",
            "Special Symbols",
            "Logical Notation (Appendix)",
            "Appendix of Special Symbols and Logical Notation",
        ],
    )


def _parse_name_index(
    zf: zipfile.ZipFile,
    id_redirects: dict[str, str],
    existing_folded_headwords: set[str],
    report: ConversionReport,
) -> list[ParsedEntry]:
    idx_path = _find_member(zf, "OEBPS/Text/index.html")
    if not idx_path:
        return []
    root = ET.fromstring(zf.read(idx_path))
    entries: list[ParsedEntry] = []
    seen_names: set[str] = set()

    for div in root.iter(f"{NS}div"):
        if div.attrib.get("class") != "index0":
            continue
        sp = div.find(f"{NS}span[@class='index-entry']")
        if sp is None:
            continue
        name = normalize_nfc(element_text(sp).rstrip(":").strip())
        if not name:
            continue
        f_name = fold_text(name)
        if f_name in existing_folded_headwords or f_name in seen_names:
            report.name_index_skipped_overlap += 1
            continue
        seen_names.add(f_name)

        entry_id = sp.attrib.get("id", f"idx-{len(entries)}")
        refs: list[SeeRef] = []
        for a in div.findall(f"{NS}a"):
            href = a.attrib.get("href", "")
            if href.startswith("#"):
                hf, hid = idx_path.split("/")[-1], href[1:]
            elif "#" in href:
                hf, hid = href.split("#", 1)
                hf = hf.split("/")[-1]
            else:
                continue
            resolved = id_redirects.get(hid, hid)
            refs.append(
                SeeRef(
                    display=element_text(a),
                    href_file=hf,
                    href_id=hid,
                    resolved_target_id=resolved,
                )
            )
        if not refs:
            continue
        entries.append(
            ParsedEntry(
                entry_id=entry_id,
                source_file=idx_path.split("/")[-1],
                headword=name,
                headword_html=_esc(name),
                see_refs=refs,
                is_see_only=False,
                is_biography=False,
                kind="name_index",
            )
        )
    return entries


def _has_four_char_overlap(a: str, b: str) -> bool:
    ac = a.replace(" ", "")
    bc = b.replace(" ", "")
    if len(ac) < 4 or len(bc) < 4:
        return ac in bc or bc in ac
    return any(ac[i : i + 4] in bc for i in range(len(ac) - 3))


def _repair_see_refs(
    entries: list[ParsedEntry],
    id_redirects: dict[str, str],
    report: ConversionReport,
) -> dict[str, ParsedEntry]:
    """Resolve and repair corrupted ``dict-see`` links across all entries."""
    id_to_entry: dict[str, ParsedEntry] = {e.entry_id: e for e in entries if e.entry_id}
    # Sort so full main entries take priority over stubs and appendix entries
    sorted_entries = sorted(
        entries,
        key=lambda e: (0 if (e.kind == "main" and not e.is_see_only) else 1 if e.kind == "appendix" else 2),
    )
    fold_to_ids: dict[str, list[str]] = {}
    base_fold_to_ids: dict[str, list[str]] = {}
    for e in sorted_entries:
        if not e.entry_id:
            continue
        fk = fold_text(e.headword)
        if fk:
            fold_to_ids.setdefault(fk, []).append(e.entry_id)
        bfk = fold_text(strip_parens(e.headword))
        if bfk:
            base_fold_to_ids.setdefault(bfk, []).append(e.entry_id)

    for entry in entries:
        if entry.kind == "name_index":
            # Ensure name-index refs use valid target IDs
            for ref in entry.see_refs:
                tid = id_redirects.get(ref.href_id, ref.href_id)
                ref.resolved_target_id = tid if tid in id_to_entry else None
            continue

        for ref in entry.see_refs:
            orig_tid = ref.href_id
            tid = id_redirects.get(orig_tid, orig_tid)
            target = id_to_entry.get(tid)
            d = fold_text(ref.display)
            repaired_reason: str | None = None

            if target is None:
                # Broken/missing anchor: resolve by display text if uniquely/cleanly available
                matches = fold_to_ids.get(d) or base_fold_to_ids.get(d)
                if matches:
                    ref.resolved_target_id = matches[0]
                    repaired_reason = "missing-anchor"
                else:
                    ref.resolved_target_id = None
                    repaired_reason = "unresolvable-missing-anchor"
            elif tid == entry.entry_id:
                # Self-link bug (e.g. ecofact -> See Antifact (#self))
                lookup_d = _TYPO_LINK_ALIASES.get(d, d)
                matches = fold_to_ids.get(lookup_d) or base_fold_to_ids.get(lookup_d)
                if matches and matches[0] != entry.entry_id:
                    ref.resolved_target_id = matches[0]
                    if d in _TYPO_LINK_ALIASES:
                        ref.display = id_to_entry[matches[0]].headword.title()
                    repaired_reason = "self-link"
                else:
                    ref.resolved_target_id = None
                    repaired_reason = "unresolvable-self-link"
            else:
                t = fold_text(target.headword)
                t_base = fold_text(strip_parens(target.headword))
                if target.kind == "appendix":
                    ref.resolved_target_id = tid
                elif d in fold_to_ids and tid not in fold_to_ids[d]:
                    # Display text EXACTLY matches another headword while href points elsewhere
                    if d != t and d != t_base and not t.startswith(d + " ") and not t_base.startswith(d + " ") and d not in t:
                        ref.resolved_target_id = fold_to_ids[d][0]
                        repaired_reason = "exact-headword-mismatch"
                    else:
                        ref.resolved_target_id = tid
                elif (
                    d
                    and ", " not in ref.display
                    and not _has_four_char_overlap(d, t)
                    and not _has_four_char_overlap(d, t_base)
                ):
                    # Zero overlap (e.g. Lushichunqiu: "Huainanzi" -> "humanism")
                    matches = fold_to_ids.get(d) or base_fold_to_ids.get(d)
                    if matches:
                        ref.resolved_target_id = matches[0]
                        repaired_reason = "zero-overlap-relinked"
                    else:
                        ref.resolved_target_id = None
                        repaired_reason = "zero-overlap-unlinked"
                else:
                    ref.resolved_target_id = tid

            if repaired_reason:
                old_target_hw = id_to_entry[tid].headword if tid in id_to_entry else orig_tid
                new_target_hw = (
                    id_to_entry[ref.resolved_target_id].headword
                    if ref.resolved_target_id and ref.resolved_target_id in id_to_entry
                    else None
                )
                ref.repaired_from = old_target_hw
                report.repaired_links.append(
                    {
                        "entry": entry.headword,
                        "display": ref.display,
                        "old_target": old_target_hw,
                        "new_target": new_target_hw,
                        "reason": repaired_reason,
                    }
                )

    return id_to_entry


def parse_epub(
    epub_path: Path,
    include_appendix: bool = True,
    include_name_index: bool = True,
    author_mode: str = "full",
    report: ConversionReport | None = None,
) -> tuple[list[ParsedEntry], dict[str, ParsedEntry], dict[str, str], BookMetadata]:
    """Parse the entire EPUB into entries, ID maps, redirects, and metadata."""
    if report is None:
        report = ConversionReport()

    id_redirects: dict[str, str] = {}
    entries: list[ParsedEntry] = []

    with zipfile.ZipFile(epub_path, "r") as zf:
        metadata = parse_metadata(zf)
        contributors = ContributorResolver.from_epub(zf)

        letter_members: list[tuple[int, str]] = []
        for name in zf.namelist():
            m = _LETTER_FILE_RE.search(name)
            if m:
                letter_members.append((int(m.group(1)), name))
        letter_members.sort(key=lambda pair: pair[0])

        for num, member_name in letter_members:
            expected_letter = chr(ord("a") + num - 1) if 1 <= num <= 26 else ""
            entries.extend(
                _parse_letter_file(zf, member_name, expected_letter, id_redirects, report)
            )

        # Deduplicate exact duplicate See-only entries (e.g. "knowledge, tacit")
        deduped: list[ParsedEntry] = []
        seen_stubs: dict[tuple[str, tuple[tuple[str, str], ...]], ParsedEntry] = {}
        for entry in entries:
            if entry.is_see_only:
                sig = (
                    entry.headword,
                    tuple((r.display, r.href_id) for r in entry.see_refs),
                )
                if sig in seen_stubs:
                    kept = seen_stubs[sig]
                    if entry.entry_id:
                        id_redirects[entry.entry_id] = kept.entry_id
                    report.repaired_entries.append(
                        f"Deduplicated exact duplicate See entry '{entry.headword}' "
                        f"({entry.entry_id} -> {kept.entry_id})"
                    )
                    continue
                seen_stubs[sig] = entry
            deduped.append(entry)
        entries = deduped

        if include_appendix:
            app_entry = _parse_appendix(zf)
            if app_entry is not None:
                entries.append(app_entry)
                report.appendix_included = 1

        if include_name_index:
            existing_folded = {fold_text(e.headword) for e in entries}
            # Also exclude exact lowercased forms
            existing_folded |= {e.headword.lower() for e in entries}
            idx_entries = _parse_name_index(zf, id_redirects, existing_folded, report)
            entries.extend(idx_entries)
            report.name_index_added = len(idx_entries)

        # Resolve contributor attributions
        for entry in entries:
            if entry.author_raw:
                entry.author_resolved = contributors.resolve(
                    entry.author_raw,
                    entry.headword,
                    mode=author_mode,
                    unresolved_log=report.unresolved_authors,
                )

        id_to_entry = _repair_see_refs(entries, id_redirects, report)

    return entries, id_to_entry, id_redirects, metadata
