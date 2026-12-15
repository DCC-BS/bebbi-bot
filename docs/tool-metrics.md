# Tool metrics (`kdkp_metrics`)

Tools running inside Open WebUI report duration, slot wait and outcome through the OpenTelemetry API. Open WebUI
(`ENABLE_OTEL=True` and `ENABLE_OTEL_METRICS=True`) installs one global MeterProvider that pushes over OTLP to the
collector, which serves Prometheus under the prefix `openwebui_`; instruments created by a tool use that provider, so
there is no extra exporter, port or dependency. With the metrics off the helper does nothing (about 1.4 us per call;
11 us with them on). It is a module of its own (`image/site-packages/kdkp_metrics.py`) so that
importing it does not load python-docx, python-pptx and lxml.

| Prometheus name | Labels |
|---|---|
| `openwebui_kdkp_tool_calls_total` | `tool`, `outcome` (`ok`, `refused_limit`, `busy`, `error`, `cancelled`) |
| `openwebui_kdkp_tool_duration_milliseconds_{bucket,sum,count}` | `tool` |
| `openwebui_kdkp_tool_slot_wait_milliseconds_{bucket,sum,count}` | `tool` |
| `openwebui_kdkp_waf_blocks_total` | none. Requests the Airlock WAF blocked ([waf-reports.md](waf-reports.md)); `count_event`, not a tool call |

Never add a user, file or chat id as a label. The pattern for a tool (tested in `tests/image/test_tool_metrics.py`, `TOOL_SOURCE`):

```python
try:  # the seeder may ship a tool before the image has the helper
    from kdkp_metrics import tool_call
except ImportError:
    ...  # no-op fallback: copy it from TOOL_SOURCE in tests/image/test_tool_metrics.py

async def edit_docx(self, ...):
    with tool_call("edit_docx") as call:                  # wrap the body
        try:
            async with call.slot(_PARSE_SLOTS, 30):       # was `async with _PARSE_SLOTS:`; at most 30 s, then "busy"
                ...
                call.outcome = "refused_limit"            # where a cap refuses the input
        except TimeoutError:  # the slot wait sets "busy" itself; any other timeout is an error
            if call.outcome != "busy":
                call.outcome = "error"
            return "all slots are taken, try again" if call.outcome == "busy" else "timed out"
        except RenderError as e:
            call.outcome = "busy" if isinstance(e, RenderBusy) else "error"
            return str(e)
        except Exception as e:
            call.outcome = "error"
            return f"failed: {e}"
```

- Tools catch exceptions and return text, so **every `except ...: return "..."` branch must set `call.outcome = "error"`**
  (or `refused_limit`, `busy`); only an exception that leaves the block counts as `error` by itself. Without this the
  error-rate alert can never fire.
- LibreOffice's "busy with other documents" `RenderError` is `busy`: raise it as a subclass (`RenderBusy`) so the tool does not
  match on the message.
- `slot()` has no unbounded form: it always takes a timeout.

Per-pod series need `service.instance.id` in the resource (`OTEL_RESOURCE_ATTRIBUTES=service.instance.id=$(POD_NAME)`, set in
the deployment values); without it, pods share one series set at the collector.
