"""Send Cortex agent runs to Atlan Trident as OTLP traces under the registered agent (guide Setup S4.3, by hand).

  python3 -I traces.py --values V list [--since ISO] [--until ISO]     runs in Snowflake's events, sent or not
  python3 -I traces.py --values V backfill --runs ID[,ID] [--yes]      events -> one trace per run (dry run default)
  python3 -I traces.py --values V response FILE --question Q [--yes]   a saved DATA_AGENT_RUN response -> one trace
  python3 -I traces.py selftest

Values file keys used: agent_schema (DB.SCHEMA), agent, trident_workspace_id, trident_agent_id,
builder_connection (snow CLI connection with the builder role), agent_key_path (file holding the agent's key,
minted by the CLI; read only inside this process, never printed). Sent runs are kept in cortex-traces/sent.json
next to the values file. Standard library only; reads Snowflake through the snow CLI.
"""
import argparse, datetime, hashlib, json, os, pathlib, re, subprocess, sys, tempfile, urllib.error, urllib.request

IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_$]{0,254}$')
A = "snow.ai.observability."
COLS = {"PLAN_MODEL": A + "agent.planning.model", "IN_TOK": A + "agent.planning.token_count.input",
        "CACHE_TOK": A + "agent.planning.token_count.cache_read_input", "OUT_TOK": A + "agent.planning.token_count.output",
        "TOOL_SEL": A + "agent.planning.tool_selection.name", "MCP_TOOL": A + "agent.tool.server_mcp.name",
        "MCP_STATUS": A + "agent.tool.server_mcp.status", "STATUS": A + "agent.status"}   # never user name/id


def load_values(path):
    v = json.loads(pathlib.Path(path).read_text())
    db, _, sch = v.get("agent_schema", "").partition(".")
    ok = (IDENT.match(db or "") and IDENT.match(sch or "") and IDENT.match(v.get("agent", ""))
          and IDENT.match(v.get("builder_connection", "")) and re.match(r'^workspace_[0-9a-z]{26}$', v.get("trident_workspace_id", ""))
          and re.match(r'^agent_[0-9a-z]{26}$', v.get("trident_agent_id", "")) and v.get("agent_key_path"))
    if not ok:
        sys.exit("values: need agent_schema (DB.SCHEMA), agent, builder_connection, trident_workspace_id, "
                 "trident_agent_id, agent_key_path")
    v["_db"], v["_schema"] = db.upper(), sch.upper()
    v["_dir"] = pathlib.Path(path).resolve().parent / "cortex-traces"
    return v


def _ts(s):
    d = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if d.tzinfo is None:   # observability events are TIMESTAMP_NTZ in UTC; never read them as local time
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d.timestamp()


def _attrs(d):
    return [{"key": k, "value": {"stringValue": str(v)}} for k, v in d.items() if v not in (None, "")]


def _payload(spans, service, content):
    res = {"service.name": service}
    if not content:
        res["atlan.consent.store_content"] = "false"
    return {"resourceSpans": [{"resource": {"attributes": _attrs(res)},
                               "scopeSpans": [{"scope": {"name": "analytics-cortex-traces"}, "spans": spans}]}]}


# ---- from Snowflake's observability events (any run) ----
def query_events(v, since=None, until=None, content=False):
    for t in (since, until):
        if t and not re.match(r'^[0-9T:. +Z-]+$', t):
            sys.exit(f"bad time: {t}")
    where = "".join(f" AND timestamp {op} '{t}'::timestamp_ltz" for op, t in ((">=", since), ("<=", until)) if t)
    cols = ", ".join(f'record_attributes:"{k}"::string AS {c}' for c, k in COLS.items())
    if content:   # present only when the role has READ UNREDACTED (verified 2026-11-23 on a Cortex agent's events)
        cols += ", " + ", ".join(f'record_attributes:"{k}"::string AS {c}' for c, k in CONTENT_COLS.items())
    sql = (f"USE SECONDARY ROLES NONE;\nSELECT start_timestamp, timestamp, record:name::string AS name, "
           f"trace:span_id::string AS span_id, record:parent_span_id::string AS parent, {cols}\n"
           f"FROM TABLE(SNOWFLAKE.LOCAL.GET_AI_OBSERVABILITY_EVENTS('{v['_db']}','{v['_schema']}','{v['agent'].upper()}','CORTEX AGENT'))\n"
           f"WHERE record_type = 'SPAN'{where} ORDER BY start_timestamp;")
    with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False) as f:
        f.write(sql)
    out = subprocess.run(["snow", "sql", "-c", v["builder_connection"], "-f", f.name, "--format", "json"],
                         capture_output=True, text=True)
    os.unlink(f.name)
    if out.returncode:
        sys.exit("snow sql failed: " + out.stderr[-400:])
    return json.loads(out.stdout)[-1]


def runs_from(rows):
    """Group spans by root 'Agent' span: runs from one session can share a Snowflake trace id."""
    runs = {r["SPAN_ID"]: {"root": dict(r), "spans": []} for r in rows if not r["PARENT"] and r["NAME"] == "Agent"}
    for r in rows:
        if r["PARENT"] in runs:
            runs[r["PARENT"]]["spans"].append(r)
    for run in runs.values():   # status sits on a child span
        run["root"]["STATUS"] = run["root"].get("STATUS") or next((x["STATUS"] for x in run["spans"] if x.get("STATUS")), None)
    return runs


CONTENT_COLS = {  # span -> where it goes in the trace (field names seen in Snowflake's unredacted events)
    "Q": "ai.observability.record_root.input",           # request info span: the question
    "ANSWER": "ai.observability.record_root.output",     # request info span: the answer
    "TOOL_ARGS": A + "agent.tool.server_mcp.argument.value",  # MCP tool span: arguments (holds the inner tool name)
    "TOOL_RESULT": A + "agent.tool.server_mcp.results",       # MCP tool span: result
    "STEP_ARGS": A + "agent.planning.tool_selection.argument.value",  # planning step: arguments it chose
    "STEP_RESPONSE": A + "agent.planning.response"}      # response step: the answer text
# Not sent even with content: the agent's instructions, tool descriptions/parameters, full message history.


def inner_tool(args):
    """The Trident tool behind the gateway runner (name only). The arguments field is a flattened string,
    not JSON (seen 2026-11-23), so the name is matched, not parsed."""
    m = re.search(r'\b((?:extension|registry)__[a-z0-9_]+)', args or "")
    return m.group(1) if m else None


def otlp_from_events(root_id, run, content=False):
    tid = hashlib.sha256(root_id.encode()).hexdigest()[:32]
    sid = lambda s: hashlib.sha256((root_id + s).encode()).hexdigest()[:16]
    ns = lambda t: str(int(_ts(t) * 1e9))
    r = run["root"]; root = sid("root")
    info = next((x for x in run["spans"] if x.get("Q") or x.get("ANSWER")), {}) if content else {}
    spans = [{"traceId": tid, "spanId": root, "name": "Cortex agent run", "kind": 1, "startTimeUnixNano": ns(r["START_TIMESTAMP"]),
              "endTimeUnixNano": ns(r["TIMESTAMP"]), "attributes": _attrs({"atlan.span.type": "task",
              "snowflake.root_span_id": root_id, "cortex.status": r.get("STATUS"),
              "input.value": info.get("Q"), "output.value": info.get("ANSWER")})}]
    for s in run["spans"]:
        if s["NAME"].startswith("ReasoningAgentStep"):
            name, a = s["NAME"], {"atlan.span.type": "llm", "gen_ai.request.model": s["PLAN_MODEL"],
                                  "gen_ai.provider.name": "snowflake-cortex", "gen_ai.usage.input_tokens": s["IN_TOK"],
                                  "gen_ai.usage.cache_read.input_tokens": s["CACHE_TOK"],
                                  "gen_ai.usage.output_tokens": s["OUT_TOK"], "cortex.tool_selected": s["TOOL_SEL"]}
            if content:
                a.update({"input.value": s.get("STEP_ARGS"), "output.value": s.get("STEP_RESPONSE")})
        elif s["MCP_TOOL"] or s["NAME"].startswith("ServerMCPTool_"):
            name, a = s["MCP_TOOL"] or s["NAME"], {"atlan.span.type": "tool", "tool.status": s["MCP_STATUS"]}
            if content:
                name = inner_tool(s.get("TOOL_ARGS")) or name
                a.update({"input.value": s.get("TOOL_ARGS"), "output.value": (s.get("TOOL_RESULT") or "")[:20000] or None})
        else:
            continue   # bookkeeping spans (request info, memory, suggested queries)
        spans.append({"traceId": tid, "spanId": sid(s["SPAN_ID"]), "parentSpanId": root, "name": name, "kind": 1,
                      "startTimeUnixNano": ns(s["START_TIMESTAMP"]), "endTimeUnixNano": ns(s["TIMESTAMP"]),
                      "attributes": _attrs(a)})
    return tid, _payload(spans, "snowflake-cortex-agent", content=content)


# ---- from a saved DATA_AGENT_RUN response (runs you started) ----
def response_of(path):
    d = json.loads(pathlib.Path(path).read_text())
    if isinstance(d, list):   # snow sql --format json: last statement's first row, column RESP
        d = json.loads(next(iter(d[-1][0].values())) if "RESP" not in d[-1][0] else d[-1][0]["RESP"])
    return d


def otlp_from_response(resp, question, content=True):
    results = {c["tool_result"]["tool_use_id"]: c["tool_result"] for c in resp.get("content", []) if c.get("type") == "tool_result"}
    answer = "\n".join(c["text"] for c in resp.get("content", []) if c.get("type") == "text").strip()
    md = resp.get("metadata", {}); tok = (md.get("usage", {}).get("tokens_consumed") or [{}])[0]
    key = hashlib.sha256(json.dumps(resp, sort_keys=True).encode()).hexdigest()
    tid = key[:32]; sid = lambda s: hashlib.sha256((key + s).encode()).hexdigest()[:16]
    t = str(int(md.get("created_on", 0) * 1e6))   # shortcut: the response has no timings; use the observability events for real ones
    root = sid("root")
    spans = [{"traceId": tid, "spanId": root, "name": "Cortex agent run", "kind": 1, "startTimeUnixNano": t, "endTimeUnixNano": t,
              "attributes": _attrs({"atlan.span.type": "task", "input.value": question if content else None,
                                   "output.value": answer if content else None})},
             {"traceId": tid, "spanId": sid("llm"), "parentSpanId": root, "name": "orchestration", "kind": 1,
              "startTimeUnixNano": t, "endTimeUnixNano": t,
              "attributes": _attrs({"atlan.span.type": "llm", "gen_ai.request.model": md.get("orchestration_model"),
                                    "gen_ai.provider.name": "snowflake-cortex",
                                    "gen_ai.usage.input_tokens": (tok.get("input_tokens") or {}).get("total"),
                                    "gen_ai.usage.cache_read.input_tokens": (tok.get("input_tokens") or {}).get("cache_read"),
                                    "gen_ai.usage.output_tokens": (tok.get("output_tokens") or {}).get("total")})}]
    for i, c in enumerate(x for x in resp.get("content", []) if x.get("type") == "tool_use"):
        tu = c["tool_use"]; inp = tu.get("input", {}); mcp = bool(tu.get("mcp_server_fqn"))
        tr = results.get(tu.get("tool_use_id"), {})
        spans.append({"traceId": tid, "spanId": sid(f"tool{i}"), "parentSpanId": root,
                      "name": (inp.get("name") if mcp else None) or tu.get("name"), "kind": 1,
                      "startTimeUnixNano": t, "endTimeUnixNano": t,
                      "attributes": _attrs({"atlan.span.type": "tool", "step.timing": "approximate",
                                            "tool.status": tr.get("status"),
                                            "input.value": json.dumps(inp.get("arguments", inp) if mcp else inp) if content else None,
                                            "output.value": json.dumps(tr.get("content"))[:20000] if content else None})})
    return "resp:" + key[:16], tid, _payload(spans, "snowflake-cortex-agent", content=content)


# ---- sending ----
def outline(p):
    for s in p["resourceSpans"][0]["scopeSpans"][0]["spans"]:
        a = {x["key"]: x["value"]["stringValue"] for x in s["attributes"]}
        ms = (int(s["endTimeUnixNano"]) - int(s["startTimeUnixNano"])) // 10**6
        has = 'input.value' in a or 'output.value' in a
        print(f"  {s['name'][:44]:44} {a.get('atlan.span.type', ''):5} {ms:>7} ms  content={'yes' if has else 'no'}")


def send(v, items, yes):
    """items: [(run_key, trace_id, payload)]. Dry run unless yes; skips anything already in the sent list."""
    ledger_f = v["_dir"] / "sent.json"; sent = json.loads(ledger_f.read_text()) if ledger_f.exists() else {}
    print(f"to workspace {v['trident_workspace_id']} as agent {v['trident_agent_id']}")
    for run, tid, payload in items:
        if run in sent:
            print(f"{run}: already sent as {sent[run]}"); continue
        print(f"{run} -> trace {tid}"); outline(payload)
        if not yes:
            continue
        key = json.loads(pathlib.Path(v["agent_key_path"]).expanduser().read_text())["api_key"]
        req = urllib.request.Request("https://api.atlan.com/otel/v1/traces", data=json.dumps(payload).encode(), method="POST",
                                     headers={"Authorization": f"Bearer {key}", "X-Atlan-Workspace-Id": v["trident_workspace_id"],
                                              "Content-Type": "application/json", "User-Agent": "analytics-cortex-traces/0.2"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                st, body = r.status, r.read()[:300]
        except urllib.error.HTTPError as e:   # body only, never headers
            st, body = e.code, e.read()[:300]
        print("  status", st, body.decode(errors="replace"))
        if st == 200:
            sent[run] = tid; v["_dir"].mkdir(parents=True, exist_ok=True); ledger_f.write_text(json.dumps(sent, indent=1))
    if not yes:
        print("dry run: nothing sent (add --yes after the person approves)")


def selftest():
    row = lambda n, s, p, t0, t1, **k: {"NAME": n, "SPAN_ID": s, "PARENT": p, "START_TIMESTAMP": t0, "TIMESTAMP": t1,
                                        **{c: k.get(c) for c in COLS}}
    rows = [row("Agent", "r1", None, "2026-01-01T10:00:00Z", "2026-01-01T10:00:20Z"),
            row("AgentV2RequestResponseInfo", "i", "r1", "2026-01-01T10:00:00Z", "2026-01-01T10:00:20Z", STATUS="SUCCESS"),
            row("ReasoningAgentStepPlanning-0", "p", "r1", "2026-01-01T10:00:01Z", "2026-01-01T10:00:05Z", PLAN_MODEL="m", IN_TOK="9"),
            row("ServerMCPTool_x", "t", "r1", "2026-01-01T10:00:05Z", "2026-01-01T10:00:06Z", MCP_TOOL="search", MCP_STATUS="SUCCESS")]
    runs = runs_from(rows); assert list(runs) == ["r1"] and runs["r1"]["root"]["STATUS"] == "SUCCESS"
    tid, p = otlp_from_events("r1", runs["r1"]); sp = p["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert [s["name"] for s in sp] == ["Cortex agent run", "ReasoningAgentStepPlanning-0", "search"]
    assert int(sp[0]["endTimeUnixNano"]) - int(sp[0]["startTimeUnixNano"]) == 20 * 10**9 and tid == otlp_from_events("r1", runs["r1"])[0]
    resp = {"content": [{"type": "tool_use", "tool_use": {"tool_use_id": "u1", "name": "srv", "mcp_server_fqn": "D.S.M",
                                                          "input": {"name": "search_metrics", "arguments": {"query": "q"}}}},
                        {"type": "tool_result", "tool_result": {"tool_use_id": "u1", "status": "success", "content": []}},
                        {"type": "text", "text": "No metric."}], "metadata": {"created_on": 1767261600000, "orchestration_model": "m"}}
    run, tid2, p2 = otlp_from_response(resp, "q?"); names = [s["name"] for s in p2["resourceSpans"][0]["scopeSpans"][0]["spans"]]
    assert names == ["Cortex agent run", "orchestration", "search_metrics"] and run.startswith("resp:")
    assert "user" not in json.dumps(p).lower()
    rows[1]["Q"], rows[1]["ANSWER"] = "how many?", "42"
    rows[3]["TOOL_ARGS"], rows[3]["TOOL_RESULT"] = '"name","extension__metric__search_metrics";"arguments",{"query":"q"}', "[]"
    _, pc = otlp_from_events("r1", runs_from(rows)["r1"], content=True); sc = pc["resourceSpans"][0]["scopeSpans"][0]["spans"]
    av = lambda sp: {x["key"]: x["value"]["stringValue"] for x in sp["attributes"]}
    assert av(sc[0])["input.value"] == "how many?" and av(sc[0])["output.value"] == "42"
    assert sc[2]["name"] == "extension__metric__search_metrics" and "store_content" not in json.dumps(pc)
    assert "input.value" not in json.dumps(otlp_from_events("r1", runs_from(rows)["r1"])[1])
    assert '"input.value"' not in json.dumps(otlp_from_response(resp, "q?", content=False)[2])
    try:
        load_values_dict = {"agent_schema": "D.S; DROP", "agent": "A"}; f = pathlib.Path(tempfile.mkstemp(suffix=".json")[1])
        f.write_text(json.dumps(load_values_dict)); load_values(f); raise AssertionError("bad values accepted")
    except SystemExit:
        pass
    assert _ts("2026-11-24 13:32:54.767") == _ts("2026-11-24T13:32:54.767Z") == _ts("2026-11-24 05:32:54.767-08:00")
    print("selftest ok")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--values"); sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("list"); p.add_argument("--since"); p.add_argument("--until")
    p = sp.add_parser("backfill"); p.add_argument("--runs", required=True); p.add_argument("--yes", action="store_true")
    p.add_argument("--content", action="store_true", help="include questions, answers, SQL, results (needs READ UNREDACTED)")
    p = sp.add_parser("response"); p.add_argument("file"); p.add_argument("--question", required=True); p.add_argument("--yes", action="store_true")
    p.add_argument("--no-content", action="store_true", help="steps, tools, tokens only")
    sp.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest(); sys.exit()
    if not a.values:
        sys.exit("--values is required")
    v = load_values(a.values)
    if a.cmd == "list":
        led = v["_dir"] / "sent.json"; sent = json.loads(led.read_text()) if led.exists() else {}
        for rid, run in runs_from(query_events(v, a.since, a.until)).items():
            r = run["root"]; n = sum(1 for s in run["spans"] if s["MCP_TOOL"])
            print(f"{rid}  {r['START_TIMESTAMP'][:19]} → {r['TIMESTAMP'][11:19]}  status={r.get('STATUS')}  tools={n}  "
                  f"{'SENT ' + sent[rid] if rid in sent else 'not sent'}")
    elif a.cmd == "backfill":
        runs = runs_from(query_events(v, content=a.content))
        items = [(r, *otlp_from_events(r, runs[r], a.content)) for r in a.runs.split(",") if r in runs or print(r, "not found")]
        if a.content and not any(y["key"] in ("input.value", "output.value") for _, _, p in items
                                 for x in p["resourceSpans"][0]["scopeSpans"][0]["spans"] for y in x["attributes"]):
            sys.exit("--content asked, but the events hold no content: the builder role lacks READ UNREDACTED")
        send(v, items, a.yes)
    else:
        send(v, [otlp_from_response(response_of(a.file), a.question, not a.no_content)], a.yes)
