#!/usr/bin/env python3
"""Conservative source monitor and validator for the NAV Portugal English eAIP."""

from __future__ import annotations

import argparse
import hashlib
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
from urllib.parse import urljoin, urlparse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO


SOURCE_PAGE = "https://ais.nav.pt/eaip-downloads-en/"
EXPECTED_SOURCE_HOST = "ais.nav.pt"
EXPECTED_KML_FOLDERS = (
    "ATS airspace — FIR, UIR, CTA, TMA and other controlled airspace",
    "ATS routes and reporting points",
    "Navigation aids and significant points",
    "Prohibited, restricted, danger and other warning areas",
    "Aerodromes and heliports",
    "Aerodrome movement areas and procedures",
)
KML_NS = {"kml": "http://www.opengis.net/kml/2.2"}


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[tuple[str, str]] = []
        self._href: str | None = None
        self._anchor_text: list[str] = []
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            self._href = dict(attrs).get("href")
            self._anchor_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._href is not None:
            self.anchors.append((" ".join(" ".join(self._anchor_text).split()), self._href))
            self._href = None

    def handle_data(self, data: str) -> None:
        self._text.append(data)
        if self._href is not None:
            self._anchor_text.append(data)


def parse_publication_page(page: str, source_url: str = SOURCE_PAGE) -> dict[str, str]:
    """Extract the advertised complete eAIP ZIP and publication metadata."""
    parser = _PageParser()
    parser.feed(page)
    all_text = " ".join(" ".join(parser._text).split())
    zip_url = None
    for label, href in parser.anchors:
        if label.casefold() == "eaip - iso disk (complete eaip)".casefold():
            candidate = urljoin(source_url, html.unescape(href))
            parsed = urlparse(candidate)
            if parsed.scheme != "https" or parsed.hostname != EXPECTED_SOURCE_HOST:
                raise ValueError(f"Unexpected eAIP ZIP host or scheme: {candidate}")
            if not parsed.path.lower().endswith(".zip"):
                raise ValueError(f"Advertised eAIP publication is not a ZIP: {candidate}")
            zip_url = candidate
            break
    if not zip_url:
        raise ValueError("Could not find NAV Portugal's complete eAIP ZIP link")

    effective = re.search(r"\bEffective\s+(\d{1,2}-[A-Za-z]{3}-\d{4})\b", all_text, re.I)
    release = re.search(r"\bAIP Amendment\s+(AIRAC\s+\d{3}-\d{4})\b", all_text, re.I)
    if not effective or not release:
        raise ValueError("Could not parse the current eAIP release and effective date")
    release_name = "AIP Amendment " + " ".join(release.group(1).split())
    return {
        "source_page": source_url,
        "zip_url": zip_url,
        "release": release_name,
        "effective_date": effective.group(1),
    }


def validate_eaip_archive(archive_bytes: bytes) -> None:
    """Check ZIP integrity and the ISO9660 image published as the complete eAIP."""
    try:
        with zipfile.ZipFile(BytesIO(archive_bytes)) as archive:
            if archive.testzip() is not None:
                raise ValueError("The eAIP ZIP contains a corrupt member")
            members = [member for member in archive.infolist() if not member.is_dir()]
            if len(members) != 1 or not members[0].filename.casefold().endswith(".iso"):
                raise ValueError("The complete eAIP ZIP must contain one ISO disk image")
            if members[0].file_size < 32775:
                raise ValueError("The eAIP ISO image is too small to contain an ISO9660 volume descriptor")
            with archive.open(members[0]) as image:
                image.seek(32768)
                descriptor = image.read(7)
    except zipfile.BadZipFile as exc:
        raise ValueError("The advertised eAIP download is not a valid ZIP archive") from exc
    if len(descriptor) != 7 or descriptor[1:6] != b"CD001" or descriptor[6] != 1:
        raise ValueError("The complete eAIP download does not contain a valid ISO9660 image")


def _coordinates(text: str) -> list[tuple[float, float, float]]:
    result: list[tuple[float, float, float]] = []
    for token in text.split():
        parts = token.split(",")
        if len(parts) not in (2, 3):
            raise ValueError(f"Malformed KML coordinate tuple: {token}")
        try:
            lon, lat = float(parts[0]), float(parts[1])
            altitude = float(parts[2]) if len(parts) == 3 else 0.0
        except ValueError as exc:
            raise ValueError(f"Non-numeric KML coordinate tuple: {token}") from exc
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError(f"Out-of-range KML coordinate: {token}")
        result.append((lon, lat, altitude))
    if not result:
        raise ValueError("KML geometry has no coordinates")
    return result


def validate_kml(content: bytes, approved_state: dict[str, object] | None = None) -> None:
    """Validate KML structure and basic coordinate topology, not chart accuracy."""
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid KML/XML: {exc}") from exc
    if root.tag != f"{{{KML_NS['kml']}}}kml":
        raise ValueError("Root element is not a KML 2.2 document")
    document = root.find("kml:Document", KML_NS)
    if document is None:
        raise ValueError("KML has no Document")
    folder_names = {
        (node.findtext("kml:name", default="", namespaces=KML_NS))
        for node in document.findall("kml:Folder", KML_NS)
    }
    missing = set(EXPECTED_KML_FOLDERS) - folder_names
    if missing:
        raise ValueError("Missing required KML folders: " + ", ".join(sorted(missing)))
    document_text = " ".join(
        node.text or ""
        for node in document.findall("kml:name", KML_NS) + document.findall("kml:description", KML_NS)
    ).casefold()
    if "not for navigation" not in document_text or "flight planning" not in document_text:
        raise ValueError("KML must clearly warn that it is not for navigation or flight planning")
    extended = {
        item.get("name"): item.findtext("kml:value", default="", namespaces=KML_NS)
        for item in document.findall("kml:ExtendedData/kml:Data", KML_NS)
    }
    if not extended.get("source") or not extended.get("source_release"):
        raise ValueError("KML must include source and source-release metadata")
    if extended.get("source") != "NAV Portugal English eAIP":
        raise ValueError("KML source metadata must identify NAV Portugal's English eAIP")
    if extended.get("source_page") != SOURCE_PAGE or not extended.get("effective_date"):
        raise ValueError("KML must include the official source page and effective date")
    if approved_state is not None:
        if extended.get("source_release") != approved_state.get("approved_release"):
            raise ValueError("KML source release does not match the approved source state")
        if extended.get("effective_date") != approved_state.get("approved_effective_date"):
            raise ValueError("KML effective date does not match the approved source state")
        geometry_count = sum(
            len(document.findall(f".//kml:{element}", KML_NS))
            for element in ("Point", "LineString", "Polygon", "MultiGeometry")
        )
        review_status = str(approved_state.get("geometry_review", ""))
        if review_status.startswith("No geometries approved") and geometry_count:
            raise ValueError("KML contains geometry despite the source state approving none")
    for point in document.findall(".//kml:Point", KML_NS):
        _coordinates(point.findtext("kml:coordinates", default="", namespaces=KML_NS))
    for line in document.findall(".//kml:LineString", KML_NS):
        if len(_coordinates(line.findtext("kml:coordinates", default="", namespaces=KML_NS))) < 2:
            raise ValueError("A KML LineString must contain at least two coordinates")
    for ring in document.findall(".//kml:LinearRing", KML_NS):
        coords = _coordinates(ring.findtext("kml:coordinates", default="", namespaces=KML_NS))
        if len(coords) < 4 or coords[0][:2] != coords[-1][:2]:
            raise ValueError("A KML polygon ring must have at least four coordinates and be closed")


def validate_network_link(content: bytes) -> None:
    """Validate the public KML entry point and its daily refresh policy."""
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid KML/XML: {exc}") from exc
    if root.tag != f"{{{KML_NS['kml']}}}kml":
        raise ValueError("Root element is not a KML 2.2 document")
    links = root.findall(".//kml:NetworkLink", KML_NS)
    if len(links) != 1:
        raise ValueError("The entry-point KML must contain exactly one NetworkLink")
    link = links[0].find("kml:Link", KML_NS)
    if link is None:
        raise ValueError("The NetworkLink has no Link element")
    href = link.findtext("kml:href", default="", namespaces=KML_NS)
    parsed = urlparse(href)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "fabriciod15.github.io"
        or not parsed.path.endswith("/GoogleEarth_OATC-VFR/portugal-eaip.kml")
    ):
        raise ValueError("The NetworkLink must target the public hosted master KML")
    if link.findtext("kml:refreshMode", default="", namespaces=KML_NS) != "onInterval":
        raise ValueError("The NetworkLink must use interval refresh")
    if link.findtext("kml:refreshInterval", default="", namespaces=KML_NS) != "86400":
        raise ValueError("The NetworkLink must refresh daily")


def _fetch(url: str) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Portugal-eAIP-Google-Earth-monitor/1.0"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        if response.status != 200:
            raise RuntimeError(f"Source request failed with HTTP {response.status}: {url}")
        return response.read()


def _write_report(
    path: Path, status: str, publication: dict[str, object], digest: str, detail: str
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# NAV Portugal eAIP source check\n\n"
        f"- Result: **{status}**\n"
        f"- Source page: {publication['source_page']}\n"
        f"- Download: {publication['zip_url']}\n"
        f"- Observed release: {publication['release']}\n"
        f"- Effective date: {publication['effective_date']}\n"
        f"- HTTP ETag: `{publication.get('etag', 'unavailable')}`\n"
        f"- Last modified: {publication.get('last_modified', 'unavailable')}\n"
        f"- Content length: {publication.get('content_length', 'unavailable')} bytes\n"
        f"- Download SHA-256: `{digest}`\n\n"
        f"## Outcome\n\n{detail}\n",
        encoding="utf-8",
    )


def _head(url: str) -> dict[str, object]:
    request = urllib.request.Request(
        url,
        method="HEAD",
        headers={"User-Agent": "Portugal-eAIP-Google-Earth-monitor/1.0"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        if response.status != 200:
            raise RuntimeError(f"Source HEAD request failed with HTTP {response.status}: {url}")
        headers = response.headers
        etag = headers.get("ETag")
        last_modified = headers.get("Last-Modified")
        content_length = headers.get("Content-Length")
        if not etag or not last_modified or not content_length:
            raise ValueError("The eAIP download lacks ETag, Last-Modified, or Content-Length metadata")
        try:
            length = int(content_length)
        except ValueError as exc:
            raise ValueError("The eAIP download has an invalid Content-Length") from exc
        return {"etag": etag, "last_modified": last_modified, "content_length": length}


def compare_source_to_approval(
    publication: dict[str, object], state: dict[str, object]
) -> tuple[bool, str]:
    """Compare release and HTTP validators without downloading the 219 MB unchanged ISO."""
    fields = (
        ("zip_url", "approved_zip_url"),
        ("release", "approved_release"),
        ("effective_date", "approved_effective_date"),
        ("etag", "approved_etag"),
        ("last_modified", "approved_last_modified"),
        ("content_length", "approved_content_length"),
    )
    changed = [
        live_key
        for live_key, approved_key in fields
        if publication.get(live_key) != state.get(approved_key)
    ]
    if changed:
        names = ", ".join(changed)
        return (
            False,
            f"The official eAIP source changed in: {names}. Its archive will be fingerprinted "
            "for this report, but the approved KML has not been changed. No GIS feed or "
            "sufficiently validated automatic conversion is available; human review is required.",
        )
    return (
        True,
        "The publication label, effective date, download URL, ETag, last-modified time, and "
        "content length match the approved baseline. No geometry changes were made.",
    )


def check_source(state_path: Path, report_path: Path) -> int:
    publication = {
        "source_page": SOURCE_PAGE,
        "zip_url": "unavailable",
        "release": "unknown (source could not be parsed)",
        "effective_date": "unknown",
    }
    digest = "unavailable"
    try:
        page_bytes = _fetch(SOURCE_PAGE)
        publication = parse_publication_page(page_bytes.decode("utf-8", errors="replace"))
        publication.update(_head(publication["zip_url"]))
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        detail = (
            f"Source validation is blocked: {exc}. The current source version may be unavailable "
            "or its format may have changed. The hosted KML was not changed; verify the official "
            "publication and review geometry before approving an update."
        )
        _write_report(report_path, "BLOCKED — source could not be verified", publication, digest, detail)
        print(detail, file=sys.stderr)
        return 2

    unchanged, detail = compare_source_to_approval(publication, state)
    if unchanged:
        _write_report(report_path, "UNCHANGED — approved baseline", publication, "not downloaded (HTTP metadata unchanged)", detail)
        print(detail)
        return 0
    try:
        archive = _fetch(str(publication["zip_url"]))
        validate_eaip_archive(archive)
        digest = hashlib.sha256(archive).hexdigest()
    except (OSError, ValueError, RuntimeError) as exc:
        detail += f" Archive validation was also blocked: {exc}."
        _write_report(report_path, "REVIEW REQUIRED — changed source failed validation", publication, "unavailable", detail)
        print(detail, file=sys.stderr)
        return 2
    _write_report(report_path, "REVIEW REQUIRED — source changed", publication, digest, detail)
    print(detail, file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    check = subparsers.add_parser("check", help="check the official publication against its approved baseline")
    check.add_argument("--state", type=Path, required=True)
    check.add_argument("--report", type=Path, required=True)
    validate = subparsers.add_parser("validate-kml", help="validate KML structure and coordinate topology")
    validate.add_argument("path", type=Path)
    validate.add_argument("--state", type=Path)
    network_link = subparsers.add_parser(
        "validate-network-link", help="validate the hosted KML network-link entry point"
    )
    network_link.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    if args.command == "check":
        return check_source(args.state, args.report)
    try:
        if args.command == "validate-kml":
            state = json.loads(args.state.read_text(encoding="utf-8")) if args.state else None
            validate_kml(args.path.read_bytes(), state)
        else:
            validate_network_link(args.path.read_bytes())
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Validated {args.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
