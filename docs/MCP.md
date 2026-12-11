# MCP setup

pss-seo-inspector exposes six typed MCP tools over stdio. Every tool takes
typed arguments; none of them accepts a shell command or a raw request method.
The only file paths a tool reads are a site config (`audit_site`) and the
saved pages you list in `import_pages`. Unknown arguments are rejected before
any request is made. All examples below are synthetic (`example.test`).

| Tool | Arguments | What it returns |
|---|---|---|
| `crawl_site` | `url`, `max_pages?` (200), `rate?` (2.0) | `crawl_id` (`<domain>/<YYYY-MM-DD>`), URL count, platform, sitemap-only and crawl-only URL lists, bot-protection block count; saves `crawl.json` |
| `audit_site` | `url` **or** `crawl_id`, `rules?`, `site_config?`, `max_pages?`, `rate?` | Runs the rules (offline when given a `crawl_id`), runs PageSpeed Insights, writes the reports, returns the summary and `report_path` |
| `audit_url` | `url`, `rules?` | Quick single-page check with page-scope rules; writes nothing |
| `import_pages` | `site_url`, `paths` (≤200 `.html`/`.har` files), `urls?` (`{file: url}`) | Builds a crawl from pages saved in your own browser, with no network calls; saves it as `<domain>/<YYYY-MM-DD>-import` for `audit_site(crawl_id=...)` |
| `list_rules` | `platform?` | Rule ids, descriptions, severities, scopes, platforms |
| `get_findings` | `crawl_id`, `rule_id?`, `severity?` | Filtered findings from `findings.json` |

`audit_site` requires exactly one of `url` or `crawl_id`. With a `url` it
crawls first; with a `crawl_id` it re-audits a saved crawl without touching the
network for the crawl (PageSpeed Insights still calls Google's API, except
for an imported crawl).

## Importing saved pages

For a site the crawler cannot reach, for example one behind bot protection
(see the README section "Sites behind bot protection"), save the pages in your
own browser and import them. `import_pages` sends no request at all.

Save single pages in Chrome with **Save page as** and the file type
**Webpage, HTML Only**. The page URL is taken from the `urls` argument
(`{"/path/to/file.html": "https://example.test/page"}`) if given, else from
the page's `<link rel="canonical">`, else from `og:url`. A file without any of
these is skipped with a note. A saved `.html` file has no HTTP headers, so
header-based checks (for example `X-Robots-Tag`) see none.

Or record a HAR in Chrome DevTools:

1. Open DevTools, select the **Network** panel, check **Preserve log** (keeps
   requests across page loads).
2. Browse the pages you want audited.
3. Click **Export HAR (sanitized)...** in the action bar of the Network panel.
   The sanitized export leaves out `Cookie`, `Set-Cookie` and `Authorization`
   headers.

From a HAR only `GET` HTML document responses with status 200 on the site's
host are imported, with their headers and final URL. An entry whose body is
not in the file is skipped with a note. Challenge pages are skipped and
counted as blocked.

Limits: at most 200 files, 20 MB per file, `.html`, `.htm` and `.har` only;
symbolic links are refused, and no other file is read. Files on another host
are skipped. The crawl is saved as `<domain>/<YYYY-MM-DD>-import`; run
`audit_site(crawl_id="example.test/2026-10-12-import")` next. Rules that need
the live site (all site-scope rules: 404 test, host variants, sitemap,
robots.txt, internal link status, PageSpeed; and page rules that fetch other
URLs) are listed as "not checked (imported pages only)", never as passed.

## Install

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/beljic/pss-seo-inspector.git
cd pss-seo-inspector
uv sync
uv run pytest            # tests run offline against local fixtures
```

## Start the server

Configure your MCP client to launch the server from the checkout.

Claude Code:

```bash
claude mcp add pss-seo-inspector -- uv --directory /path/to/pss-seo-inspector run pss-seo-inspector
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "pss-seo-inspector": {
      "command": "uv",
      "args": ["--directory", "/path/to/pss-seo-inspector", "run", "pss-seo-inspector"],
      "env": {
        "PSS_SEO_REPORTS_DIR": "/path/to/private/pss-seo-reports",
        "PSS_SEO_SITES_DIR": "/path/to/private/pss-seo-sites",
        "PSS_PAGESPEED_API_KEY": "optional-psi-key"
      }
    }
  }
}
```

The example paths are synthetic. Point `PSS_SEO_REPORTS_DIR` and
`PSS_SEO_SITES_DIR` at directories outside any public repository so crawl data
and private site configs are never published.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `PSS_SEO_REPORTS_DIR` | `reports/` in the checkout | Where `report.md`, `findings.json`, `urls.csv`, `crawl.json` are written |
| `PSS_SEO_SITES_DIR` | `sites/` in the checkout | Where `<domain>.json` site configs are read from |
| `PSS_PAGESPEED_API_KEY` | unset | Optional Google PageSpeed Insights API key; raises the PSI rate limit |

The PSI key is read from the environment only. Do not pass it as a tool
argument and do not commit it.

## Site config (optional)

A site config holds per-site expectations and is read from
`PSS_SEO_SITES_DIR/<domain>.json`, or from any path passed as `site_config`.
All keys are optional. See [`sites/example.test.json`](../sites/example.test.json)
for a complete synthetic example.

```json
{
  "brand": "Acme Optics",
  "brand_wrong_spellings": ["Acme optics"],
  "product_name_pattern": "^[A-Za-z]+ Filter in Frame [0-9]+$",
  "noindex_urls": ["/pages/internal-tool"],
  "known_issues": [
    {"description": "Recheck duplicate product meta descriptions", "rule_ids": ["META-02"]}
  ],
  "pagespeed_urls": ["https://example.test/", "https://example.test/products/sample-filter"],
  "legacy_urls": ["https://old.example.test/page.html"],
  "facts": [
    {"name": "return window", "pattern": "(\\d+)\\s*days?\\s+from\\s+(delivery|purchase)", "expected": "15 delivery"}
  ],
  "page_types": [
    {"name": "event", "pattern": "^/[a-z]{2}/event/", "schema_type": "SportsEvent"},
    {"name": "venue", "pattern": "^/venues/", "schema_type": "Place"}
  ]
}
```

- `brand` / `brand_wrong_spellings` — drive META-01 and CONT-02 brand checks.
- `product_name_pattern` — regex for META-03 product naming.
- `noindex_urls` — URLs expected to be noindex or blocked (IDX-01).
- `known_issues` — descriptions re-verified against the new findings.
- `pagespeed_urls` — the exact URLs to measure with PageSpeed Insights (capped
  at five). When omitted, the audit measures the home page plus up to four
  crawled pages.
- `legacy_urls` — old URLs that should redirect to live pages (IDX-10).
- `facts` — regex facts that must read the same on every page (CONT-01).
- `page_types` — URL path regexes with the JSON-LD type their pages must carry.
  Event types (`Event`, `SportsEvent`, any `*Event`) are checked by SD-12 with
  Google's Event fields, and the page's Event must have the declared type or a
  subtype of it; other types (e.g. `Place`, `Recipe`) by SD-13, which only
  checks that a top-level node of that type exists. `EventSeries` (no Google
  rich result) is only checked when declared here, by SD-13, and only needs a
  `name`. Subtypes are matched from a small fixed table: `*Event` for `Event`;
  common `LocalBusiness` types (`*Business`, `*Store`, `*Restaurant` except
  `OnlineBusiness`/`OnlineStore`, Hotel
  and other lodging, ExerciseGym, ...); Organization (`*Organization`,
  `SportsClub`, ...), Article and Place subtypes (e.g. `BlogPosting`,
  `Mountain`). Any other subtype must be declared with its exact type. Without
  non-Event entries SD-13 is a manual check. SD-13 checks every entry that
  matches a page, once per schema type (the last matching entry is named). SD-12 also detects event pages
  without a config (a path declared in `page_types` as `EventSeries`, an article type
  (`*Article`, `BlogPosting`...), `CollectionPage`, `ItemList`, `Recipe`,
  `Product` or a `Place` type that is not also an Organization (not a business
  or club) is not treated as an event page; any other
  non-Event type, e.g. `Organization` or `BreadcrumbList`, does not stop
  detection): a path ending in `/event/<slug>` or `/events/<slug>`
  (medium), except listing views (`page`, `category`, `tag`, `archive`, `list`,
  `month`, `week`, `day`, `today`, `upcoming`, `past`, `photo`, `map`, `feed`,
  `calendar`) and number or date segments (`2`, `2026`, `2026-05`,
  `2026-05-10`); or one or two distinct visible dates plus a distance
  (`km`/`mi`) near the top of the main text (low, a heuristic). On a detected
  page an Event named by a page node's `about` or `mainEntity` counts; Events in
  `superEvent`/`subEvent`, `Organization.event` or list items do not. Deeper
  paths such as `/event/<slug>/race/<slug>` need a `page_types` entry.

A real site config may contain private brand and business data. Keep it in a
directory outside any public repository (`PSS_SEO_SITES_DIR`); this repo tracks
only the synthetic example and ignores every other `sites/*.json`.

## PageSpeed Insights

`audit_site` measures performance with Google's PageSpeed Insights API (mobile
strategy) and adds PERF-01..07 findings:

| Rule | Metric | Needs improvement | Poor |
|---|---|---|---|
| PERF-01 | Performance score | 50–89 (high) | < 50 (critical) |
| PERF-02 | Largest Contentful Paint | 2500–4000 ms | > 4000 ms |
| PERF-03 | Cumulative Layout Shift | 0.10–0.25 | > 0.25 |
| PERF-04 | Interaction to Next Paint | 200–500 ms | > 500 ms |
| PERF-05 | First Contentful Paint | 1800–3000 ms | > 3000 ms |
| PERF-06 | Total Blocking Time | 200–600 ms | > 600 ms |
| PERF-07 | Time to First Byte | 800–1800 ms | > 1800 ms |

Without `PSS_PAGESPEED_API_KEY`, the public PSI rate limit applies (about 25
requests per day), so the audit measures at most five URLs. A failed PSI call
is logged and skipped; the audit still completes. PageSpeed results and
findings appear in `report.md` under **Performance (PageSpeed Insights)** and
in `findings.json`.

## Reports

`PSS_SEO_REPORTS_DIR/<domain>/<YYYY-MM-DD>/`:

- `report.md` — summary (≤10 lines), findings grouped by rule (most severe
  first) with URLs, evidence and the platform-specific fix, a Performance
  section, passed rules, needs-manual-check, platform-skipped rules, rules not
  checked on imported pages, and known issues re-verified. A bot-protection
  block gets its own summary line.
- `findings.json` — `[{rule_id, severity, url, evidence, fix}]`.
- `urls.csv` — one row per crawled URL with title/meta/canonical/robots stats.
- `crawl.json` — raw crawl data so rules re-run without network access.

A same-day re-run overwrites `<domain>/<date>/`. An import is saved under
`<domain>/<date>-import/`, so it never overwrites a crawl.

## Rules

Severity scale: critical > high > medium > low > info. A rule file in
`src/pss_seo_inspector/rules/` that defines `Rule` objects is picked up
automatically. Regenerate the rule table in the README with:

```bash
uv run python -m pss_seo_inspector.docs
```

## Security boundary

pss-seo-inspector performs read-only requests only. Against the target site it
issues `GET`/`HEAD` and reads `robots.txt`; it never submits forms, logs in,
adds to carts, uploads, or sends any mutating HTTP method. The only external
service it calls is Google's PageSpeed Insights API, with a `GET` for a capped
set of URLs. There is no generic request tool, and unknown tool arguments are
rejected. See [the architecture document](ARCHITECTURE.md) for the diagrams and
the full read-only boundary.
