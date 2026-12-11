"""SD-12..SD-13: Event JSON-LD and site-config page types (non-shop content)."""

from __future__ import annotations

import re
from collections.abc import Iterable

from ..models import Page, Severity
from ..site_config import PageType
from ..urlutil import path_of, snip
from .base import AuditContext, Issue, Manual, Outcome, Rule, unique_pages
from .jsonld import Node, PageData, as_list, node_snippet, page_data, present, types_of

# schema.org Event subtypes that do not end in "Event".
EVENT_EXTRA_TYPES = {"Festival", "Hackathon", "EventSeries"}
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
LISTING_SEGMENTS = {"page", "category", "categories", "tag", "tags", "archive"}
YEAR_OR_NUMBER = re.compile(r"^\d+$")
DMY_DATE = re.compile(r"^(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4})")
VISIBLE_DATE = re.compile(
    r"\b(?:(?:19|20)\d{2}-\d{2}-\d{2}|\d{1,2}\.\s?\d{1,2}\.\s?(?:19|20)\d{2}\.?)"
)
DISTANCE = re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:km|mi|miles)\b", re.IGNORECASE)
HEURISTIC_HEAD_CHARS = 400
ARTICLE_TYPES = {"Article", "BlogPosting", "NewsArticle"}


def is_event_type(type_name: str) -> bool:
    return type_name.endswith("Event") or type_name in EVENT_EXTRA_TYPES


def _events(data: PageData, *, nested: bool = False) -> list[Node]:
    """Event nodes: top-level only, or also nested ones (WebPage.about, ...)."""
    return [
        n.node
        for n in data.nodes
        if (n.top or nested) and any(is_event_type(t) for t in n.types)
    ]


def type_matches(declared: str, types: Iterable[str]) -> bool:
    """A node type equals ``declared`` or is a subtype by name (ClothingStore for
    Store, SportsEvent for Event)."""
    for type_name in types:
        if type_name == declared or type_name.endswith(declared):
            return True
        if declared == "Event" and is_event_type(type_name):
            return True
    return False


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


def _configured(ctx: AuditContext, path: str, *, events: bool) -> PageType | None:
    """First site-config page type whose pattern matches ``path``.

    ``events`` True: only Event types (SD-12); False: only other types (SD-13).
    """
    if ctx.site_config is None:
        return None
    for entry in ctx.site_config.page_types:
        if is_event_type(entry.schema_type) != events:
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
    found = [*VISIBLE_DATE.findall(text), *(page.html.time_datetimes or [])]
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
        and YEAR_OR_NUMBER.match(segment) is None
    )


def _detect(ctx: AuditContext, page: Page, data: PageData) -> tuple[str, bool] | None:
    """(why the page is an event page, strong signal) or None."""
    path = path_of(page.final_url)
    entry = _configured(ctx, path, events=True)
    if entry is not None:
        return f"site config page type '{entry.name or entry.pattern}'", True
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
    status = event.get("eventStatus")
    if present(status) and _short(status) not in EVENT_STATUSES:
        problems.append(
            f"eventStatus '{snip(str(status), 60)}' is not a schema.org value"
        )
    mode = event.get("eventAttendanceMode")
    if present(mode) and _short(mode) not in ATTENDANCE_MODES:
        problems.append(
            f"eventAttendanceMode '{snip(str(mode), 60)}' is not a schema.org value"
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
        entry = _configured(ctx, path_of(page.final_url), events=True)
        detected = None if events else _detect(ctx, page, data)
        if detected is not None:
            # an Event nested in another node (WebPage.about) counts here
            events = _events(data, nested=True)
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
        entry = _configured(ctx, path_of(page.final_url), events=False)
        if entry is None:
            continue
        data = page_data(page)
        found = sorted({t for n in data.nodes if n.top for t in n.types})
        if type_matches(entry.schema_type, found):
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
