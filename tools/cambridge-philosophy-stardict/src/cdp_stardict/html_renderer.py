"""Render parsed EPUB entries into clean, balanced XHTML optimized for KOReader."""

from __future__ import annotations

import base64
import html as html_mod
import re
import zipfile
import xml.etree.ElementTree as ET

from cdp_stardict.epub_parser import strip_ns
from cdp_stardict.models import ParsedEntry, SeeRef

NS = "{http://www.w3.org/1999/xhtml}"

_VOID_TAGS = {"img", "hr", "br"}
_KEEP_PASSTHROUGH_TAGS = {
    "p",
    "div",
    "blockquote",
    "sup",
    "sub",
    "small",
    "b",
    "i",
    "em",
    "strong",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "dl",
    "dt",
    "dd",
    "h3",
    "h4",
    "h5",
    "h6",
    "ul",
    "ol",
    "li",
    "hr",
}


def _esc_text(text: str) -> str:
    return html_mod.escape(text, quote=False)


def _esc_attr(text: str) -> str:
    # XML-escape attribute values WITHOUT URL percent-encoding (KOReader passes bword:// verbatim to sdcv)
    return html_mod.escape(text, quote=True)


def _merge_classes(existing: str, mapped: dict[str, str]) -> str:
    out: list[str] = []
    for tok in existing.split():
        m = mapped.get(tok)
        if m and m not in out:
            out.append(m)
    return " ".join(out)


_CLASS_MAP = {
    "unicode-altfont-DejaVuSans": "sym",
    "unicode-altfont-GFSNeohellenicStd": "grc",
    "underline": "u",
    "sans-serif": "sans",
    "inline-math": "inline-math",
    "inline-mime": "inline-mime",
    "disp-formula": "disp-formula",
    "fig": "fig",
    "number-list": "list",
    "simple-list": "list",
    "li": "li",
    "label": "label",
    "Tbl": "tbl",
    "table-wrap": "table-wrap",
    "def-list": "def-list",
    "def-item": "def-item",
    "term": "term",
    "def": "def",
    "border-bottom": "border-bottom",
    "border-right": "border-right",
    "center": "center",
    "normal": "normal",
    "med-large": "med-large",
    "large": "large",
    "attrib": "attrib",
    "disp-quote": "disp-quote",
    "xref": "xref",
    "dict-p": "dict-p",
    "noindent": "noindent",
}


class EntryRenderer:
    """Renders ``ParsedEntry`` objects to validated XHTML fragments for StarDict."""

    def __init__(
        self,
        id_to_headword: dict[str, str],
        id_redirects: dict[str, str],
        embed_images: bool = False,
        epub_zip: zipfile.ZipFile | None = None,
    ) -> None:
        self.id_to_headword = id_to_headword
        self.id_redirects = id_redirects
        self.embed_images = embed_images
        self.epub_zip = epub_zip
        self.referenced_images: set[str] = set()
        self._img_data_cache: dict[str, str] = {}

    def _resolve_target_headword(self, href_id: str) -> str | None:
        tid = self.id_redirects.get(href_id, href_id)
        return self.id_to_headword.get(tid)

    def _resolve_img_src(self, raw_src: str) -> tuple[str, str]:
        filename = raw_src.split("/")[-1]
        if not self.embed_images or self.epub_zip is None:
            self.referenced_images.add(filename)
            return filename, filename
        if filename not in self._img_data_cache:
            member = f"OEBPS/Images/{filename}"
            if member not in self.epub_zip.namelist():
                matches = [n for n in self.epub_zip.namelist() if n.endswith("/" + filename)]
                if not matches:
                    self.referenced_images.add(filename)
                    return filename, filename
                member = matches[0]
            mime = "image/jpeg" if filename.lower().endswith((".jpg", ".jpeg")) else "image/png"
            b64 = base64.b64encode(self.epub_zip.read(member)).decode("ascii")
            self._img_data_cache[filename] = f"data:{mime};base64,{b64}"
        return self._img_data_cache[filename], filename

    def _render_children(self, el: ET.Element, out: list[str]) -> None:
        if el.text:
            out.append(_esc_text(el.text))
        for ch in el:
            self._render_element(ch, out)
            if ch.tail:
                out.append(_esc_text(ch.tail))

    def _render_element(self, el: ET.Element, out: list[str]) -> None:
        tag = strip_ns(el.tag)
        cls = el.attrib.get("class", "")

        # Empty page anchors: skip tag itself while preserving ch.tail in _render_children!
        if tag == "a" and not el.attrib.get("href") and el.attrib.get("id", "").startswith("page_"):
            self._render_children(el, out)
            return

        # Semantic <span> conversions for cleaner, smaller HTML
        if tag == "span":
            if cls == "bold":
                out.append("<b>")
                self._render_children(el, out)
                out.append("</b>")
                return
            if cls == "italic":
                out.append("<i>")
                self._render_children(el, out)
                out.append("</i>")
                return
            if cls == "bolditalic":
                out.append("<b><i>")
                self._render_children(el, out)
                out.append("</i></b>")
                return
            mapped_cls = _merge_classes(cls, _CLASS_MAP)
            if mapped_cls:
                out.append(f'<span class="{mapped_cls}">')
                self._render_children(el, out)
                out.append("</span>")
            else:
                self._render_children(el, out)
            return

        # Hyperlinks
        if tag == "a":
            href = el.attrib.get("href", "")
            if not href:
                self._render_children(el, out)
                return
            if href.startswith(("http://", "https://")):
                out.append('<span class="url">')
                self._render_children(el, out)
                out.append("</span>")
                return
            # Internal EPUB link: either "#id" or "file.html#id"
            hid = href.split("#", 1)[1] if "#" in href else ""
            target_hw = self._resolve_target_headword(hid) if hid else None
            if target_hw:
                out.append(f'<a href="bword://{_esc_attr(target_hw)}">')
                self._render_children(el, out)
                out.append("</a>")
            else:
                # Intra-entry anchor (e.g. Bayes formula (1), skepticism (A)) or unresolvable link: unwrap cleanly
                self._render_children(el, out)
            return

        # Images
        if tag == "img":
            raw_src = el.attrib.get("src", "")
            if not raw_src:
                return
            src_val, _ = self._resolve_img_src(raw_src)
            alt = el.attrib.get("alt", "")
            mapped_cls = _merge_classes(cls, _CLASS_MAP)
            attrs = [f'src="{_esc_attr(src_val)}"']
            if mapped_cls:
                attrs.append(f'class="{mapped_cls}"')
            attrs.append(f'alt="{_esc_attr(alt)}"')
            out.append(f"<img {' '.join(attrs)}/>")
            return

        # Avoid MuPDF bug 698351 where <br/> injects an extra blank line inside HtmlBoxWidget
        if tag == "br":
            out.append('<div class="line-break"></div>')
            return

        if tag in _VOID_TAGS:
            out.append(f"<{tag}/>")
            return

        # Generic container / structural elements
        mapped_cls = _merge_classes(cls, _CLASS_MAP)
        # Preserve table cell spans if present
        extra_attrs: list[str] = []
        if mapped_cls:
            extra_attrs.append(f'class="{mapped_cls}"')
        if tag in ("td", "th"):
            for span_attr in ("colspan", "rowspan"):
                if span_attr in el.attrib:
                    extra_attrs.append(f'{span_attr}="{_esc_attr(el.attrib[span_attr])}"')

        if tag in _KEEP_PASSTHROUGH_TAGS:
            attr_str = (" " + " ".join(extra_attrs)) if extra_attrs else ""
            out.append(f"<{tag}{attr_str}>")
            self._render_children(el, out)
            out.append(f"</{tag}>")
        else:
            self._render_children(el, out)

    def _render_see_ref(self, ref: SeeRef, use_canonical_label: bool = False) -> str:
        tid = ref.resolved_target_id
        target_hw = self.id_to_headword.get(tid) if tid else None
        if target_hw:
            label = target_hw if use_canonical_label else ref.display
            return f'<a href="bword://{_esc_attr(target_hw)}">{_esc_text(label)}</a>'
        return _esc_text(ref.display)

    def render_entry(self, entry: ParsedEntry) -> str:
        """Render a single entry to balanced XHTML and self-validate."""
        out: list[str] = []

        if entry.kind == "name_index":
            links = [self._render_see_ref(ref, use_canonical_label=True) for ref in entry.see_refs]
            out.append(f'<p class="see-entry"><span class="see-label">Cited in</span> {", ".join(links)}</p>')

        elif entry.is_see_only:
            links = [self._render_see_ref(ref) for ref in entry.see_refs]
            out.append(f'<p class="see-entry"><span class="see-label">See</span> {", ".join(links)}</p>')

        elif entry.kind == "appendix":
            out.append('<div class="entry-body">')
            for el in entry.content_elements:
                # Tag the main appendix table with class="sym-table" for clean layout
                if strip_ns(el.tag) == "div" and el.attrib.get("class") == "table-wrap":
                    out.append('<table class="sym-table"><tbody>')
                    for tr in el.iter(f"{NS}tr"):
                        out.append("<tr>")
                        for cell in tr:
                            ctag = strip_ns(cell.tag)
                            if ctag not in ("td", "th"):
                                continue
                            out.append(f"<{ctag}>")
                            self._render_children(cell, out)
                            out.append(f"</{ctag}>")
                        out.append("</tr>")
                    out.append("</tbody></table>")
                else:
                    self._render_element(el, out)
            out.append("</div>")
            if entry.author_resolved:
                out.append(f'<div class="author">— {_esc_text(entry.author_resolved)}</div>')

        else:
            out.append('<div class="entry-body">')
            for el in entry.content_elements:
                self._render_element(el, out)
            for sub in entry.subsections:
                htag = f"h{min(max(sub.level, 3), 4)}"
                if sub.title_html:
                    out.append(f"<{htag}>{sub.title_html}</{htag}>")
                for el in sub.content_elements:
                    self._render_element(el, out)
            out.append("</div>")

            if entry.see_refs:
                filtered_refs = [
                    ref
                    for ref in entry.see_refs
                    if not (ref.resolved_target_id is None and ref.repaired_from == entry.headword)
                ]
                if filtered_refs:
                    links = [self._render_see_ref(ref) for ref in filtered_refs]
                    out.append(
                        f'<div class="see-also"><span class="see-label">See also</span> {", ".join(links)}</div>'
                    )

            if entry.author_resolved:
                out.append(f'<div class="author">— {_esc_text(entry.author_resolved)}</div>')

        fragment = "".join(out)
        # Clean accidental space before closing tag inside empty wrappers, keep valid XML
        fragment = re.sub(r"\n+", " ", fragment).strip()
        validate_xhtml_fragment(fragment, entry.headword)
        return fragment


def validate_xhtml_fragment(fragment: str, label: str = "") -> None:
    """Validate that an HTML fragment is well-formed balanced XHTML."""
    try:
        ET.fromstring(f"<div>{fragment}</div>")
    except ET.ParseError as exc:
        raise ValueError(f"Invalid XHTML fragment for {label!r}: {exc}\n{fragment[:400]}") from exc
