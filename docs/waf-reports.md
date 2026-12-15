# Requests the WAF blocked

The Airlock WAF in front of the cluster scans every request and blocks what looks like an attack. A blocked request
never reaches Open WebUI, so none of our logs shows it. Until now we learned about a block when a user complained and
the WAF team looked it up. Two blocks found that way in December 2026:

| Request | Field Airlock named | Why it matched |
|---|---|---|
| `POST /api/v1/chats/{id}/view` | `state.panels.tabs[0].label` | The label of a chat tab is the chat title, free text from the user's first message. |
| `POST /api/v1/files/` | `flowContents.processors[2].properties["Request Content-Type"]` | Airlock parses an uploaded JSON file and checks every value. The file was an Apache NiFi flow. |

The browser is the only place of ours that sees the block. `image/static/loader.js` reports it, `waf_report.py` logs
and counts it, and a Grafana alert rule in the private monitoring repository fires on the counter.

## What Airlock answers

A block is always HTTP 400 with the canton's HTML error page ("Bad Request", "Fehlercode 400"). The page ends with
Airlock's id for the request, which is the key the WAF team looks a block up by:

```
Your request ID was: axk1ZqfnAfsuJkGljRGObwAAANY
```

Open WebUI answers its own 400 with JSON (`{"detail": ...}`), so status 400 with `text/html` on an API call is
Airlock's.

## Browser (`loader.js`)

The script wraps `window.fetch` and looks at the answer of every call to `/api/`, `/ollama/` and `/openai/` on our
own origin. On status 400 with `text/html` it reads a copy of the page and takes the id after
`Your request ID was:`. The page's own call gets the same promise and an unread body.

The report holds the method, the path with UUIDs replaced by `{id}`, and the request id. It never holds a body, a
query string or anything else from the error page. The same method and path is reported at most once in 5 minutes,
and a page load sends at most 20 reports. When the report route answers with an error (hook off, signed out, or the
report itself blocked), the script stops until the next page load.

Not covered:

* Requests that do not come from our page: API keys, the Deep Research service, `<img>` and download links. Airlock's
  own log is the only complete source.
* Repeats. A chat whose title trips a rule is blocked on every save of the tab layout and reported once in 5 minutes.

## Report endpoint (`waf_report.py`)

`POST /api/v1/dcc/waf-report`, on by default, `DCC_ENABLE_WAF_REPORTS=False` removes it. It takes reports from
signed-in users only, checked with Open WebUI's `get_current_user` and `get_verified_user`. The report is untrusted
input:

* body at most 2 KB,
* the path is rebuilt segment by segment. Ids become `{id}`, anything that is not a plain word becomes `{x}`,
* the method comes from a fixed set,
* the request id must be 8 to 64 characters of `A-Z a-z 0-9 @ _ -`. Anything else is logged as `unknown`, so a block
  still shows when Airlock changes its page,
* at most 30 lines per minute and pod. Reports beyond that are counted and logged as one line.

One accepted report is one WARNING line. The user is not logged.

```
[WAFReport] Blocked by the WAF: POST /api/v1/chats/{id}/view (request id axk1ZqfnAfsuJkGljRGObwAAANY)
```

Every accepted report, logged or not, adds one to the Prometheus counter `openwebui_kdkp_waf_blocks_total`
(`count_event` in `kdkp_metrics`, see [tool-metrics.md](tool-metrics.md)). The counter has no labels, so nothing in a
report can add a series. The hook sets it to 0 when it installs: Prometheus' `increase` does not see a series that
starts above 0, and the first block after a restart would be lost. Without `ENABLE_OTEL_METRICS` there is no counter
and the log line is all there is.

Answers: 204 accepted, 400 not a report, 401 not signed in, 413 too large.

## Alert and dashboard

Both are in the private monitoring repository. The alert is on the metric, as our other alerts are (Grafana, Prometheus
rules). A metric cannot carry the request id, so the log line is where it is looked up.

* `OWUIRequestsBlockedByWAF` in `alerts/capacity-alerts-kiw.yaml` (Grafana, Teams) fires when the counter rose in
  the last hour, summed over the pods. It says how many requests, not which. The metric name is `METRIC` in
  `waf_report.py`. Change both together.
* The dashboard **KIW - Bebbi Bot WAF blocks** in OpenSearch Dashboards (`opensearch/generate_dashboards.py`) shows
  the log lines with the request ids. It matches the phrase `Blocked by the WAF` in `log_json.msg`, which is
  `LOG_PREFIX` in `waf_report.py`. Change both together.

## When the alert fires

1. Open **KIW - Bebbi Bot WAF blocks** and send the request ids from the log lines to the WAF team. The Airlock
   entry of each names the rule and the field.
2. Decide with them whether the field gets an exception. For free text that Open WebUI validates itself (chat titles,
   file contents) it usually should.
3. Add the case to the table above.

## Checking after an Open WebUI upgrade

* `app.html` still loads `/static/loader.js` before the app starts. The wrapper must be in place before Open WebUI
  makes its first call.
* The frontend still uploads with `fetch` (`src/lib/apis/files/index.ts`). An `XMLHttpRequest` upload would need its
  own wrapper.
* `get_current_user(request, response, background_tasks, auth_token)` in `utils/auth.py` keeps its parameters. The
  governance API makes the same call.

`tests/image/test_loader_waf_report.py` runs the report part of `loader.js` in Node against a stubbed `fetch` (it is
skipped where Node is missing). It checks what is reported, that the page's call is untouched, the cap per page load
and the switch-off. `tests/image/test_waf_report.py` covers the endpoint. The Node check uses the end of a real
Airlock page.

`tests/e2e/image/waf_report.py` (Playwright, owui-image stack) does it in a real browser as a plain user. No test
stack has an Airlock, so Playwright answers two calls with Airlock's page: the folder list, which the frontend
fetches itself while it loads, and a file upload. It asserts both reports, that the route accepted them (204) and
refuses one without a session (401), that the page's own call still gets Airlock's answer, and the two log lines.
Passed on 0.13.5. Run it after an Open WebUI upgrade.

`.github/workflows/image-e2e.yml` checks that the hook installs in strict mode and that the route answers 401
without a session (without the route, the single-page app answers the path).

After the first deployment compare a day of `[WAFReport]` lines with the WAF team's log: only that shows whether
the real Airlock page matches what the tests assume, and whether Airlock lets the report itself through.
