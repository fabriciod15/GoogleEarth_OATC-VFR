# Portugal eAIP layers for Google Earth

This repository hosts a public KML entry point and a daily monitor for the
English-language Portugal eAIP published by NAV Portugal. It is intended as a
visualization aid only. **It is not authoritative for navigation, flight
planning, or operational decisions. Always consult the current official AIP,
NOTAMs, and other applicable sources.**

## Import into an existing Google Earth project

After GitHub Pages has completed its first deployment:

1. In Google Earth on the web, open your project and choose **New feature >
   Import file**.
2. Import [`site/network-link.kml`](https://fabriciod15.github.io/GoogleEarth_OATC-VFR/network-link.kml)
   from its public URL, or download it and select the file. Google Earth web
   documents support for simple KML network links in cloud projects.
3. Keep the network link enabled. It requests the hosted
   [`portugal-eaip.kml`](https://fabriciod15.github.io/GoogleEarth_OATC-VFR/portugal-eaip.kml)
   and refreshes it daily.

This only gives import instructions; the repository does not connect to or
modify anyone's Google Earth project. Direct KML downloads are also available
from the links above.

## What is and is not automated

The GitHub Actions workflow runs every day at 04:00 UTC. It reads NAV Portugal's
English eAIP publications page and checks the advertised complete eAIP ZIP's
release, effective date, ETag, last-modified time, and size. This avoids
re-downloading the unchanged 219 MB ISO image every day. When any source
metadata changes, it downloads and verifies the ZIP/ISO and records its
SHA-256 in the review report. It validates the hosted KML and publishes the
Pages site only after those checks pass. Any new publication or changed archive
is reported as requiring review; it does not replace the hosted KML or its last
approved geometry. The review report is retained as a workflow artifact, and
the run fails visibly rather than treating an unreviewed source as current.

NAV Portugal currently supplies the eAIP as online HTML plus ZIP/PDF
publications, not a ready-made GIS feed. The eAIP contains chart-derived and
text-described boundaries, including arcs and boundaries following other
features. No geometry has been inferred from those sources. The KML therefore
currently contains an organized set of empty folders and explicit review
warnings, not AIP areas. Converting a release into complete, validated
geographic layers still requires human review and a defensible geometry source
or repeatable chart georeferencing process. A change to the eAIP is **not**
automatically an update to the KML.

When geometry is reviewed, update `site/portugal-eaip.kml` and the approved
release, effective date, download URL, ETag, last-modified time, and size from
the blocked workflow's source report in `config/source-state.json` together.
The KML validator checks
coordinate ranges and polygon closure; it cannot establish that geometry
matches the source chart or text. Do not approve geometry on the basis of
machine validation alone.

## Sources and implementation

- [NAV Portugal English eAIP publications](https://ais.nav.pt/eaip-downloads-en/)
- [Current online English eAIP](https://ais.nav.pt/wp-content/uploads/AIS_Files/eAIP_Current/eAIP_Online/eAIP/html/index.html)
- [Google Earth: import data](https://developers.google.com/maps/documentation/earth/import-data)
- [Google Earth: supported data types and KML network links](https://developers.google.com/maps/documentation/earth/projects-kml)

The source monitor and KML structural validator use only the Python standard
library. Run focused tests with `python -m unittest discover -s tests`.
