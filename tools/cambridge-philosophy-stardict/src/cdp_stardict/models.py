"""Data models for EPUB parsing, rendering, and StarDict generation."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
import xml.etree.ElementTree as ET

SeeMode = Literal["hybrid", "synonym", "entry"]
AuthorMode = Literal["full", "initials"]
EntryKind = Literal["main", "appendix", "name_index", "disambiguation"]


@dataclass
class ConversionConfig:
    """Configuration options controlling the EPUB-to-StarDict conversion."""

    epub_path: Path
    output_dir: Path
    bookname: str = "The Cambridge Dictionary of Philosophy (3rd ed.)"
    stem: str = "cambridge_philosophy"
    see_mode: SeeMode = "hybrid"
    include_appendix: bool = True
    include_name_index: bool = True
    author_mode: AuthorMode = "full"
    compress: bool = True
    embed_images: bool = False
    include_fonts: bool = True
    zip_path: Path | None = None
    report_path: Path | None = None


@dataclass
class SeeRef:
    """A cross-reference link attached to an entry."""

    display: str
    href_file: str
    href_id: str
    resolved_target_id: str | None = None
    repaired_from: str | None = None


@dataclass
class Subsection:
    """A nested or merged subsection within a dictionary entry."""

    level: int
    title_text: str
    title_html: str
    content_elements: list[ET.Element] = field(default_factory=list)


@dataclass
class ParsedEntry:
    """Structured representation of a single dictionary, appendix, or index entry."""

    entry_id: str
    source_file: str
    headword: str
    headword_html: str
    content_elements: list[ET.Element] = field(default_factory=list)
    subsections: list[Subsection] = field(default_factory=list)
    see_refs: list[SeeRef] = field(default_factory=list)
    author_raw: str | None = None
    author_resolved: str | None = None
    is_see_only: bool = False
    is_biography: bool = False
    kind: EntryKind = "main"
    extra_synonyms: list[str] = field(default_factory=list)
    extra_intro_elements: list[ET.Element] = field(default_factory=list)


@dataclass
class BookMetadata:
    """Bibliographic metadata extracted from the EPUB OPF/frontmatter."""

    title: str = "The Cambridge Dictionary of Philosophy"
    edition: str = "Third Edition"
    author: str = "Robert Audi & Paul Audi (eds.)"
    publisher: str = "Cambridge University Press"
    year: str = "2015"
    lang: str = "en-en"

    @property
    def description(self) -> str:
        return (
            f"{self.title}, {self.edition} ({self.publisher}, {self.year}). "
            "Converted from EPUB for KOReader."
        )


@dataclass
class DictRecord:
    """Final rendered record ready to be written into StarDict binary files."""

    headword: str
    html_body: str
    synonyms: list[str] = field(default_factory=list)
    source_id: str = ""
    kind: EntryKind = "main"


@dataclass
class ConversionReport:
    """Audit counts and repair logs produced during conversion."""

    main_full: int = 0
    main_see_stub: int = 0
    main_see_aliased: int = 0
    appendix_included: int = 0
    name_index_added: int = 0
    name_index_skipped_overlap: int = 0
    disambiguation_entries: int = 0
    total_idx_words: int = 0
    total_syn_words: int = 0
    images_extracted: int = 0
    fonts_extracted: int = 0
    repaired_entries: list[str] = field(default_factory=list)
    repaired_links: list[dict[str, str | None]] = field(default_factory=list)
    unresolved_authors: list[str] = field(default_factory=list)
    dropped_synonyms: list[str] = field(default_factory=list)
    aliased_see_map: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "counts": {
                "main_full": self.main_full,
                "main_see_stub": self.main_see_stub,
                "main_see_aliased": self.main_see_aliased,
                "appendix_included": self.appendix_included,
                "name_index_added": self.name_index_added,
                "name_index_skipped_overlap": self.name_index_skipped_overlap,
                "disambiguation_entries": self.disambiguation_entries,
                "total_idx_words": self.total_idx_words,
                "total_syn_words": self.total_syn_words,
                "images_extracted": self.images_extracted,
                "fonts_extracted": self.fonts_extracted,
            },
            "repaired_entries": self.repaired_entries,
            "repaired_links": self.repaired_links,
            "unresolved_authors": self.unresolved_authors,
            "dropped_synonyms": self.dropped_synonyms,
            "aliased_see_count": len(self.aliased_see_map),
            "aliased_see_sample": self.aliased_see_map[:100],
        }
