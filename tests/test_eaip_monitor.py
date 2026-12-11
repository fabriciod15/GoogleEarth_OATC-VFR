import io
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from eaip_monitor import (
    parse_publication_page,
    compare_source_to_approval,
    validate_eaip_archive,
    validate_kml,
    validate_network_link,
)


PUBLICATION_PAGE = """
<html><body>
  <p>Effective 26-Nov-2026</p>
  <p>AIP Amendment AIRAC 008-2026</p>
  <a href="/wp-content/AIP%20ISO.zip">eAIP - ISO Disk (complete eAIP)</a>
</body></html>
"""


def make_archive(menu_name="EAIP_PORTUGAL.ISO"):
    image = bytearray(32775)
    image[32768:32775] = b"\x01CD001\x01"
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(menu_name, image)
    return output.getvalue()


def make_kml(coordinates=""):
    geometry = ""
    if coordinates:
        geometry = (
            "<Placemark><Point><coordinates>"
            + coordinates
            + "</coordinates></Point></Placemark>"
        )
    return f"""<?xml version="1.0"?>
    <kml xmlns="http://www.opengis.net/kml/2.2"><Document>
      <name>Portugal eAIP — NOT FOR NAVIGATION or flight planning</name>
      <description>Not for navigation or flight planning</description>
      <ExtendedData>
        <Data name="source"><value>NAV Portugal English eAIP</value></Data>
        <Data name="source_page"><value>https://ais.nav.pt/eaip-downloads-en/</value></Data>
        <Data name="effective_date"><value>26-Nov-2026</value></Data>
        <Data name="source_release"><value>AIP Amendment AIRAC 008-2026</value></Data>
      </ExtendedData>
      {''.join(f'<Folder><name>{name}</name></Folder>' for name in (
        "ATS airspace — FIR, UIR, CTA, TMA and other controlled airspace",
        "ATS routes and reporting points",
        "Navigation aids and significant points",
        "Prohibited, restricted, danger and other warning areas",
        "Aerodromes and heliports",
        "Aerodrome movement areas and procedures"))}
      {geometry}
    </Document></kml>""".encode()


def make_network_link(target="https://fabriciod15.github.io/GoogleEarth_OATC-VFR/portugal-eaip.kml"):
    return f"""<?xml version="1.0"?>
    <kml xmlns="http://www.opengis.net/kml/2.2"><Document><NetworkLink>
      <Link><href>{target}</href><refreshMode>onInterval</refreshMode>
      <refreshInterval>86400</refreshInterval></Link>
    </NetworkLink></Document></kml>""".encode()


class PublicationPageTests(unittest.TestCase):
    def test_extracts_authoritative_download_and_version(self):
        result = parse_publication_page(PUBLICATION_PAGE)
        self.assertEqual(result["release"], "AIP Amendment AIRAC 008-2026")
        self.assertEqual(result["effective_date"], "26-Nov-2026")
        self.assertEqual(
            result["zip_url"],
            "https://ais.nav.pt/wp-content/AIP%20ISO.zip",
        )

    def test_rejects_non_authoritative_download_host(self):
        page = PUBLICATION_PAGE.replace("/wp-content/AIP%20ISO.zip", "https://example.com/aip.zip")
        with self.assertRaisesRegex(ValueError, "Unexpected eAIP ZIP host"):
            parse_publication_page(page)

    def test_requires_release_metadata(self):
        with self.assertRaisesRegex(ValueError, "release and effective date"):
            parse_publication_page(PUBLICATION_PAGE.replace("AIRAC 008-2026", "AIRAC unknown"))


class ApprovalComparisonTests(unittest.TestCase):
    def setUp(self):
        self.publication = {
            "zip_url": "https://ais.nav.pt/current.zip",
            "release": "AIP Amendment AIRAC 008-2026",
            "effective_date": "26-Nov-2026",
            "etag": '"approved"',
            "last_modified": "Thu, 22 Oct 2026 13:48:53 GMT",
            "content_length": 219431224,
        }
        self.state = {
            "approved_zip_url": "https://ais.nav.pt/current.zip",
            "approved_release": "AIP Amendment AIRAC 008-2026",
            "approved_effective_date": "26-Nov-2026",
            "approved_etag": '"approved"',
            "approved_last_modified": "Thu, 22 Oct 2026 13:48:53 GMT",
            "approved_content_length": 219431224,
        }

    def test_new_release_requires_review_without_changing_approval(self):
        publication = dict(self.publication, release="AIP Amendment AIRAC 009-2026")
        original_state = dict(self.state)
        unchanged, _ = compare_source_to_approval(publication, self.state)
        self.assertFalse(unchanged)
        self.assertEqual(self.state, original_state)

    def test_http_validator_change_requires_review(self):
        publication = dict(self.publication, etag='"changed"')
        unchanged, _ = compare_source_to_approval(publication, self.state)
        self.assertFalse(unchanged)

    def test_matching_source_metadata_is_unchanged(self):
        unchanged, _ = compare_source_to_approval(self.publication, self.state)
        self.assertTrue(unchanged)


class ArchiveValidationTests(unittest.TestCase):
    def test_accepts_valid_english_eaip_package(self):
        validate_eaip_archive(make_archive())

    def test_rejects_archive_without_iso_image(self):
        with self.assertRaisesRegex(ValueError, "one ISO disk image"):
            validate_eaip_archive(make_archive("publication/readme.txt"))

    def test_rejects_non_zip_download(self):
        with self.assertRaisesRegex(ValueError, "not a valid ZIP"):
            validate_eaip_archive(b"not a zip")


class KmlValidationTests(unittest.TestCase):
    def test_accepts_structured_empty_layer(self):
        validate_kml(make_kml())

    def test_rejects_source_metadata_that_does_not_match_approval(self):
        state = {
            "approved_release": "AIP Amendment AIRAC 009-2026",
            "approved_effective_date": "26-Nov-2026",
            "geometry_review": "No geometries approved",
        }
        with self.assertRaisesRegex(ValueError, "source release does not match"):
            validate_kml(make_kml(), state)

    def test_rejects_out_of_range_coordinate(self):
        with self.assertRaisesRegex(ValueError, "Out-of-range"):
            validate_kml(make_kml("181,0,0"))

    def test_rejects_unclosed_polygon_ring(self):
        kml = make_kml().decode().replace(
            "</Document>",
            "<Placemark><Polygon><outerBoundaryIs><LinearRing>"
            "<coordinates>0,0 1,0 1,1 0,1</coordinates>"
            "</LinearRing></outerBoundaryIs></Polygon></Placemark></Document>",
        ).encode()
        with self.assertRaisesRegex(ValueError, "ring must"):
            validate_kml(kml)

    def test_accepts_daily_public_network_link(self):
        validate_network_link(make_network_link())

    def test_rejects_untrusted_network_link_target(self):
        with self.assertRaisesRegex(ValueError, "public hosted master KML"):
            validate_network_link(make_network_link("https://example.com/portugal-eaip.kml"))


if __name__ == "__main__":
    unittest.main()
