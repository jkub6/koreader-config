"""Command-line interface and orchestration pipeline for cdp-stardict."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys
import zipfile

from cdp_stardict.epub_parser import parse_epub
from cdp_stardict.html_renderer import EntryRenderer, validate_xhtml_fragment
from cdp_stardict.models import ConversionConfig, ConversionReport, DictRecord, ParsedEntry
from cdp_stardict.synonyms import (
    classify_see_entry,
    count_see_reasons,
    generate_synonyms,
    resolve_multi_target_synonyms,
)
from cdp_stardict.stardict_writer import write_stardict
import html as html_mod


def _resolve_chain(
    eid: str,
    redirects: dict[str, str],
) -> str:
    """Follow ``redirects`` transitively with cycle protection."""
    seen: set[str] = set()
    cur = eid
    while cur in redirects and cur not in seen:
        seen.add(cur)
        cur = redirects[cur]
    return cur


def convert(config: ConversionConfig) -> ConversionReport:
    """Run the full EPUB -> StarDict conversion pipeline."""
    report = ConversionReport()

    entries, id_to_entry, id_redirects, metadata = parse_epub(
        epub_path=config.epub_path,
        include_appendix=config.include_appendix,
        include_name_index=config.include_name_index,
        author_mode=config.author_mode,
        report=report,
    )

    # Apply see_mode collapsing: move single-target alias See-only entries into .syn redirects
    aliased_by_target: dict[str, list[str]] = defaultdict(list)
    final_entries: list[ParsedEntry] = []

    for entry in entries:
        if entry.kind == "main" and entry.is_see_only and len(entry.see_refs) == 1:
            ref = entry.see_refs[0]
            target_id = ref.resolved_target_id
            if target_id:
                target_id = _resolve_chain(target_id, id_redirects)
            target = id_to_entry.get(target_id) if target_id else None

            should_alias = False
            reason = ""
            if target is not None and target.entry_id != entry.entry_id:
                if config.see_mode == "synonym" and target.kind != "appendix" and not target.is_see_only:
                    should_alias, reason = True, "synonym-mode"
                elif config.see_mode == "hybrid":
                    should_alias, reason = classify_see_entry(entry, target)

            if should_alias and target is not None:
                id_redirects[entry.entry_id] = target.entry_id
                aliased_by_target[target.entry_id].append(entry.headword)
                report.main_see_aliased += 1
                report.aliased_see_map.append(
                    {
                        "alias": entry.headword,
                        "target": target.headword,
                        "reason": reason,
                    }
                )
                continue

        final_entries.append(entry)

    # Update summary counts by entry kind
    for entry in final_entries:
        if entry.kind == "main":
            if entry.is_see_only:
                report.main_see_stub += 1
            else:
                report.main_full += 1

    # Re-resolve all see_ref target IDs through any newly added alias redirects
    id_to_headword: dict[str, str] = {e.entry_id: e.headword for e in final_entries if e.entry_id}
    final_redirects: dict[str, str] = {
        k: _resolve_chain(v, id_redirects) for k, v in id_redirects.items()
    }
    dict_see_labels_by_target: dict[str, list[str]] = defaultdict(list)

    for entry in entries:
        if entry.kind == "name_index":
            for ref in entry.see_refs:
                if ref.resolved_target_id:
                    tid = _resolve_chain(ref.resolved_target_id, final_redirects)
                    ref.resolved_target_id = tid if tid in id_to_headword else None
            continue
        for ref in entry.see_refs:
            if ref.resolved_target_id:
                tid = _resolve_chain(ref.resolved_target_id, final_redirects)
                if tid in id_to_headword:
                    ref.resolved_target_id = tid
                    if ref.repaired_from is None and entry.kind == "main":
                        dict_see_labels_by_target[tid].append(ref.display)
                else:
                    ref.resolved_target_id = None

    # Generate synonyms for every final entry and convert ambiguous multi-target keys to disambiguation stubs
    synonyms_map = generate_synonyms(
        final_entries=final_entries,
        aliased_by_target_id=aliased_by_target,
        dict_see_labels_by_target_id=dict_see_labels_by_target,
        dropped_log=report.dropped_synonyms,
    )
    synonyms_map, disambig_specs = resolve_multi_target_synonyms(
        final_entries=final_entries,
        synonyms_map=synonyms_map,
    )

    # Render HTML and validate every fragment
    records: list[DictRecord] = []
    with zipfile.ZipFile(config.epub_path, "r") as zf:
        renderer = EntryRenderer(
            id_to_headword=id_to_headword,
            id_redirects=final_redirects,
            embed_images=config.embed_images,
            epub_zip=zf if config.embed_images else None,
        )
        for entry in final_entries:
            html_body = renderer.render_entry(entry)
            records.append(
                DictRecord(
                    headword=entry.headword,
                    html_body=html_body,
                    synonyms=synonyms_map.get(entry.entry_id, []),
                    source_id=entry.entry_id,
                    kind=entry.kind,
                )
            )
        referenced_images = renderer.referenced_images

    for canonical_hw, target_hws, extra_syns in disambig_specs:
        links = [
            f'<a href="bword://{html_mod.escape(thw, quote=True)}">{html_mod.escape(thw, quote=False)}</a>'
            for thw in target_hws
        ]
        html_body = f'<p class="see-entry"><span class="see-label">See</span> {", ".join(links)}</p>'
        validate_xhtml_fragment(html_body, canonical_hw)
        records.append(
            DictRecord(
                headword=canonical_hw,
                html_body=html_body,
                synonyms=extra_syns,
                source_id=f"disambig:{canonical_hw}",
                kind="disambiguation",
            )
        )
    report.disambiguation_entries = len(disambig_specs)

    wordcount, synwordcount, img_count, font_count = write_stardict(
        records=records,
        config=config,
        metadata=metadata,
        referenced_images=referenced_images,
    )

    report.total_idx_words = wordcount
    report.total_syn_words = synwordcount
    report.images_extracted = img_count
    report.fonts_extracted = font_count

    if config.report_path is not None:
        config.report_path.parent.mkdir(parents=True, exist_ok=True)
        payload = report.to_dict()
        payload["aliased_see_reasons"] = count_see_reasons(report.aliased_see_map)
        config.report_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cdp-to-stardict",
        description=(
            "Convert The Cambridge Dictionary of Philosophy (3rd ed.) EPUB "
            "into a KOReader-compatible StarDict dictionary."
        ),
    )
    parser.add_argument("epub", type=Path, help="Path to the source EPUB file.")
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        required=True,
        help="Output directory for StarDict files (.ifo, .idx, .dict.dz, .syn, .css, res/).",
    )
    parser.add_argument(
        "--bookname",
        default="The Cambridge Dictionary of Philosophy (3rd ed.)",
        help="Dictionary display name written to the .ifo file.",
    )
    parser.add_argument(
        "--stem",
        default="cambridge_philosophy",
        help="Base filename stem for generated StarDict files.",
    )
    parser.add_argument(
        "--see-mode",
        choices=("hybrid", "synonym", "entry"),
        default="hybrid",
        help="Handling of single-target See-only entries (default: hybrid).",
    )
    parser.add_argument(
        "--author-mode",
        choices=("full", "initials"),
        default="full",
        help="Format for contributor attributions (default: full).",
    )
    parser.add_argument(
        "--no-appendix",
        action="store_true",
        help="Exclude the Appendix of Special Symbols and Logical Notation.",
    )
    parser.add_argument(
        "--no-name-index",
        action="store_true",
        help="Exclude non-overlapping entries from the Index of Selected Names.",
    )
    parser.add_argument(
        "--no-compress",
        action="store_true",
        help="Write uncompressed .dict instead of dictzip-compressed .dict.dz.",
    )
    parser.add_argument(
        "--embed-images",
        action="store_true",
        help="Embed PNG images as base64 data URIs instead of copying into res/.",
    )
    parser.add_argument(
        "--no-fonts",
        action="store_true",
        help="Do not copy DejaVuSans/GFSNeohellenicStd font files into res/.",
    )
    parser.add_argument(
        "--zip",
        dest="zip_path",
        type=Path,
        default=None,
        help="Optional path to write a ready-to-install .zip bundle.",
    )
    parser.add_argument(
        "--report",
        dest="report_path",
        type=Path,
        default=None,
        help="Optional path to write a JSON build/repair report.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Print detailed repair information.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.epub.is_file():
        print(f"Error: EPUB not found: {args.epub}", file=sys.stderr)
        return 1

    config = ConversionConfig(
        epub_path=args.epub,
        output_dir=args.output_dir,
        bookname=args.bookname,
        stem=args.stem,
        see_mode=args.see_mode,
        include_appendix=not args.no_appendix,
        include_name_index=not args.no_name_index,
        author_mode=args.author_mode,
        compress=not args.no_compress,
        embed_images=args.embed_images,
        include_fonts=not args.no_fonts,
        zip_path=args.zip_path,
        report_path=args.report_path,
    )

    report = convert(config)

    print(f"Built StarDict dictionary at: {config.output_dir}")
    print(f"  Main full entries:       {report.main_full}")
    print(f"  Main See stubs:          {report.main_see_stub}")
    print(f"  Main See aliased (.syn): {report.main_see_aliased}")
    print(f"  Appendix included:       {report.appendix_included}")
    print(f"  Name index added:        {report.name_index_added} (skipped {report.name_index_skipped_overlap} overlaps)")
    print(f"  Disambiguation entries:  {report.disambiguation_entries}")
    print(f"  Total .idx headwords:    {report.total_idx_words}")
    print(f"  Total .syn aliases:      {report.total_syn_words}")
    print(f"  Images extracted:        {report.images_extracted}")
    print(f"  Fonts extracted:         {report.fonts_extracted}")
    print(f"  Repaired entries:        {len(report.repaired_entries)}")
    print(f"  Repaired links:          {len(report.repaired_links)}")
    print(f"  Unresolved authors:      {len(report.unresolved_authors)}")
    if config.zip_path:
        print(f"  Zip bundle:              {config.zip_path}")
    if config.report_path:
        print(f"  Report JSON:             {config.report_path}")

    if args.verbose:
        for msg in report.repaired_entries:
            print(f"  [entry-repair] {msg}")
        for lnk in report.repaired_links:
            print(f"  [link-repair]  {lnk}")
        for ua in report.unresolved_authors:
            print(f"  [unresolved-author] {ua}")

    return 0
