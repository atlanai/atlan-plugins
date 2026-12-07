"""Where a Cortex-on-Trident setup stands: what exists in Snowflake now, merged with the progress file.

  python3 -I status.py check --values V [--connection C]   read-only check + table; updates the progress file
  python3 -I status.py mark  --values V STEP STATUS [--by WHO] [--note TEXT]   steps nobody can observe
  python3 -I status.py selftest

STATUS for mark: done | skipped | failed | todo. The progress file `cortex-trident-progress.json` sits next to
the values file: per step its status, who, when, evidence. Names only, never secrets. What Snowflake shows wins
over the file: a step marked done whose object is gone is reported as "missing now".
Connection: the builder's by default (`builder_connection`); objects it cannot see are reported as "not visible
to this role" (the admin can run the same check with their connection).
"""
import argparse, datetime, json, os, pathlib, subprocess, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from render import check as checked   # same validation as the templates

# step, who, title, how it is checked: ("sf", key) Snowflake, ("file", key) local, ("ask", why) progress only,
# ("decision", key) from the person's choice in the values file
STEPS = [
    ("S1.1", "Snowflake admin", "Check the account", ("ask", "read-only, leaves nothing to see")),
    ("S1.2", "Snowflake admin", "Database for the agent", ("sf", "db")),
    ("S1.3", "Snowflake admin", "Agent builder role", ("sf", "builder_role")),
    ("S1.3o", "Snowflake admin", "Optional: builder reads trace content", ("sf", "trace_content")),
    ("S1.4", "Snowflake admin", "Agent user role", ("sf", "user_role")),
    ("S1.6", "Trident admin or builder", "Fallback: OAuth client", ("ask", "only if the integration can't register itself")),
    ("S2.1", "Snowflake admin", "API integration", ("sf", "integration")),
    ("S2.2", "Agent builder or Trident admin", "Workspace", ("ask", "checked in Trident with the Atlan Trident plugin")),
    ("S3.1", "Agent builder", "Schema and MCP server", ("sf", "mcp")),
    ("S3.2", "Agent builder", "Read-only SQL tool", ("sf", "proc")),
    ("S3.3", "Agent builder", "Instructions and agent", ("sf", "agent")),
    ("S3.4", "Agent builder", "Grants to the agent user role", ("sf", "agent_grant")),
    ("S3.5", "Agent builder", "Agent registered in Trident + key", ("file", "agent_key")),
    ("S4.1", "Agent builder", "Builder's Trident sign-in", ("ask", "per person; Snowflake doesn't show it")),
    ("S4.2", "Agent builder", "Connection and SQL check", ("ask", "a run, not an object")),
    ("S4.3", "Agent builder", "Traces sent to Trident", ("file", "traces_sent")),
    ("S4.3o", "Agent builder and Snowflake admin", "Optional: automatic trace sending", ("decision", "trace_sending_text")),
]
UNREDACTED = "READ UNREDACTED AI OBSERVABILITY EVENTS TABLE"
REUSE_KEY = {"S1.2": "agent_database", "S1.3": "builder_role", "S1.4": "user_role",
             "S2.1": "integration", "S3.1": "mcp_server", "S3.2": "run_readonly_sql", "S3.3": "agent"}


def load(values_path):
    p = pathlib.Path(values_path).resolve()
    raw = json.loads(p.read_text())
    v = {k: checked(k, raw[k]) for k in ("agent_database", "agent_schema", "builder_role", "user_role",
                                          "integration", "mcp_server", "agent") if k in raw}
    missing = [k for k in ("agent_database", "agent_schema", "builder_role", "user_role", "integration",
                           "mcp_server", "agent") if k not in v]
    if missing:
        sys.exit("values file lacks: " + ", ".join(missing))
    v["_raw"], v["_path"], v["_progress"] = raw, p, p.parent / "cortex-trident-progress.json"
    return v


def sql_for(v):
    """One Snowflake Scripting block; each check in its own exception handler, -1 = not visible / failed."""
    db, sch = v["agent_database"], v["agent_schema"]
    sch_name = sch.split(".")[-1]
    checks = [
        ("db", f"SHOW DATABASES LIKE '{db}'", "1=1"),
        ("builder_role", f"SHOW ROLES LIKE '{v['builder_role']}'", "1=1"),
        ("user_role", f"SHOW ROLES LIKE '{v['user_role']}'", "1=1"),
        ("trace_content", f"SHOW GRANTS TO ROLE {v['builder_role']}", f"\"privilege\" = '{UNREDACTED}'"),
        ("integration", f"SHOW API INTEGRATIONS LIKE '{v['integration']}'", "1=1"),
        ("schema", f"SHOW SCHEMAS LIKE '{sch_name}' IN DATABASE {db}", "1=1"),
        ("mcp", f"SHOW EXTERNAL MCP SERVERS LIKE '{v['mcp_server']}' IN SCHEMA {sch}", "1=1"),
        ("proc", f"SHOW PROCEDURES LIKE 'RUN_READONLY_SQL' IN SCHEMA {sch}", "1=1"),
        ("agent", f"SHOW AGENTS LIKE '{v['agent']}' IN SCHEMA {sch}", "1=1"),
        ("builder_int", f"SHOW GRANTS TO ROLE {v['builder_role']}",
         f"\"privilege\" = 'USAGE' AND \"granted_on\" = 'INTEGRATION' AND \"name\" = '{v['integration']}'"),
        ("user_int", f"SHOW GRANTS TO ROLE {v['user_role']}",
         f"\"privilege\" = 'USAGE' AND \"granted_on\" = 'INTEGRATION' AND \"name\" = '{v['integration']}'"),
        ("builder_schema", f"SHOW GRANTS TO ROLE {v['builder_role']}",
         f"\"privilege\" = 'CREATE SCHEMA' AND \"granted_on\" = 'DATABASE' AND \"name\" = '{db}'"),
        ("agent_grant", f"SHOW GRANTS TO ROLE {v['user_role']}",
         f"\"privilege\" = 'USAGE' AND \"granted_on\" = 'CORTEX_AGENT' AND \"name\" ILIKE '%{v['agent']}'"),
    ]
    owners = {"db", "mcp", "agent"}   # SHOW PROCEDURES has no owner column
    body = []
    for key, show, where in checks:
        own = (f" SELECT MAX(\"owner\") INTO :o FROM TABLE(RESULT_SCAN(:q));"
               f" r := OBJECT_INSERT(r, '{key}_owner', o, TRUE);") if key in owners else ""
        body.append(f"  BEGIN {show}; q := LAST_QUERY_ID(); SELECT COUNT(*) INTO :n FROM TABLE(RESULT_SCAN(:q)) WHERE {where};"
                    f" r := OBJECT_INSERT(r, '{key}', n, TRUE);{own}"
                    f" EXCEPTION WHEN OTHER THEN r := OBJECT_INSERT(r, '{key}', -1, TRUE); END;")
    return ("USE SECONDARY ROLES NONE;\nEXECUTE IMMEDIATE $$\nDECLARE r OBJECT DEFAULT OBJECT_CONSTRUCT(); n INTEGER; o VARCHAR; q VARCHAR;\n"
            "BEGIN\n  r := OBJECT_INSERT(r, 'role', CURRENT_ROLE());\n" + "\n".join(body) + "\n  RETURN r;\nEND;\n$$;")


def observe(v, connection):
    with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False) as f:
        f.write(sql_for(v))
    out = subprocess.run(["snow", "sql", "-c", connection, "-f", f.name, "--format", "json"], capture_output=True, text=True)
    os.unlink(f.name)
    if out.returncode:
        sys.exit("snow sql failed: " + out.stderr[-400:])
    row = json.loads(out.stdout)[-1][0]
    return json.loads(next(iter(row.values())))


def local_facts(v):
    raw = v["_raw"]; facts = {}
    kp = raw.get("agent_key_path")
    facts["agent_key"] = 1 if kp and pathlib.Path(kp).expanduser().exists() else 0   # exists only; never opened
    sent = v["_path"].parent / "cortex-traces" / "sent.json"
    facts["traces_sent"] = len(json.loads(sent.read_text())) if sent.exists() else 0
    facts["trace_sending_text"] = raw.get("trace_sending_text")   # "by hand" or "automatic", chosen at S4.3
    return facts


def merge(progress, obs, facts, builder_role, today, reuse=()):
    """-> rows (step, who, title, state, detail) and the updated progress."""
    steps = progress.setdefault("steps", {}); rows = []
    obs = dict(obs)   # a missing parent means its children are missing too, not "not visible"
    if obs.get("db") == 0:
        for k in ("schema", "mcp", "proc", "agent", "agent_grant", "builder_schema"):
            obs[k] = 0
    if obs.get("schema") == 0:
        for k in ("mcp", "proc", "agent", "agent_grant"):
            obs[k] = 0
    if obs.get("user_role") == 0:
        obs["agent_grant"] = obs["user_int"] = 0
    if obs.get("builder_role") == 0:
        obs["trace_content"] = obs["builder_int"] = 0
    for sid, who, title, (kind, key) in STEPS:
        rec = steps.get(sid, {}); was = rec.get("status")
        if kind == "ask":
            state = was or ("skipped" if sid == "S1.6" else "unknown")   # S1.6: the integration registers itself
            detail = rec.get("note") or ("not needed: dynamic client registration" if state == "skipped" and not was else f"mark it ({key})")
        elif kind == "decision":   # S4.3o follows the S4.3 choice; by hand can still be automated later
            choice = facts.get(key)
            if was == "done":
                state, detail = "done", rec.get("note") or "automatic sending set up"
            elif choice == "by hand":
                state, detail = "skipped", "by hand chosen at S4.3; set up automatic sending later if wanted"
            elif choice == "automatic":
                state, detail = "todo", "automatic chosen at S4.3: network rule, secret and integration (admin), procedure and task (builder)"
            else:
                state, detail = "unknown", "choose at S4.3: by hand or automatic"
        elif kind == "file":
            n = facts.get(key, 0)
            state = "done" if n > 0 else ("missing now" if was in ("done", "missing") else "todo")
            detail = {"agent_key": "key file present (Trident entry: check with the Atlan Trident plugin)" if n else "no key file",
                      "traces_sent": f"{n} run(s) sent"}[key]
        else:
            n = obs.get(key, -1)
            if key == "mcp" and obs.get("schema", -1) == 0:
                n = 0
            if n == -1:
                state, detail = (was or "unknown"), f"not visible to {obs.get('role', 'this role')}"
            elif n > 0:
                state = "done"; owner = obs.get(f"{key}_owner")
                detail = "exists" + (f", owner {owner}" if owner else "") + ("" if not owner or key == "db" or owner == builder_role
                                                                             else f" (expected {builder_role})")
            else:
                state = "missing now" if was in ("done", "missing") else ("skipped" if was == "skipped" else "todo")
                detail = "not found"
        if sid == "S2.1" and state == "done":   # reused integrations must reach both roles
            gaps = [r for r, k in (("builder", "builder_int"), ("agent user", "user_int")) if obs.get(k) == 0]
            if gaps:
                state, detail = "needs grant", "no USAGE for the " + " and ".join(gaps) + " role"
        if sid == "S1.2" and state == "done" and obs.get("builder_schema") == 0 and obs.get("schema") == 0:
            state, detail = "needs grant", "builder role can't create its schema (CREATE SCHEMA on the database)"
        origin = "reused" if REUSE_KEY.get(sid) in reuse else ("created" if kind == "sf" else None)
        if origin and state not in ("todo", "unknown"):
            detail += f" [{origin}]"
        if state in ("done", "missing now") and kind != "ask":
            steps[sid] = {**rec, "status": "done" if state == "done" else "missing",
                          "checked": today, "evidence": detail, "origin": origin}
        rows.append((sid, who, title, state, detail))
    return rows, progress


def objects(v, obs):
    """Every object the setup touches: name, step, created or existing, present now. Cleanup reads this."""
    raw = v["_raw"]; reuse = raw.get("reuse", [])
    rows = [("agent_database", "S1.2", v["agent_database"], "db"), ("builder_role", "S1.3", v["builder_role"], "builder_role"),
            ("user_role", "S1.4", v["user_role"], "user_role"),
            ("integration", "S2.1", v["integration"], "integration"), ("agent_schema", "S3.1", v["agent_schema"], "schema"),
            ("mcp_server", "S3.1", v["agent_schema"] + "." + v["mcp_server"], "mcp"),
            ("run_readonly_sql", "S3.2", v["agent_schema"] + ".RUN_READONLY_SQL", "proc"),
            ("agent", "S3.3", v["agent_schema"] + "." + v["agent"], "agent")]
    out = {k: {"name": name, "step": step, "origin": "existing" if k in reuse else "created",
               "present": {1: True, 0: False}.get(min(obs.get(ok, -1), 1), None)} for k, step, name, ok in rows}
    if raw.get("trident_agent_id"):
        out["trident_agent"] = {"name": raw["trident_agent_id"], "step": "S3.5",
                                "origin": "existing" if "trident_agent" in reuse else "created", "present": None}
    out["oauth_client"] = {"name": "OAuth client (only if a fallback Trident API key was made, progress S1.6)", "step": "S1.6",
                           "origin": "existing" if "oauth_client" in reuse else "created", "present": None}
    if raw.get("trident_workspace_id"):
        out["workspace"] = {"name": raw["trident_workspace_id"], "step": "S2.2",
                            "origin": "existing" if "workspace" in reuse else "created", "present": None}
    for k in raw.get("keep", []):
        if k in out:
            out[k]["keep"] = True   # chosen at cleanup: never in the removal steps
    return out


def save(v, progress):
    """Write the progress file with its steps in STEPS order, whatever order they were marked in."""
    order = {s[0]: i for i, s in enumerate(STEPS)}
    steps = progress.get("steps", {})
    progress["steps"] = dict(sorted(steps.items(), key=lambda kv: order.get(kv[0], len(order))))
    v["_progress"].write_text(json.dumps(progress, indent=1))


def cmd_check(a):
    v = load(a.values)
    conn = a.connection or v["_raw"].get("builder_connection")
    if not conn:
        sys.exit("no connection: pass --connection or set builder_connection in the values file")
    obs = observe(v, conn)
    progress = json.loads(v["_progress"].read_text()) if v["_progress"].exists() else {}
    rows, progress = merge(progress, obs, local_facts(v), v["builder_role"], datetime.date.today().isoformat(),
                           v["_raw"].get("reuse", []))
    progress["last_check"] = {"at": datetime.datetime.now().isoformat(timespec="seconds"), "role": obs.get("role")}
    progress["objects"] = objects(v, obs)
    save(v, progress)
    print(f"checked as {obs.get('role')} via connection {conn}")
    for sid, who, title, state, detail in rows:
        print(f"  {sid:6} {state:12} {title:40} {who:34} {detail}")


def cmd_mark(a):
    v = load(a.values)
    if a.status not in ("done", "skipped", "failed", "todo"):
        sys.exit("status: done | skipped | failed | todo")
    if a.step not in [s[0] for s in STEPS]:
        sys.exit("unknown step " + a.step)
    progress = json.loads(v["_progress"].read_text()) if v["_progress"].exists() else {}
    progress.setdefault("steps", {})[a.step] = {"status": a.status, "by": a.by, "at": datetime.date.today().isoformat(),
                                                "note": a.note}
    save(v, progress)
    print(f"{a.step}: {a.status}")


def selftest():
    v = {"agent_database": "D", "agent_schema": "D.S", "builder_role": "B", "user_role": "U", "integration": "I",
         "mcp_server": "M", "agent": "A"}
    s = sql_for(v)
    assert s.count("EXCEPTION WHEN OTHER") == 13 and "SHOW AGENTS LIKE 'A' IN SCHEMA D.S" in s
    obs = {"role": "B", "db": 1, "db_owner": "ACCOUNTADMIN", "builder_role": 1, "user_role": 1,
           "trace_content": 0, "integration": 1, "schema": 1, "mcp": 1, "mcp_owner": "B", "proc": 1, "proc_owner": "B",
           "agent": 0, "agent_grant": 0, "builder_int": 1, "user_int": 0, "builder_schema": 1}
    prog = {"steps": {"S3.3": {"status": "done"}, "S4.2": {"status": "done", "note": "declined politely"}}}
    rows, prog = merge(prog, obs, {"agent_key": 1, "traces_sent": 1}, "B", "2026-01-01")
    st = {r[0]: r[3] for r in rows}
    assert st["S1.2"] == "done" and st["S3.3"] == "missing now" and st["S3.4"] == "todo" and st["S4.2"] == "done"
    assert st["S1.3o"] == "todo" and st["S3.5"] == "done" and st["S1.1"] == "unknown"
    assert prog["steps"]["S3.3"]["status"] == "missing" and st["S2.1"] == "needs grant"
    assert st["S4.3o"] == "unknown" and not {"S2.3", "S4.4", "S4.5"} & set(st)
    pick = lambda c, p={}: {r[0]: r[3] for r in merge(p, obs, {"trace_sending_text": c}, "B", "x")[0]}["S4.3o"]
    assert pick("by hand") == "skipped" and pick("automatic") == "todo"
    assert pick("by hand", {"steps": {"S4.3o": {"status": "done"}}}) == "done"   # automated later
    rows, _ = merge({}, obs, {}, "B", "x", reuse=["agent_database"])
    assert dict((r[0], r[4]) for r in rows)["S1.2"].endswith("[reused]") and prog["steps"]["S1.2"]["origin"] == "created"
    rows, _ = merge({}, {**obs, "mcp_owner": "SOMEONE"}, {}, "B", "x")
    assert "expected B" in dict((r[0], r[4]) for r in rows)["S3.1"]
    try:
        load_vals = {"agent_database": "D; DROP", "agent_schema": "D.S"}; f = pathlib.Path(tempfile.mkstemp(suffix=".json")[1])
        f.write_text(json.dumps(load_vals)); load(f); raise AssertionError("bad value accepted")
    except SystemExit:
        pass
    gone = {"role": "A", "db": 0, "builder_role": 0, "user_role": 0, "integration": 0, "schema": -1,
            "mcp": -1, "proc": -1, "agent": -1, "agent_grant": -1, "trace_content": -1}
    done = {"steps": {k: {"status": "done"} for k in ("S3.1", "S3.2", "S3.3", "S3.4")}}
    st = {r[0]: r[3] for r in merge(done, gone, {}, "B", "x")[0]}
    assert all(st[k] == "missing now" for k in ("S3.1", "S3.2", "S3.3", "S3.4")), st
    assert st["S1.2"] == "todo" and st["S2.1"] == "todo"   # never marked done: nothing to report missing
    again = {r[0]: r[3] for r in merge(done, gone, {}, "B", "x")[0]}   # a second check keeps them missing
    assert again["S3.3"] == "missing now", again
    f = pathlib.Path(tempfile.mkstemp(suffix=".json")[1]); sv = {"_progress": f}
    save(sv, {"steps": {"S2.2": {}, "S1.1": {}, "S1.6": {}}})
    assert list(json.loads(f.read_text())["steps"]) == ["S1.1", "S1.6", "S2.2"]
    print("selftest ok")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("check"); p.add_argument("--values", required=True); p.add_argument("--connection")
    p = sp.add_parser("mark"); p.add_argument("--values", required=True); p.add_argument("step"); p.add_argument("status")
    p.add_argument("--by"); p.add_argument("--note")
    sp.add_parser("selftest")
    a = ap.parse_args()
    {"check": cmd_check, "mark": cmd_mark, "selftest": lambda a: selftest()}[a.cmd](a)
