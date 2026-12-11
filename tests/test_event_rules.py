"""SD-12 (Event JSON-LD), SD-13 (site-config page types) and home detection for
SD-02/SD-08 (an audited deep URL is not the home page)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sitekit import ORIGIN, FakeSite, good_crawl, good_pages, html, make_crawl, page
from test_server import call, use_site

from pss_seo_inspector.engine import run_audit
from pss_seo_inspector.models import Finding, Severity
from pss_seo_inspector.site_config import SiteConfig

EVENT_URL = f"{ORIGIN}/sr/event/ridge-trail-2026"
FULL_EVENT: dict[str, Any] = {
    "@type": "SportsEvent",
    "name": "Ridge Trail 2026",
    "startDate": "2026-07-26T09:00:00+02:00",
    "endDate": "2026-07-26",
    "location": {
        "@type": "Place",
        "name": "Ridge Valley",
        "address": {"@type": "PostalAddress", "addressCountry": "RS"},
    },
    "description": "Trail race on the ridge.",
    "eventStatus": "https://schema.org/EventScheduled",
    "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
    "image": f"{ORIGIN}/ridge.jpg",
    "organizer": {"@type": "Organization", "name": "Ridge Club"},
    "offers": {"@type": "Offer", "price": "30", "priceCurrency": "EUR"},
}


def ld(node: dict[str, Any]) -> str:
    body = json.dumps({"@context": "https://schema.org", **node})
    return f'<script type="application/ld+json">{body}</script>'


def sd12(url: str, body: str = "", head: str = "", **kw: Any) -> list[Finding]:
    pages = [*good_pages(), page(url, html(url=url, body=body, head_extra=head))]
    result = run_audit(good_crawl(pages=pages), kw.get("config"), ["SD-12"])
    return result.findings


# -- SD-12: detection ---------------------------------------------------------


def test_event_path_without_jsonld_is_medium() -> None:
    findings = sd12(EVENT_URL, "<p>Ridge Trail</p>")
    assert [f.severity for f in findings] == [Severity.medium]
    assert "URL path '/event/ridge-trail-2026'" in findings[0].evidence
    assert "0 JSON-LD block(s)" in findings[0].evidence


def test_events_listing_path_is_not_an_event_page() -> None:
    assert sd12(f"{ORIGIN}/sr/events", "<p>All races</p>") == []


def test_config_page_type_marks_event_pages() -> None:
    config = SiteConfig.model_validate(
        {"page_types": [{"pattern": "^/sr/utrka/", "schema_type": "SportsEvent"}]}
    )
    url = f"{ORIGIN}/sr/utrka/ridge"
    findings = sd12(url, "<p>Ridge</p>", config=config)
    assert len(findings) == 1 and "site config page type" in findings[0].evidence


def test_date_and_distance_heuristic_is_low() -> None:
    body = "<p>Trail · 2026-07-26</p><p>Ridge Valley</p><p>24.5 km</p>"
    findings = sd12(f"{ORIGIN}/races/ridge", body)
    assert [f.severity for f in findings] == [Severity.low]
    assert "2026-07-26" in findings[0].evidence and "24.5 km" in findings[0].evidence


@pytest.mark.parametrize(
    "body",
    [
        # a listing: many dates
        "<p>2026-07-26 10 km</p><p>2026-08-02 21 km</p><p>2026-09-13 42 km</p>",
        # a distance but no date (a track page)
        "<p>Ridge loop</p><p>23.96 km</p>",
    ],
)
def test_heuristic_skips_listings_and_pages_without_date(body: str) -> None:
    assert sd12(f"{ORIGIN}/races/x", body) == []


def test_heuristic_skips_articles() -> None:
    head = ld({"@type": "BlogPosting", "headline": "My race"})
    assert sd12(f"{ORIGIN}/blog/x", "<p>2026-07-26 I ran 21 km</p>", head) == []


# -- SD-12: validation --------------------------------------------------------


def test_full_event_passes() -> None:
    assert sd12(EVENT_URL, head=ld(FULL_EVENT)) == []


def test_event_missing_required_and_recommended() -> None:
    node = {"@type": "Event", "name": "Ridge", "location": {"@type": "Place"}}
    findings = sd12(EVENT_URL, head=ld(node))
    high = [f for f in findings if f.severity is Severity.high]
    assert len(high) == 1
    assert "startDate" in high[0].evidence and "location.address" in high[0].evidence
    low = [f for f in findings if f.severity is Severity.low]
    assert len(low) == 1 and "eventStatus" in low[0].evidence


def test_event_location_as_text_and_bad_dates() -> None:
    node = {
        **FULL_EVENT,
        "location": "Ridge Valley",
        "startDate": "26.07.2026",
        "endDate": "2025-01-01",
        "eventStatus": "Scheduled",
    }
    findings = sd12(EVENT_URL, head=ld(node))
    text = " | ".join(f.evidence for f in findings)
    assert "location is text, not a Place with address" in text
    assert "startDate '26.07.2026' is not ISO 8601" in text
    assert "eventStatus 'Scheduled' is not a schema.org value" in text


def test_end_before_start_and_virtual_location() -> None:
    node = {
        **FULL_EVENT,
        "startDate": "2026-07-26",
        "endDate": "2026-07-20",
        "location": {"@type": "VirtualLocation"},
    }
    text = " | ".join(f.evidence for f in sd12(EVENT_URL, head=ld(node)))
    assert "endDate 2026-07-20 is before startDate 2026-07-26" in text
    assert "location.url (VirtualLocation)" in text


def test_event_validated_on_any_page() -> None:
    node = {"@type": "MusicEvent", "name": "Gig"}
    findings = sd12(f"{ORIGIN}/a-plain-page", head=ld(node))
    assert any(f.severity is Severity.high for f in findings)


# -- SD-13 --------------------------------------------------------------------

TRACKS = SiteConfig.model_validate(
    {
        "page_types": [
            {"pattern": "^/sr/tracks/", "schema_type": "Place", "name": "track"},
            {"pattern": "^/sr/event/", "schema_type": "SportsEvent"},
        ]
    }
)


def test_sd13_reports_missing_declared_type_and_leaves_events_to_sd12() -> None:
    track = f"{ORIGIN}/sr/tracks/ridge-24k"
    pages = [
        *good_pages(),
        page(track, html(url=track, head_extra=ld({"@type": "WebPage"}))),
        page(EVENT_URL, html(url=EVENT_URL)),
    ]
    result = run_audit(good_crawl(pages=pages), TRACKS, ["SD-13"])
    assert [f.url for f in result.findings] == [track]
    assert "No Place JSON-LD on a 'track' page" in result.findings[0].evidence
    assert "WebPage" in result.findings[0].evidence


def test_sd13_without_page_types_is_manual_not_passed() -> None:
    result = run_audit(good_crawl(), None, ["SD-13"])
    assert result.passed == [] and result.findings == []
    assert "page_types" in result.manual[0].description


def test_page_type_schema_type_is_validated() -> None:
    with pytest.raises(ValueError):
        SiteConfig.model_validate(
            {"page_types": [{"pattern": "(", "schema_type": "Place"}]}
        )
    with pytest.raises(ValueError):
        SiteConfig.model_validate(
            {"page_types": [{"pattern": "^/x", "schema_type": "schema:Place"}]}
        )


# -- SD-02 / SD-08: the home page ---------------------------------------------


def _single_page_crawl(url: str, head: str = "") -> Any:
    """What audit_url builds: one page, start_url = that page."""
    crawl = make_crawl([page(url, html(url=url, head_extra=head))], sitemaps=[])
    return crawl.model_copy(update={"start_url": url})


def test_deep_start_url_is_not_treated_as_home() -> None:
    result = run_audit(_single_page_crawl(EVENT_URL), None, ["SD-02", "SD-08"])
    assert result.findings == []
    assert len(result.manual) == 2
    assert all("not the home page" in m.description for m in result.manual)


@pytest.mark.parametrize("path", ["/sr", "/en-us/"])
def test_locale_start_url_is_the_home(path: str) -> None:
    result = run_audit(_single_page_crawl(ORIGIN + path), None, ["SD-02", "SD-08"])
    assert {f.rule_id for f in result.findings} == {"SD-02", "SD-08"}


@pytest.mark.anyio
async def test_audit_url_on_deep_page_does_not_report_home_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    site = FakeSite()
    robots = "User-agent: *\n"
    site.add("https://run.test/robots.txt", robots, content_type="text/plain")
    url = "https://run.test/sr/event/ridge-trail-2026"
    site.add(url, html(url=url, body="<p>Ridge Trail</p>"))
    use_site(monkeypatch, site)
    result = await call("audit_url", {"url": url})
    data = result.structured_content
    ids = {f["rule_id"] for f in data["findings"]}
    assert not ids & {"SD-02", "SD-08"}
    assert "SD-12" in ids


# -- review fixes (d117240) ---------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/events/page/2",
        "/events/category/trail",
        "/en/events/2026",
        "/sr/event/ridge/race/24k",
        "/events/tag/night",
        "/events/category",
        "/events/page",
        "/events/archive/",
    ],
)
def test_event_listing_paths_are_not_event_pages(path: str) -> None:
    assert sd12(ORIGIN + path, "<p>Races</p>") == []


def test_nested_event_counts_on_event_page() -> None:
    node = {"@type": "WebPage", "name": "Ridge", "about": FULL_EVENT}
    assert sd12(EVENT_URL, head=ld(node)) == []


def test_config_event_type_is_enforced() -> None:
    config = SiteConfig.model_validate(
        {"page_types": [{"pattern": "/event/", "schema_type": "SportsEvent"}]}
    )
    plain = {**FULL_EVENT, "@type": "Event"}
    findings = sd12(EVENT_URL, head=ld(plain), config=config)
    assert len(findings) == 1
    assert "expects SportsEvent" in findings[0].evidence
    assert sd12(EVENT_URL, head=ld(FULL_EVENT), config=config) == []
    generic = SiteConfig.model_validate(
        {"page_types": [{"pattern": "/event/", "schema_type": "Event"}]}
    )
    assert sd12(EVENT_URL, head=ld(FULL_EVENT), config=generic) == []


def test_sd13_accepts_subtypes() -> None:
    config = SiteConfig.model_validate(
        {"page_types": [{"pattern": "^/a$", "schema_type": "Store"}]}
    )
    url = f"{ORIGIN}/a"
    pages = [
        good_pages()[0],
        page(url, html(url=url, head_extra=ld({"@type": "ClothingStore"}))),
    ]
    result = run_audit(good_crawl(pages=pages), config, ["SD-13"])
    assert result.findings == [] and result.passed == ["SD-13"]


def test_same_date_in_several_formats_counts_once() -> None:
    body = (
        "<p>Trail · 2026-04-12 · 24.5 km</p><p>Start 12.04.2026.</p>"
        '<p><time datetime="2026-04-12T09:00">9:00</time></p>'
    )
    findings = sd12(f"{ORIGIN}/races/ridge", body)
    assert [f.severity for f in findings] == [Severity.low]


@pytest.mark.parametrize(
    "path", ["/faq", "/map", "/top-10", "/pro-tips", "/go", "/up", "/qa-tips"]
)
def test_short_words_are_not_locale_homes(path: str) -> None:
    result = run_audit(_single_page_crawl(ORIGIN + path), None, ["SD-02", "SD-08"])
    assert result.findings == []


@pytest.mark.parametrize("path", ["/sr-Latn", "/en-GB", "/es-419", "/index.php"])
def test_locale_variants_and_index_are_home(path: str) -> None:
    result = run_audit(_single_page_crawl(ORIGIN + path), None, ["SD-02", "SD-08"])
    assert {f.rule_id for f in result.findings} == {"SD-02", "SD-08"}


def test_status_and_mode_as_id_objects_are_valid() -> None:
    node = {
        **FULL_EVENT,
        "eventStatus": {"@id": "https://schema.org/EventScheduled"},
        "eventAttendanceMode": {"@id": "https://schema.org/OfflineEventAttendanceMode"},
    }
    assert sd12(EVENT_URL, head=ld(node)) == []


def test_event_series_is_not_checked_as_an_event() -> None:
    node = {"@type": "EventSeries", "name": "Cup"}
    assert sd12(f"{ORIGIN}/x", head=ld(node)) == []


def test_event_series_page_type_requires_only_name() -> None:
    config = SiteConfig.model_validate(
        {"page_types": [{"pattern": "^/series/", "schema_type": "EventSeries"}]}
    )
    url = f"{ORIGIN}/series/cup"

    def run(node: dict[str, Any]) -> list[Finding]:
        pages = [good_pages()[0], page(url, html(url=url, head_extra=ld(node)))]
        return run_audit(good_crawl(pages=pages), config, ["SD-12", "SD-13"]).findings

    assert run({"@type": "EventSeries", "name": "Cup"}) == []
    missing = run({"@type": "EventSeries"})
    assert [f.rule_id for f in missing] == ["SD-13"]
    assert "no name" in missing[0].evidence


# -- second review (09b37c6) --------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/events/list/",
        "/events/month/",
        "/events/upcoming",
        "/events/calendar/",
        "/events/2026-05/",
        "/events/2026-05-10/",
    ],
)
def test_event_listing_views_are_not_event_pages(path: str) -> None:
    assert sd12(ORIGIN + path, "<p>Races</p>") == []


def test_only_page_about_events_count_not_series_or_items() -> None:
    graph = {
        "@graph": [
            {"@type": "WebPage", "name": "Ridge", "about": FULL_EVENT},
            {
                "@type": "Organization",
                "name": "Club",
                "event": {"@type": "Event", "name": "Other"},
            },
        ]
    }
    event_with_series = {
        **FULL_EVENT,
        "superEvent": {"@type": "EventSeries", "name": "Cup"},
    }
    assert sd12(EVENT_URL, head=ld(graph)) == []
    page_node = {"@type": "WebPage", "about": event_with_series}
    assert sd12(EVENT_URL, head=ld(page_node)) == []
    only_org = {"@type": "Organization", "event": FULL_EVENT}
    findings = sd12(EVENT_URL, head=ld(only_org))
    assert len(findings) == 1 and "without Event JSON-LD" in findings[0].evidence


@pytest.mark.parametrize(
    ("declared", "found", "ok"),
    [
        ("Course", "GolfCourse", False),
        ("LocalBusiness", "Restaurant", True),
        ("Organization", "SportsClub", True),
        ("Article", "BlogPosting", True),
        ("Place", "Mountain", True),
        ("Store", "ClothingStore", True),
        ("Place", "Landmark", False),
    ],
)
def test_type_matches_uses_explicit_subtypes(
    declared: str, found: str, ok: bool
) -> None:
    from pss_seo_inspector.rules.events import type_matches

    assert type_matches(declared, [found]) is ok


def test_status_as_list_is_checked_item_by_item() -> None:
    good = {**FULL_EVENT, "eventStatus": [{"@id": "https://schema.org/EventScheduled"}]}
    assert sd12(EVENT_URL, head=ld(good)) == []
    bad = {**FULL_EVENT, "eventStatus": ["https://schema.org/EventScheduled", "Soon"]}
    text = " | ".join(f.evidence for f in sd12(EVENT_URL, head=ld(bad)))
    assert "eventStatus 'Soon' is not a schema.org value" in text


def test_time_values_that_are_not_dates_are_ignored() -> None:
    body = (
        "<p>Trail · 2026-04-12 · 24.5 km</p>"
        '<p><time datetime="09:00">9</time><time datetime="2026-05">May</time>'
        '<time datetime="PT3H">3h</time></p>'
    )
    findings = sd12(f"{ORIGIN}/races/ridge", body)
    assert [f.severity for f in findings] == [Severity.low]


# -- third review (cc342be) ---------------------------------------------------


def test_non_event_page_type_wins_over_event_path() -> None:
    config = SiteConfig.model_validate(
        {"page_types": [{"pattern": "^/events/[^/]+/?$", "schema_type": "EventSeries"}]}
    )
    head = ld({"@type": "EventSeries", "name": "Cup"})
    assert sd12(f"{ORIGIN}/events/cup", head=head, config=config) == []


@pytest.mark.parametrize(
    ("declared", "found"),
    [
        ("Organization", "NewsMediaOrganization"),
        ("Organization", "GovernmentOrganization"),
        ("LocalBusiness", "ProfessionalBusiness"),
        ("Place", "ExerciseGym"),
        ("LocalBusiness", "Hostel"),
        ("Place", "Campground"),
        ("LocalBusiness", "AutoRepair"),
        ("LocalBusiness", "ItalianRestaurant"),
    ],
)
def test_type_table_covers_common_subtypes(declared: str, found: str) -> None:
    from pss_seo_inspector.rules.events import type_matches

    assert type_matches(declared, [found])


def test_day_month_slug_is_an_event_detail() -> None:
    findings = sd12(f"{ORIGIN}/events/24-12", "<p>Xmas run</p>")
    assert len(findings) == 1 and "/events/24-12" in findings[0].evidence


# -- fourth review (3e584fa) --------------------------------------------------


def test_broad_non_event_page_type_keeps_event_detection() -> None:
    config = SiteConfig.model_validate(
        {"page_types": [{"pattern": "^/", "schema_type": "Organization"}]}
    )
    findings = sd12(f"{ORIGIN}/events/ridge-trail", config=config)
    assert [f.severity for f in findings] == [Severity.medium]


@pytest.mark.parametrize("declared", ["Place", "LocalBusiness"])
def test_online_business_is_not_a_place(declared: str) -> None:
    from pss_seo_inspector.rules.events import type_matches

    assert not type_matches(declared, ["OnlineBusiness"])


# -- fifth review (34e764f) ---------------------------------------------------


def test_series_entry_after_broad_entry_still_wins() -> None:
    config = SiteConfig.model_validate(
        {
            "page_types": [
                {"pattern": "^/", "schema_type": "Organization"},
                {"pattern": "^/events/wst$", "schema_type": "EventSeries"},
            ]
        }
    )
    head = ld({"@type": "EventSeries", "name": "WST"})
    assert sd12(f"{ORIGIN}/events/wst", head=head, config=config) == []


def test_specific_article_entry_stops_event_path_detection() -> None:
    config = SiteConfig.model_validate(
        {"page_types": [{"pattern": "^/events/[^/]+$", "schema_type": "Article"}]}
    )
    head = ld({"@type": "BlogPosting", "headline": "Race report"})
    assert sd12(f"{ORIGIN}/events/race-report-2025", head=head, config=config) == []


def test_online_store_is_not_a_store() -> None:
    from pss_seo_inspector.rules.events import type_matches

    assert not type_matches("Store", ["OnlineStore"])
    assert type_matches("Store", ["BikeStore"])


def test_sd13_checks_every_matching_entry() -> None:
    config = SiteConfig.model_validate(
        {
            "page_types": [
                {"pattern": "^/", "schema_type": "Organization"},
                {"pattern": "^/series/", "schema_type": "EventSeries"},
            ]
        }
    )
    url = f"{ORIGIN}/series/wst"
    head = ld({"@type": "Organization", "name": "Ridge Club"})
    pages = [good_pages()[0], page(url, html(url=url, head_extra=head))]
    result = run_audit(good_crawl(pages=pages), config, ["SD-13"])
    assert any(
        "No EventSeries JSON-LD" in f.evidence and f.url == url for f in result.findings
    )


# -- sixth review (313dfc4) ---------------------------------------------------


def test_locale_wide_organization_entry_keeps_event_detection() -> None:
    config = SiteConfig.model_validate(
        {"page_types": [{"pattern": "^/(sr|en)/", "schema_type": "Organization"}]}
    )
    findings = sd12(f"{ORIGIN}/sr/events/ridge-trail", config=config)
    assert [f.severity for f in findings] == [Severity.medium]


def test_sd13_reports_a_missing_type_once() -> None:
    config = SiteConfig.model_validate(
        {
            "page_types": [
                {"pattern": "^/", "schema_type": "Organization"},
                {"pattern": "^/series/", "schema_type": "Organization"},
            ]
        }
    )
    url = f"{ORIGIN}/series/wst"
    pages = [good_pages()[0], page(url, html(url=url))]
    result = run_audit(good_crawl(pages=pages), config, ["SD-13"])
    assert len([f for f in result.findings if f.url == url]) == 1


# -- seventh review (0cb07fe) -------------------------------------------------


@pytest.mark.parametrize(
    ("pattern", "schema_type", "url"),
    [
        ("^/sr/events/[^/]+$", "CollectionPage", "/sr/events/zlatibor"),
        ("^/sr/events/[^/]+$", "Place", "/sr/events/venue"),
        ("^/sr/events/race-recap$", "OpinionNewsArticle", "/sr/events/race-recap"),
    ],
)
def test_declared_non_event_type_stops_event_detection(
    pattern: str, schema_type: str, url: str
) -> None:
    config = SiteConfig.model_validate(
        {"page_types": [{"pattern": pattern, "schema_type": schema_type}]}
    )
    assert sd12(f"{ORIGIN}{url}", config=config) == []


# -- eighth review (b4e92f7) --------------------------------------------------


@pytest.mark.parametrize(
    "schema_type",
    [
        "BreadcrumbList",
        "ImageObject",
        "SiteNavigationElement",
        "PerformingGroup",
        "Airline",
        "SportsClub",
        "ExerciseGym",
        "LocalBusiness",
        "Store",
    ],
)
def test_site_wide_markup_types_keep_event_detection(schema_type: str) -> None:
    config = SiteConfig.model_validate(
        {"page_types": [{"pattern": ".*", "schema_type": schema_type}]}
    )
    findings = sd12(EVENT_URL, config=config)
    assert [f.severity for f in findings] == [Severity.medium]
