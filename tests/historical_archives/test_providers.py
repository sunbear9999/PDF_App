from __future__ import annotations

import json
from pathlib import Path

from plugins.historical_archives.models import ArchiveQuery
from plugins.historical_archives.providers.iiif import IIIFManifestProvider
from plugins.historical_archives.providers.internet_archive import InternetArchiveProvider
from plugins.historical_archives.providers.loc import LibraryOfCongressProvider


FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_loc_query_and_normalization():
    provider = LibraryOfCongressProvider()
    query = ArchiveQuery(
        original_query="railroad wreck",
        date_from="1900",
        date_to="1910",
        location="Colorado",
        publication="Evening star",
    )
    params = provider.build_params(query)
    assert params["dates"] == "1900/1910"
    assert "location:Colorado" in params["fa"]
    assert "partof:Evening star" in params["fa"]
    result = provider.normalize(load_fixture("loc_search.json")["results"][0], query)
    assert result.provider_record_id.startswith("sn83045462")
    assert result.publication == "Evening star"
    assert result.ocr_snippet.startswith("...")
    assert result.assets[0].kind == "image"
    assert result.raw_metadata["identifiers"]["lccn"] == "sn83045462"


def test_loc_upgrades_provider_http_links_before_network_use():
    provider = LibraryOfCongressProvider()
    item = load_fixture("loc_search.json")["results"][0]
    item["id"] = item["id"].replace("https://", "http://")
    item["image_url"] = [
        item["image_url"][0].replace("https://", "http://")
    ]
    item["word_coordinates_url"] = item["word_coordinates_url"].replace(
        "https://", "http://"
    )

    result = provider.normalize(
        item, ArchiveQuery(original_query="railroad")
    )

    assert result.persistent_url.startswith("https://")
    assert result.thumbnail_url.startswith("https://")
    assert result.assets
    assert all(asset.url.startswith("https://") for asset in result.assets)
    assert result.raw_metadata["word_coordinates_url"].startswith("https://")


def test_internet_archive_query_and_asset_priority():
    provider = InternetArchiveProvider()
    query = ArchiveQuery(
        original_query='railroad "wreck"',
        date_from="1900-01-01",
        date_to="1910-12-31",
    )
    built = provider.build_query(query)
    assert "mediatype:texts" in built
    assert 'railroad AND "wreck"' in built
    result = provider.normalize(load_fixture("ia_search.json")["response"]["docs"][0], query)

    class Client:
        def get_json(self, *_args, **_kwargs):
            return load_fixture("ia_metadata.json")

    assets = provider.resolve_assets(result, Client())
    assert assets[0].label == "Text PDF"
    assert any(asset.kind == "ocr" for asset in assets)
    assert not any("jp2.zip" in asset.url for asset in assets)


def test_provider_native_boolean_and_filter_translation():
    query = ArchiveQuery(
        original_query='"Chair Creek" OR derailment',
        exact_phrase="rail road",
        excluded_words="modern",
        title="Daily News",
        creator="Smith",
        subject="railroads",
        location="Colorado",
        publication="coloradohistoricnewspapers",
        language="English",
        result_type="newspaper",
        sort="oldest",
    )
    loc = LibraryOfCongressProvider()
    loc_params = loc.build_params(query)
    assert '"Chair Creek" OR derailment' in loc_params["q"]
    assert "NOT modern" in loc_params["q"]
    assert "location:Colorado" in loc_params["fa"]
    assert "contributor:Smith" in loc_params["fa"]
    assert loc_params["sb"] == "date"

    ia = InternetArchiveProvider()
    built = ia.build_query(query)
    assert 'title:(Daily AND News)' in built
    assert 'creator:(Smith)' in built
    assert 'coverage:"Colorado"' in built
    assert 'collection:"coloradohistoricnewspapers"' in built
    assert "mediatype:texts" in built
    assert ia.build_params(query)["sort[]"] == "date asc"


def test_provider_schemas_describe_supported_native_fields():
    loc = LibraryOfCongressProvider()
    ia = InternetArchiveProvider()
    iiif = IIIFManifestProvider()
    assert "location" in loc.search_schema.fields
    assert "creator" in ia.search_schema.fields
    assert any(option.value == "popularity" for option in ia.search_schema.sort_options)
    assert iiif.search_schema.accepts_manifest_url


def test_iiif_v3_manifest_is_normalized_per_canvas():
    provider = IIIFManifestProvider()
    results = provider.parse_manifest(
        load_fixture("iiif_v3.json"),
        "https://example.org/iiif/manifest/1",
    )
    assert len(results) == 1
    result = results[0]
    assert result.title.endswith("Page 1")
    assert result.assets[0].url == "https://example.org/iiif/image/1/full/2000,/0/default.jpg"
    assert result.raw_metadata["identifiers"]["canvas"].endswith("/canvas/1")


def test_iiif_rejects_manifest_without_canvases():
    provider = IIIFManifestProvider()
    try:
        provider.parse_manifest({"id": "https://example.org/empty"}, "https://example.org/empty")
    except ValueError as exc:
        assert "canvases" in str(exc)
    else:
        raise AssertionError("Expected invalid manifest to be rejected")
