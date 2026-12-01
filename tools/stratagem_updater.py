#!/usr/bin/env python3
"""
Keeps the Stratagem Deck data in sync with helldivers.wiki.gg.

What it does:
  - Reads the stratagem table from the wiki: name, section, code and icon.
  - Adds new stratagems to stratagems.json with a short name.
  - Fixes codes that changed.
  - Downloads missing SVGs and icons the wiki replaced.
  - Updates the stratagem count in the README.

The script lives in tools/ and only writes when it runs without --check.

Usage:
    python stratagem_updater.py
    python stratagem_updater.py --check
    python stratagem_updater.py --repo "D:\\path\\Helldivers2StratagemDeck"
    python stratagem_updater.py --refresh-icons

Exit codes:
    0  success, or nothing pending with --check
    1  network, format or path error
    2  --check found pending changes
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

WIKI_URL = "https://helldivers.wiki.gg/wiki/Stratagems"
WIKI_BASE = "https://helldivers.wiki.gg"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_REPO = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = Path(__file__).resolve().parent / "icon_sources.json"

# Wiki sections do not map one to one with the app categories: sentries and
# emplacements share "Defensive".
SECTION_CATEGORY = {
    "Orbital Strikes": "Offensive: Orbital",
    "Eagle Strikes": "Offensive: Eagle",
    "Support Weapons": "Supply: Support Weapons",
    "Backpacks": "Supply: Backpacks",
    "Vehicles": "Supply: Vehicles",
    "Sentries": "Defensive",
    "Emplacements": "Defensive",
    "Mission Stratagems": "Mission",
}

DETAILS_RE = re.compile(r"<details\b[^>]*>(.*?)</details>", re.S | re.I)
SUMMARY_RE = re.compile(r"<summary\b[^>]*>(.*?)</summary>", re.S | re.I)
ROW_RE = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
CELL_RE = re.compile(r"<td\b[^>]*>(.*?)</td>", re.S | re.I)
ARROW_RE = re.compile(r"Stratagem Arrow (Down|Up|Left|Right)\.svg", re.I)
LINK_TITLE_RE = re.compile(r"<a\b[^>]*\btitle=\"([^\"]+)\"", re.I)
IMG_SRC_RE = re.compile(r"<img\b[^>]*\bsrc=\"([^\"]+)\"", re.I)
README_COUNT_RE = re.compile(r"(#\s*)(\d+)(\s+stratagems with keys and short names)")


@dataclass
class WikiStratagem:
    name: str
    section: str
    category: str
    keys: str
    icon_url: str | None


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------
def fetch_bytes(url: str, *, referer: str | None = WIKI_URL, timeout: int = 30,
                attempts: int = 3) -> bytes:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/svg+xml,*/*;q=0.8"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }
    if referer:
        headers["Referer"] = referer

    last_error = "unknown error"
    for attempt in range(1, attempts + 1):
        try:
            with urlopen(Request(url, headers=headers), timeout=timeout) as response:
                return response.read()
        except HTTPError as exc:
            last_error = f"HTTP {exc.code}"
            if exc.code in (403, 404):
                break
        except (URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
        if attempt < attempts:
            time.sleep(2 ** (attempt - 1))

    raise RuntimeError(f"Could not download {url}: {last_error}")


# ---------------------------------------------------------------------------
# Wiki parsing
# ---------------------------------------------------------------------------
def clean_text(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", "", fragment)
    text = html_lib.unescape(text).replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def parse_wiki(page: str) -> tuple[list[WikiStratagem], list[str]]:
    warnings: list[str] = []
    items: list[WikiStratagem] = []

    for block in DETAILS_RE.findall(page):
        summary = SUMMARY_RE.search(block)
        if not summary:
            continue

        section = clean_text(summary.group(1))
        category = SECTION_CATEGORY.get(section)
        if not category:
            warnings.append(f"unknown section on the wiki: {section}")
            continue

        for row in ROW_RE.findall(block):
            cells = CELL_RE.findall(row)
            if len(cells) < 3:
                continue

            link = LINK_TITLE_RE.search(cells[1])
            name = html_lib.unescape(link.group(1)) if link else clean_text(cells[1])
            name = name.replace("\xa0", " ").strip()
            if not name:
                continue

            keys = " ".join(
                arrow.lower() for arrow in ARROW_RE.findall(cells[2])
            )
            icon = IMG_SRC_RE.search(cells[0])
            icon_url = None
            if icon:
                src = html_lib.unescape(icon.group(1))
                icon_url = urljoin(WIKI_BASE, src)

            items.append(WikiStratagem(name, section, category, keys, icon_url))

    if len(items) < 50:
        raise RuntimeError(
            f"the wiki returned only {len(items)} stratagems; "
            "it may be down for maintenance or the layout may have changed"
        )
    return items, warnings


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------
def short_name(name: str) -> str:
    """Strips the military model prefix, matching the app's short names."""
    if name.startswith("Activate "):
        return name[len("Activate "):].strip()

    clean = name.replace('"', "").replace("'", "")
    clean = re.sub(r"\([^)]*\)", "", clean).strip()
    clean = re.sub(r"\s+", " ", clean).strip()

    patterns = (
        r"^[A-Za-z]+(?:[/-][A-Za-z]+)*-[A-Za-z]*\d+[A-Za-z]?\s+",
        r"^[A-Za-z]+-\d+[A-Za-z]?\s+",
        r"^[A-Za-z]+/[A-Za-z0-9-]+\s+",
        r"^\d+[A-Za-z]?(?:-[A-Za-z]+)?\s+",
    )
    for pattern in patterns:
        match = re.match(pattern, clean)
        if match:
            base = clean[match.end():].strip()
            if base:
                return base

    return clean


def icon_filename(name: str) -> str:
    """Same rule as Stratagem.GetNormalizedFileName() in the app."""
    normalized = (
        name.replace(" ", "_")
        .replace("/", "_")
        .replace('"', "")
        .replace("-", "_")
        .replace("(", "")
        .replace(")", "")
        .replace(".", "_")
        + "_Icon"
    )
    while "__" in normalized:
        normalized = normalized.replace("__", "_")
    return normalized.strip("_").lower() + ".svg"


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------
def read_raw(path: Path) -> str:
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


def write_text(path: Path, text: str, original: str) -> None:
    """Writes the file with the original line endings and trailing newline."""
    crlf = "\r\n" in original
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if original.endswith("\n") and not text.endswith("\n"):
        text += "\n"
    with open(path, "w", encoding="utf-8", newline="\r\n" if crlf else "\n") as handle:
        handle.write(text)


def atomic_write(path: Path, content: bytes) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_bytes(content)
    os.replace(temp, path)


def load_manifest(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        icons = data.get("icons", {})
        return icons if isinstance(icons, dict) else {}
    except Exception:
        return {}


def save_manifest(path: Path, icons: dict[str, str]) -> None:
    payload = json.dumps(
        {"version": 1, "icons": dict(sorted(icons.items()))},
        indent=2,
        ensure_ascii=False,
    ) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") == payload:
        return
    path.write_text(payload, encoding="utf-8")


def find_category(data: dict, name: str) -> str | None:
    for category, items in data.items():
        if name in items:
            return category
    return None


def resolve_duplicates(
    rows: list[WikiStratagem], data: dict
) -> tuple[list[WikiStratagem], list[str]]:
    """Some missions have two codes for the same stratagem.

    Keep the code the app already uses. Otherwise use the first one and warn,
    so SSSD Delivery does not flip codes on every run.
    """
    grouped: dict[str, list[WikiStratagem]] = {}
    for item in rows:
        grouped.setdefault(item.name, []).append(item)

    resolved: list[WikiStratagem] = []
    warnings: list[str] = []

    for name, variants in grouped.items():
        if len(variants) == 1:
            resolved.append(variants[0])
            continue

        current_keys = None
        category = find_category(data, name)
        if category:
            current_keys = data[category][name].get("keys")

        match = next((item for item in variants if item.keys == current_keys), None)
        if match:
            resolved.append(match)
            continue

        resolved.append(variants[0])
        codes = " / ".join(sorted({item.keys for item in variants}))
        warnings.append(
            f"{name}: the wiki shows several codes ({codes}); using the first one"
        )

    return resolved, warnings


def validate_svg(content: bytes, name: str) -> None:
    head = content[:2048].lstrip().lower()
    if b"<svg" not in head:
        raise ValueError(f"{name} does not look like an SVG")
    if len(content) < 100:
        raise ValueError(f"{name} is only {len(content)} bytes")


# ---------------------------------------------------------------------------
# Program
# ---------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Update stratagems.json and the icons from helldivers.wiki.gg."
    )
    parser.add_argument(
        "--repo",
        default=str(DEFAULT_REPO),
        help=f"repository path, default: {DEFAULT_REPO}",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="write nothing and exit with 2 when changes are pending",
    )
    parser.add_argument(
        "--refresh-icons",
        action="store_true",
        help="download every icon again, even when it has not changed",
    )
    parser.add_argument(
        "--no-icons",
        action="store_true",
        help="leave the icons folder alone",
    )
    parser.add_argument(
        "--manifest",
        default=str(DEFAULT_MANIFEST),
        help=f"record of downloaded icons, default: {DEFAULT_MANIFEST}",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.6,
        help="seconds to wait between icon downloads, default: 0.6",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass

    args = parse_args(argv)
    repo = Path(args.repo).expanduser().resolve()
    manifest_path = Path(args.manifest).expanduser().resolve()

    json_path = repo / "StratagemDeck.Mobile" / "Resources" / "Raw" / "stratagems.json"
    icons_dir = json_path.parent / "icons"
    readme_path = repo / "README.md"

    for path in (json_path, icons_dir, readme_path):
        if not path.exists():
            print(f"Error: {path} does not exist", file=sys.stderr)
            return 1

    print("Stratagem Deck - data update")
    print(f"Repository: {repo}")
    print()

    try:
        raw_json = read_raw(json_path)
        data = json.loads(raw_json)
        page = fetch_bytes(WIKI_URL).decode("utf-8", errors="replace")
        rows, warnings = parse_wiki(page)
        wiki, duplicate_warnings = resolve_duplicates(rows, data)
        warnings.extend(duplicate_warnings)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    sections = len({item.section for item in wiki})
    print(f"Wiki: {len(wiki)} stratagems across {sections} sections")

    manifest = load_manifest(manifest_path)
    new_items: list[WikiStratagem] = []
    code_changes: list[tuple[str, str, str]] = []
    icon_downloads: list[str] = []
    icon_errors: list[str] = []
    category_changes: list[tuple[str, str, str]] = []

    existing_names = {name for items in data.values() for name in items}

    if len(wiki) < len(existing_names) * 0.75:
        print(
            f"Error: the wiki returned {len(wiki)} stratagems while the app has "
            f"{len(existing_names)}; stopping before the data is left half done.",
            file=sys.stderr,
        )
        return 1

    # Codes for stratagems already in the app.
    for item in wiki:
        current_category = find_category(data, item.name)
        if current_category is None:
            continue
        if current_category != item.category:
            category_changes.append((item.name, current_category, item.category))

        entry = data[current_category][item.name]
        old_keys = entry.get("keys", "")
        if old_keys != item.keys and item.keys:
            code_changes.append((item.name, old_keys, item.keys))
            if not args.check:
                entry["keys"] = item.keys

    # New stratagems.
    for item in wiki:
        if item.name in existing_names:
            continue
        if not item.keys:
            icon_errors.append(f"{item.name}: the wiki shows no code")
            continue
        if item.category not in data:
            icon_errors.append(
                f"{item.name}: category '{item.category}' is missing from the JSON"
            )
            continue

        new_items.append(item)
        if not args.check:
            data[item.category][item.name] = {
                "keys": item.keys,
                "shortName": short_name(item.name),
            }

    # Icons.
    if not args.no_icons:
        for index, item in enumerate(wiki):
            destination = icons_dir / icon_filename(item.name)

            if not item.icon_url:
                if not destination.exists():
                    icon_errors.append(f"{item.name}: the wiki shows no icon")
                continue

            known_url = manifest.get(item.name)
            if ".svg" not in item.icon_url.split("?", 1)[0].lower():
                icon_errors.append(f"{item.name}: the wiki has no SVG icon")
                continue

            needs_download = (
                args.refresh_icons
                or not destination.exists()
                or (known_url is not None and known_url != item.icon_url)
            )
            if not needs_download:
                manifest[item.name] = item.icon_url
                continue

            if args.check:
                icon_downloads.append(destination.name)
                continue

            try:
                content = fetch_bytes(item.icon_url, referer=WIKI_URL)
                validate_svg(content, destination.name)
                atomic_write(destination, content)
                manifest[item.name] = item.icon_url
                icon_downloads.append(destination.name)
            except Exception as exc:
                icon_errors.append(f"{destination.name}: {exc}")

            if index < len(wiki) - 1 and args.delay > 0:
                time.sleep(args.delay)

        # Drop entries that are no longer on the wiki.
        wiki_names = {item.name for item in wiki}
        manifest = {name: url for name, url in manifest.items() if name in wiki_names}
        if not args.check:
            save_manifest(manifest_path, manifest)

    # README count.
    total = sum(len(items) for items in data.values())
    if args.check:
        total += len(new_items)
    raw_readme = read_raw(readme_path)
    readme_updated, replacements = README_COUNT_RE.subn(
        lambda match: f"{match.group(1)}{total}{match.group(3)}",
        raw_readme,
        count=1,
    )
    readme_changed = bool(replacements) and readme_updated != raw_readme
    if not replacements:
        warnings.append("could not find the stratagem count in the README")
    if readme_changed and args.check:
        old_count = README_COUNT_RE.search(raw_readme).group(2)
        print(f"README: {old_count} -> {total} stratagems (pending)")
    if readme_changed and not args.check:
        old_count = README_COUNT_RE.search(raw_readme).group(2)
        write_text(readme_path, readme_updated, raw_readme)
        print(f"README: {old_count} -> {total} stratagems")

    # JSON.
    new_json = json.dumps(data, indent=2, ensure_ascii=False)
    normalized_original = raw_json.replace("\r\n", "\n").rstrip("\n")
    json_changed = new_json != normalized_original
    if json_changed and not args.check:
        write_text(json_path, new_json, raw_json)
    if json_changed:
        print("stratagems.json: changes found")

    # Summary.
    print()
    if new_items:
        print(f"New ({len(new_items)}):")
        for item in new_items:
            print(f"  + {item.name}  [{item.category}]  {item.keys}")
    else:
        print("New: 0")

    if code_changes:
        print(f"\nCodes updated ({len(code_changes)}):")
        for name, old, new in code_changes:
            print(f"  * {name}: {old or '(empty)'} -> {new}")

    if icon_downloads:
        print(f"\nIcons {'pending' if args.check else 'downloaded'} "
              f"({len(icon_downloads)}):")
        for name in icon_downloads:
            print(f"  - {name}")

    removed = sorted(existing_names - {item.name for item in wiki})
    if removed:
        print(f"\nWarning: {len(removed)} stratagems in the app are no longer "
              "on the wiki (kept):")
        for name in removed:
            print(f"  - {name}")

    if category_changes:
        print(f"\nWarning: {len(category_changes)} stratagems moved to another "
              "section on the wiki:")
        for name, old, new in category_changes:
            print(f"  - {name}: {old} -> {new}")

    if warnings:
        print(f"\nWarning: {len(warnings)} issues while reading the wiki:")
        for warning in warnings:
            print(f"  - {warning}")

    if icon_errors:
        print(f"\nWarning: {len(icon_errors)} entries had problems:")
        for error in icon_errors:
            print(f"  - {error}")

    pending = bool(
        new_items or code_changes or icon_downloads or readme_changed or json_changed
    )

    print()
    if args.check:
        if pending:
            print("Pending changes. Run the script without --check to apply them.")
            return 2
        print("All up to date.")
        return 0

    if pending:
        print("Changes applied. Review the result with:")
        print(f'  git -C "{repo}" diff --stat')
    elif icon_errors:
        print("No changes, but there are warnings to check.")
    else:
        print("All up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
