# Sales Navigator (experimental)

This source checkout adds seven optional MCP tools for a signed-in account with an
active Sales Navigator seat. They use the browser's rendered pages. The first
version has been tested against synthetic pages. Live markup, search URL
handling, composer behaviour and subscription variants still need verification.
LinkedIn [prohibits automated activity](https://www.linkedin.com/help/linkedin/answer/a1341543)
and can restrict accounts.

## Interactive sign-in

If an existing LinkedIn session redirects to Sales Navigator login, use a
dedicated profile so the current session stays intact. Run from the repository
root after any account protection pause ends.

```bash
export USER_DATA_DIR="$HOME/.linkedin-mcp-sales/profile"
export SALES_NAVIGATOR_ENABLED=true
BROWSER_ENGINE=chromium uv run -m linkedin_mcp_server --login
```

Sign in manually, then complete Sales Navigator sign-in in the same tab and
return to Sales home. The login waits for Sales navigation links before saving
the new session. A timeout leaves the previous profile in place. Keep both
exports set when starting the server in this terminal. For Lightpanda, point
`LIGHTPANDA_COOKIE_FILE` at `$HOME/.linkedin-mcp-sales/cookies.json` and restart
the server. A successful Chromium login does not guarantee cookie portability.

## Enable

Start in the repository root. Chromium is the default browser.

```bash
SALES_NAVIGATOR_ENABLED=true uv run -m linkedin_mcp_server --transport streamable-http
```

Connect to `http://127.0.0.1:8000/mcp`. For stdio, set the environment variable
in the MCP client's launch configuration and use `--transport stdio`. The
server runs directly when these tools are enabled, even when daemon sharing
was requested. Restart without the variable to remove the seven tools.

For the [experimental Lightpanda setup](lightpanda.md), export
`SALES_NAVIGATOR_ENABLED=true` before starting the native server or building
the Compose stack. Sales Navigator support on Lightpanda is unverified. The
standard Compose file references a published image. Build this checkout
locally to use unreleased features.

## Read a page, then continue

Call `search_sales_leads` with one search source. For example:

```json
{"keywords":"engineering director","page":1,"max_pages":1}
```

For advanced filters, create the search in Sales Navigator and pass the full
results URL as `search_url` instead of keywords. Use `/sales/search/people`
with `search_sales_leads` and `/sales/search/company` with
`search_sales_accounts`. Treat copied search URLs as private. The server
accepts HTTPS LinkedIn URLs or relative paths. The page in the pasted URL is
used unless you explicitly supply `page`.

- Inspect `sections.search_results` for card text. Each entry in
  `references.search_results` pairs a Sales URL with its ID and card context.
- Use `pagination.next_page` with the same search to continue. Set
  `max_pages` from 1 to 5. Deduplication applies within a call.
- `complete` indicates an observed end. `max_pages` and `time_budget` bound
  the walk. `pagination_unknown` means the next page could not be determined.
  `no_new_ids` stops repeated results. For `incomplete` the continuation may
  point to the same partially read page. Inspect `section_errors` on partial
  results. Stop on a challenge or throttling.
- Pass a returned lead URL to `get_sales_lead` as `lead_url`. A classic
  LinkedIn profile URL is a different identifier.

## Homepage alerts

Call `get_sales_alerts` with, for example:

```json
{"scope":"lead","limit":10,"latest":true}
```

`scope` accepts `all`, `lead` or `account`. Filtering uses the links in each
card. `limit` accepts 1–50. Check `sections.alerts` and `references.alerts`.
When every loaded card has a timestamp, `latest` sorts those cards newest
first and returns `order: newest_loaded`. Otherwise `order: displayed` keeps
LinkedIn's ranking. This is a sample of the homepage, not a complete event log.

## Lead and account activity

Call `get_sales_activity` with a Sales Navigator URL returned by search or
alerts. For example, to read job changes for one lead:

```json
{"entity_url":"/sales/lead/EXAMPLE","activity_type":"job_change","limit":5}
```

For account updates use a `/sales/company/…` URL. The tool reads the activity
region on that page. It does not visit individual posts or the homepage.
If no activity region can be identified, the tool reports a read error.

Both activity tools return `activities` with each event's `type`, rendered
`text`, `timestamp_ms` (Unix milliseconds or null), and Sales Navigator
`references`. Raw text remains in `sections.activity` or `sections.alerts`.
The same `limit` and `latest` options apply to both tools.

Omit `activity_type` for all events or filter before limiting by one of
`job_change`, `promotion`, `post`, `comment`, `company_news`, `hiring`,
`headcount_growth`, `buyer_intent` or `unknown`. Classification uses explicit
event metadata when recognized, then English headings or opening lines.
Unrecognized wording and unsupported languages without metadata return
`unknown`. Check the original text before acting on a classification.

## InMail

`get_inmail_credits` reads a visible Sales Navigator inbox balance. A null
balance means unknown. Keep that distinct from zero.

Call `send_inmail` with the returned Sales lead URL. This example uses a
fictional identifier.

```json
{
  "lead_url": "/sales/lead/EXAMPLE",
  "subject": "Your engineering team",
  "message": "Would you be open to a short conversation?",
  "confirm_send": false
}
```

Preview opens the composer without filling the fields. Review the recipient
and exact text with the user. Only after explicit approval, repeat with
`confirm_send: true`. This can consume a credit. The limits are 200 characters
for a one-line subject and 1,900 for the body. Text-only controls currently
support English locales. A missing recipient link, conflicting identity,
existing draft or unsupported composer prevents submission.

`sent` means the UI confirmed submission. When `retry_safe` is false or a
call was interrupted, check the Sales Navigator inbox before considering any
retry. An unconfirmed attempt may already have sent the message. A stopped
attempt after filling can leave a draft. This tool never retries a click.

## Offline verification

From the repository root with the dev environment and Chromium installed:

```bash
uv run pytest tests/linkedin/test_sales*.py tests/test_tools.py -k sales
```

The browser tests intercept all URLs and use invented profiles and messages.
They should pass without a LinkedIn session. To check a live layout separately,
verify one known results page and its next page against the browser, then a
homepage card, lead ID and InMail preview. Do not submit during discovery.
