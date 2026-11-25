#!/usr/bin/env python3
"""Fill a SQL template's <% key %> placeholders from a values file (JSON, no secrets).

Usage: render.py <values.json> <template.sql> [--scope=created|all]   -> filled SQL on stdout
       (--scope only matters for cleanup templates; default created)
       render.py --self-test
Values are validated so a template can't be turned into other SQL: identifiers must be
plain or dotted Snowflake names, *_list values are lists of names, text values may not
contain quotes, semicolons or $$. Unknown or missing keys stop with an error.
"""
import pathlib, json, re, sys

IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_$]*(\.[A-Za-z_][A-Za-z0-9_$]*){0,2}$')
LOGIN = re.compile(r'^[A-Za-z0-9_.@+-]+$')          # Snowflake user names (often emails)
WS_ID = re.compile(r'^workspace_[0-9a-z]{26}$')
TEXT_BAD = re.compile(r"['\";]|\$\$")
PROSE_BAD = re.compile(r"\$\$|<%|%>|[\r\n\\]")   # *_prose sits only inside the $$ agent spec: quotes are fine there
SECRET_KEYS = re.compile(r'secret|password|token|private', re.I)

def check(key, value):
    if SECRET_KEYS.search(key):
        sys.exit(f"refused: '{key}' looks like a secret; secrets never go in the values file")
    if key.endswith('_list'):
        if not (isinstance(value, list) and value and all(isinstance(v, str) and IDENT.match(v) for v in value)):
            sys.exit(f"bad value for {key}: a non-empty list of Snowflake names")
        return ", ".join("'" + v.upper() + "'" for v in value)
    if not isinstance(value, str) or not value:
        sys.exit(f"bad value for {key}: a non-empty string")
    if key.endswith('_user'):
        ok = LOGIN.match(value); return '"' + value + '"' if ok else sys.exit(f"bad user name for {key}")
    if key.endswith('_workspace_id'):
        return value if WS_ID.match(value) else sys.exit(f"bad workspace id for {key}")
    if key.endswith('_prose'):
        return value if not PROSE_BAD.search(value) else sys.exit(f"{key} may not contain $$, <% %>, a backslash or a line break")
    if key.endswith('_text'):
        return value if not TEXT_BAD.search(value) else sys.exit(f"{key} may not contain quotes, semicolons or $$")
    if key.endswith('_seconds'):
        return value if value.isdigit() and int(value) >= 3600 else sys.exit(f"{key}: whole seconds, at least 3600")
    return value.upper() if IDENT.match(value) else sys.exit(f"bad Snowflake name for {key}: {value!r}")

REUSABLE = {"agent_database", "builder_role", "user_role", "integration", "agent_schema",
            "mcp_server", "run_readonly_sql", "agent", "workspace", "trident_agent", "oauth_client"}
BLOCK = re.compile(r'-- <%(new|drop|ifreused) ([a-z_]+)%>\n((?:(?!-- <%(?:new|drop|ifreused) ).)*?)-- <%end%>\n?', re.S)

def blocks(values, template, scope="created"):
    """Reuse: `"reuse": [...]` in the values file lists objects that existed before the setup.
    new KEY: created only when KEY is not reused. drop KEY: dropped only when KEY is not reused.
    ifreused KEY: kept only when KEY is reused. Innermost blocks first, so they nest.
    Cleanup scope: "created" (default) leaves existing objects out of the script entirely;
    "all" drops existing objects too (ifreused blocks then vanish: the whole object goes)."""
    reuse, keep = values.get("reuse", []), values.get("keep", [])   # keep: chosen at cleanup, never dropped
    for name, lst in (("reuse", reuse), ("keep", keep)):
        if not isinstance(lst, list) or any(r not in REUSABLE for r in lst):
            sys.exit(name + ": a list of " + ", ".join(sorted(REUSABLE)))
    def one(m):
        kind, key, body = m.groups(); used = key in reuse
        if kind == "new":
            return f"-- reused, not created: {key}\n" if used else body
        if kind == "drop":
            return "" if key in keep else (body if (scope == "all" or not used) else "")
        return body if (used and scope != "all") else ""
    while BLOCK.search(template):
        template = BLOCK.sub(one, template)
    return template

INCLUDE = re.compile(r'<%include ([A-Za-z0-9_-]+\.(?:yaml|sql))%>\n')

def include(template, folder):
    """`<%include name%>` on its own line: that file from the same templates folder (no paths)."""
    return INCLUDE.sub(lambda m: (folder / m.group(1)).read_text(), template)

def render(values, template, scope="created"):
    if scope not in ("created", "all"):
        sys.exit("scope: created | all")
    template = blocks(values, template, scope)
    keys = set(re.findall(r'<%\s*([a-z0-9_]+)\s*%>', template))
    missing = sorted(keys - set(values))
    if missing:
        sys.exit("missing values: " + ", ".join(missing))
    out = template
    for k in keys:
        out = re.sub(r'<%\s*' + k + r'\s*%>', lambda m, v=check(k, values[k]): v, out)
    return out

def self_test():
    t = "CREATE ROLE <% builder_role %>; GRANT ROLE <% builder_role %> TO USER <% admin_user %>; -- <% scope_text %> IN (<% history_databases_list %>)"
    v = {"builder_role": "team_agent_builder", "admin_user": "jane.doe@example.com", "scope_text": "tenants and setups", "history_databases_list": ["landing", "ops"]}
    assert render(v, t) == "CREATE ROLE TEAM_AGENT_BUILDER; GRANT ROLE TEAM_AGENT_BUILDER TO USER \"jane.doe@example.com\"; -- tenants and setups IN ('LANDING', 'OPS')"
    assert render({"intro_prose": "It's the \"IE\" agent; ask away."}, "<% intro_prose %>") == "It's the \"IE\" agent; ask away."
    for bad in ({"builder_role": "X; DROP DATABASE Y"}, {"scope_text": "it's"}, {"client_secret": "x"}):
        try:
            render({**v, **bad}, t + " <% client_secret %>" if "client_secret" in bad else t); raise AssertionError(bad)
        except SystemExit:
            pass
    t2 = "-- <%new agent%>\nCREATE AGENT X;\n-- <%end%>\n-- <%drop agent_database%>\nDROP DATABASE D;\n-- <%end%>\n-- <%ifreused agent_database%>\n-- <%drop agent_schema%>\nDROP SCHEMA S;\n-- <%end%>\n-- <%end%>\n"
    assert render({}, t2) == "CREATE AGENT X;\nDROP DATABASE D;\n"
    r = render({"reuse": ["agent", "agent_database"]}, t2)
    assert "CREATE AGENT" not in r and "DROP DATABASE" not in r and "DROP SCHEMA S;" in r and "reused, not created: agent" in r
    a = render({"reuse": ["agent", "agent_database"]}, t2, "all")
    assert "DROP DATABASE D;" in a and "DROP SCHEMA S;" not in a
    assert "DROP DATABASE" not in render({"keep": ["agent_database"]}, t2, "all")
    try:
        render({"reuse": ["warehouse"]}, t2); raise AssertionError("bad reuse accepted")
    except SystemExit:
        pass
    print("self-test ok")

if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    elif len(sys.argv) in (3, 4) and (len(sys.argv) == 3 or sys.argv[3].startswith("--scope=")):
        scope = sys.argv[3].split("=", 1)[1] if len(sys.argv) == 4 else "created"
        tpl = pathlib.Path(sys.argv[2])
        sys.stdout.write(render(json.load(open(sys.argv[1])), include(tpl.read_text(), tpl.parent), scope))
    else:
        sys.exit(__doc__)
