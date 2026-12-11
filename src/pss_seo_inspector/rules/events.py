"""SD-12..SD-13: Event JSON-LD and site-config page types (non-shop content)."""

from __future__ import annotations

import re
from collections.abc import Iterable

from ..models import Page, Severity
from ..site_config import PageType
from ..urlutil import path_of, snip
from .base import AuditContext, Issue, Manual, Outcome, Rule, unique_pages
from .geo import ARTICLE_TYPES
from .jsonld import Node, PageData, as_list, node_snippet, page_data, present, types_of
from .structured import ORG_SUFFIXES, ORG_TYPES

# schema.org Event subtypes that do not end in "Event".
# EventSeries is not one: Google has no EventSeries rich result, so it is only
# checked when a page_types entry declares it (SD-13, name only).
EVENT_EXTRA_TYPES = {"Festival", "Hackathon"}
# Small explicit subtype tables for page_types matching; other subtypes must be
# declared with their exact type.
LOCAL_BUSINESS_TYPES = {
    "LocalBusiness",
    "Restaurant",
    "CafeOrCoffeeShop",
    "BarOrPub",
    "FoodEstablishment",
    "Store",
    "LodgingBusiness",
    "Hotel",
    "Motel",
    "Hostel",
    "BedAndBreakfast",
    "Resort",
    "Campground",
    "ExerciseGym",
    "AutoRepair",
    "SportsActivityLocation",
    "SportsClub",
    "HealthClub",
    "TravelAgency",
}
ORG_EXTRA_TYPES = {"SportsOrganization", "SportsTeam", "EducationalOrganization"}
PLACE_TYPES = {
    "TouristAttraction",
    "Landform",
    "Mountain",
    "BodyOfWater",
    "CivicStructure",
    "Park",
    "StadiumOrArena",
    "AdministrativeArea",
    "City",
    "Country",
}
EVENT_RECOMMENDED = (
    "description",
    "endDate",
    "eventAttendanceMode",
    "eventStatus",
    "image",
    "offers",
    "organizer",
)
EVENT_STATUSES = {
    "EventScheduled",
    "EventCancelled",
    "EventMovedOnline",
    "EventPostponed",
    "EventRescheduled",
}
ATTENDANCE_MODES = {
    "OfflineEventAttendanceMode",
    "OnlineEventAttendanceMode",
    "MixedEventAttendanceMode",
}
ISO_DATE = re.compile(
    r"^\d{4}-\d{2}-\d{2}"
    r"(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)
# /event/<slug>, /events/<slug> as the last segment (a detail page, not the
# /events listing or its pagination, category, tag, archive and year pages).
EVENT_PATH = re.compile(r"/events?/([^/]+)/?$", re.IGNORECASE)
LISTING_SEGMENTS = {
    "page",
    "category",
    "categories",
    "tag",
    "tags",
    "archive",
    "list",
    "month",
    "week",
    "day",
    "today",
    "upcoming",
    "past",
    "photo",
    "map",
    "feed",
    "calendar",
}
# a number, a year, YYYY-MM or YYYY-MM-DD: pagination and date archives
LISTING_NUMBER_OR_DATE = re.compile(r"^(?:\d+|\d{4}-\d{2}(?:-\d{2})?)$")
MACHINE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
DMY_DATE = re.compile(r"^(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4})")
VISIBLE_DATE = re.compile(
    r"\b(?:(?:19|20)\d{2}-\d{2}-\d{2}|\d{1,2}\.\s?\d{1,2}\.\s?(?:19|20)\d{2}\.?)"
)
DISTANCE = re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:km|mi|miles)\b", re.IGNORECASE)
HEURISTIC_HEAD_CHARS = 400


def is_event_type(type_name: str) -> bool:
    return type_name.endswith("Event") or type_name in EVENT_EXTRA_TYPES


def _is_event(node: object) -> bool:
    return isinstance(node, dict) and any(is_event_type(t) for t in types_of(node))


def _events(data: PageData, *, about: bool = False) -> list[Node]:
    """Top-level Event nodes (incl. @graph and mainEntity); with ``about``, also
    Events a top-level page node names as ``about`` or ``mainEntity``. Events in
    superEvent/subEvent, Organization.event or ItemList items are not taken."""
    found = [n.node for n in data.nodes if n.top and _is_event(n.node)]
    if about:
        for flat in data.nodes:
            if not flat.top or not any(t.endswith("Page") for t in flat.types):
                continue
            for key in ("about", "mainEntity"):
                for value in as_list(flat.node.get(key)):
                    value = data.resolve(value)
                    if _is_event(value) and all(value is not f for f in found):
                        found.append(value)
    return found


def _is_local_business(type_name: str) -> bool:
    if type_name.startswith("Online"):  # OnlineBusiness/OnlineStore have no place
        return False
    return type_name in LOCAL_BUSINESS_TYPES or type_name.endswith(
        ("Business", "Store", "Restaurant")
    )


def _is_subtype(declared: str, type_name: str) -> bool:
    if declared == "Event":
        return is_event_type(type_name)
    if declared == "LocalBusiness":
        return _is_local_business(type_name)
    if declared == "Store":
        return type_name.endswith("Store") and not type_name.startswith("Online")
    if declared == "Organization":
        return (
            type_name in ORG_TYPES
            or type_name.endswith(ORG_SUFFIXES)
            or type_name in ORG_EXTRA_TYPES
            or type_name.endswith("Organization")
            or _is_local_business(type_name)
        )
    if declared == "Article":
        return type_name in ARTICLE_TYPES
    if declared == "Place":
        return type_name in PLACE_TYPES or _is_local_business(type_name)
    return False


def type_matches(declared: str, types: Iterable[str]) -> bool:
    """A node type equals ``declared`` or is a known subtype of it (explicit
    table above; unknown subtypes must be declared exactly)."""
    return any(t == declared or _is_subtype(declared, t) for t in types)


def _iso_day(value: str) -> str:
    """A visible or machine date as YYYY-MM-DD (so formats count once)."""
    value = value.strip()
    match = DMY_DATE.match(value)
    if match:
        day, month, year = match.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"
    return value[:10]


def _short(value: object) -> str:
    """``https://schema.org/EventScheduled`` → ``EventScheduled``; a dict value
    is read from its ``@id`` or ``name``."""
    if isinstance(value, dict):
        value = value.get("@id") or value.get("name") or ""
    return str(value).rstrip("/").rsplit("/", 1)[-1]


def _all_configured(ctx: AuditContext, path: str) -> list[PageType]:
    """Every non-Event site-config page type whose pattern matches ``path``."""
    if ctx.site_config is None:
        return []
    return [
        e
        for e in ctx.site_config.page_types
        if not is_event_type(e.schema_type) and re.search(e.pattern, path)
    ]


NOT_EVENT_PAGE_TYPES = {
    "EventSeries",
    "CollectionPage",
    "ItemList",
    "Recipe",
    "Product",
}


def _not_an_event_page(schema_type: str) -> bool:
    """A declared page type that means "this page is not an event page": a
    series hub, an article, a listing or a place. Other types (Organization,
    BreadcrumbList, WebPage...) can sit on any page and do not stop detection."""
    return (
        schema_type in NOT_EVENT_PAGE_TYPES
        or type_matches("Article", [schema_type])
        or (
            type_matches("Place", [schema_type])
            and not type_matches("Organization", [schema_type])
        )
        or schema_type.endswith("Article")
    )


def _configured(ctx: AuditContext, path: str) -> PageType | None:
    """First site-config Event page type whose pattern matches ``path``."""
    if ctx.site_config is None:
        return None
    for entry in ctx.site_config.page_types:
        if not is_event_type(entry.schema_type):
            continue
        if re.search(entry.pattern, path):
            return entry
    return None


def _content_signal(page: Page, data: PageData) -> str | None:
    """Evidence that the page looks like one event (a heuristic), or None.

    One or two distinct dates and a distance near the top of the main text, not on
    an article. Listing pages show many dates, so they do not match.
    """
    assert page.html is not None
    if data.of_type(*ARTICLE_TYPES) or page.html.og.get("og:type") == "article":
        return None
    text = page.html.main_text or page.html.text
    machine = [d for d in page.html.time_datetimes or [] if MACHINE_DATE.match(d)]
    found = [*VISIBLE_DATE.findall(text), *machine]
    dates = {_iso_day(d) for d in found}
    if not dates or len(dates) > 2:
        return None
    head = text[:HEURISTIC_HEAD_CHARS]
    date = VISIBLE_DATE.search(head)
    distance = DISTANCE.search(head)
    if date is None or distance is None:
        return None
    return f"date '{date.group(0)}' and distance '{distance.group(0)}' in the page text"


def _is_detail_segment(segment: str) -> bool:
    return (
        segment.lower() not in LISTING_SEGMENTS
        and LISTING_NUMBER_OR_DATE.match(segment) is None
    )


def _detect(ctx: AuditContext, page: Page, data: PageData) -> tuple[str, bool] | None:
    """(why the page is an event page, strong signal) or None."""
    path = path_of(page.final_url)
    entry = _configured(ctx, path)
    if entry is not None:
        return f"site config page type '{entry.name or entry.pattern}'", True
    # A page declared as a series hub, article, listing or place wins over the
    # heuristics; types that can sit on any page (Organization...) do not.
    if any(_not_an_event_page(e.schema_type) for e in _all_configured(ctx, path)):
        return None
    match = EVENT_PATH.search(path)
    if match is not None and _is_detail_segment(match.group(1)):
        return f"URL path '{match.group(0)}'", True
    signal = _content_signal(page, data)
    if signal is not None:
        return f"heuristic: {signal}", False
    return None


def _location_problems(event: Node, data: PageData) -> list[str]:
    locations = [data.resolve(v) for v in as_list(event.get("location"))]
    if not locations:
        return ["location"]
    problems: list[str] = []
    for location in locations:
        if isinstance(location, str):
            problems.append("location is text, not a Place with address")
            continue
        if not isinstance(location, dict):
            continue
        if "VirtualLocation" in types_of(location):
            if not present(location.get("url")):
                problems.append("location.url (VirtualLocation)")
            continue
        address = data.resolve(location.get("address"))
        if not present(address):
            problems.append("location.address")
    return problems


def _date_problems(event: Node) -> list[str]:
    problems: list[str] = []
    for key in ("startDate", "endDate"):
        value = event.get(key)
        if present(value) and (
            not isinstance(value, str) or not ISO_DATE.match(value.strip())
        ):
            problems.append(f"{key} '{snip(str(value), 40)}' is not ISO 8601")
    start, end = event.get("startDate"), event.get("endDate")
    if (
        isinstance(start, str)
        and isinstance(end, str)
        and ISO_DATE.match(start.strip())
        and ISO_DATE.match(end.strip())
        and end.strip()[:10] < start.strip()[:10]
    ):
        problems.append(f"endDate {end} is before startDate {start}")
    return problems


def _value_problems(event: Node) -> list[str]:
    problems: list[str] = []
    for key, allowed in (
        ("eventStatus", EVENT_STATUSES),
        ("eventAttendanceMode", ATTENDANCE_MODES),
    ):
        for value in as_list(event.get(key)):
            if present(value) and _short(value) not in allowed:
                problems.append(
                    f"{key} '{snip(str(value), 60)}' is not a schema.org value"
                )
    return problems


def _label(node: Node) -> str:
    name = node.get("name")
    return f"'{name}'" if isinstance(name, str) and name else "(no name)"


# -- SD-12 -------------------------------------------------------------------


def _sd12(ctx: AuditContext) -> Iterable[Outcome]:
    for page in unique_pages(ctx.canonical_pages()):
        data = page_data(page)
        events = _events(data)
        entry = _configured(ctx, path_of(page.final_url))
        detected = None if events else _detect(ctx, page, data)
        if detected is not None:
            # an Event nested in another node (WebPage.about) counts here
            events = _events(data, about=True)
        if not events:
            if detected is not None:
                why, strong = detected
                yield Issue(
                    page.final_url,
                    f"Event page without Event JSON-LD ({why}); "
                    f"{len(data.blocks)} JSON-LD block(s) on the page",
                    severity=Severity.medium if strong else Severity.low,
                )
            continue
        if entry is not None and not any(
            type_matches(entry.schema_type, types_of(e)) for e in events
        ):
            found = sorted({t for e in events for t in types_of(e)})
            yield Issue(
                page.final_url,
                f"Site config expects {entry.schema_type} on a "
                f"'{entry.name or entry.pattern}' page; Event types found: "
                f"{', '.join(found)}",
                severity=Severity.medium,
            )
        for event in events:
            missing = [k for k in ("name", "startDate") if not present(event.get(k))]
            missing += _location_problems(event, data)
            if missing:
                yield Issue(
                    page.final_url,
                    f"Event {_label(event)} missing required {', '.join(missing)}: "
                    f"{node_snippet(event)}",
                )
            invalid = _date_problems(event) + _value_problems(event)
            if invalid:
                yield Issue(
                    page.final_url,
                    f"Event {_label(event)}: {'; '.join(invalid)}",
                    severity=Severity.medium,
                )
            recommended = [k for k in EVENT_RECOMMENDED if not present(event.get(k))]
            if recommended:
                yield Issue(
                    page.final_url,
                    f"Event {_label(event)} missing recommended "
                    f"{', '.join(recommended)}",
                    severity=Severity.low,
                )


# -- SD-13 -------------------------------------------------------------------


def _sd13(ctx: AuditContext) -> Iterable[Outcome]:
    entries = ctx.site_config.page_types if ctx.site_config is not None else []
    if not [e for e in entries if not is_event_type(e.schema_type)]:
        yield Manual(
            "No non-Event page_types in the site config; expected schema types per "
            "page type not checked"
        )
        return
    for page in unique_pages(ctx.canonical_pages()):
        yield from _sd13_page(page, _all_configured(ctx, path_of(page.final_url)))


def _sd13_page(page: Page, entries: list[PageType]) -> Iterable[Outcome]:
    if not entries:
        return
    data = page_data(page)
    seen: set[str] = set()
    for entry in reversed(entries):  # most specific (last listed) first
        if entry.schema_type in seen:
            continue
        seen.add(entry.schema_type)
        found = sorted({t for n in data.nodes if n.top for t in n.types})
        matching = [
            n.node
            for n in data.nodes
            if n.top and type_matches(entry.schema_type, n.types)
        ]
        if matching:
            if entry.schema_type == "EventSeries" and not any(
                present(n.get("name")) for n in matching
            ):
                yield Issue(
                    page.final_url,
                    f"EventSeries on a '{entry.name or entry.pattern}' page has no "
                    f"name: {node_snippet(matching[0])}",
                )
            continue
        yield Issue(
            page.final_url,
            f"No {entry.schema_type} JSON-LD on a '{entry.name or entry.pattern}' "
            f"page; top-level types found: {', '.join(found) or 'none'}",
        )


RULES = [
    Rule(
        id="SD-12",
        category="structured-data",
        severity=Severity.high,
        description="Event pages (site-config page type, /event/ path, or a visible "
        "date + distance heuristic) have Event JSON-LD with name, startDate (ISO "
        "8601) and location with address; recommended fields",
        check=_sd12,
        scope="page",
        fix={
            "generic": "Output one Event (or SportsEvent) node per event page with "
            "name, startDate in ISO 8601 (with time and UTC offset when known), "
            "location as a Place with a PostalAddress, plus description, endDate, "
            "eventStatus, eventAttendanceMode, image, organizer and offers "
            "(Google Event structured data). Render it in the server HTML.",
        },
    ),
    Rule(
        id="SD-13",
        category="structured-data",
        severity=Severity.medium,
        description="Pages matching a site-config page type have JSON-LD of the "
        "declared schema type",
        check=_sd13,
        scope="page",
        fix={
            "generic": "Output JSON-LD of the declared type on every page of that "
            "type, generated from the same data as the visible page; or correct "
            "the page_types entry in the site config.",
        },
    ),
]
