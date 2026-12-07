"""Run a rendered admin script through the admin's snow connection; the fallback OAuth client from a local file.

  python3 -I admin_run.py path  <values>                       print the OAuth client file's path
  python3 -I admin_run.py init  <values>                       create the file (mode 600) if missing
  python3 -I admin_run.py check <values>                       say whether each value is filled in
  python3 -I admin_run.py run   <values> <admin connection> <rendered script>

The file sits next to the agent's key: ~/.atlan/agent-credentials/<trident_workspace_id>/
<integration in lower case>.oauth.env (or `oauth_client_path` in the values file), with the lines
ATLAN_CLIENT_ID=... and ATLAN_CLIENT_SECRET=... filled in by the person. Nothing here prints a value:
the SQL goes to `snow sql --stdin` (never the command line or a file) and both values are masked in
whatever snow prints. A script without the placeholders (admin.sql with its self-registering
integration, a reused integration) needs no file.
"""
import json, os, pathlib, subprocess, sys

ID_PH, SECRET_PH = "'<client id>'", "'<client secret>'"
NAMES = ("ATLAN_CLIENT_ID", "ATLAN_CLIENT_SECRET")


def client_path(values):
    v = json.loads(pathlib.Path(values).read_text())
    p = v.get("oauth_client_path") or f"~/.atlan/agent-credentials/{v['trident_workspace_id']}/{v['integration'].lower()}.oauth.env"
    return pathlib.Path(p).expanduser()


def read_client(path):
    vals = {}
    for line in path.read_text().splitlines():   # last NAME= line wins, read literally, one pair of quotes removed
        name, _, val = line.partition("=")
        if name.strip() in NAMES:
            val = val.strip().rstrip("\r")
            vals[name.strip()] = val[1:-1] if len(val) > 1 and val[0] == val[-1] and val[0] in "'\"" else val
    for n in NAMES:
        val = vals.get(n, "")
        if not val:
            sys.exit(f"{n} is empty in {path}")
        if any(c in val for c in "'\\\n") or "$$" in val:   # would break the statement; an error could echo it
            sys.exit(f"{n} contains a quote, backslash, newline or $$")
    return vals[NAMES[0]], vals[NAMES[1]]


def fill(sql, cid, secret):
    if sql.count(ID_PH) != 1 or sql.count(SECRET_PH) != 1:
        sys.exit("the script must hold each OAuth placeholder exactly once (render admin.sql again)")
    return sql.replace(ID_PH, f"'{cid}'").replace(SECRET_PH, f"'{secret}'")


def mask(text, *secrets):
    for s in secrets:
        text = text.replace(s, "[masked]")
    return text


def main(a):
    if len(a) < 2 or a[0] not in ("path", "init", "check", "run"):
        sys.exit(__doc__)
    path = client_path(a[1])
    if a[0] == "path":
        print(path)
    elif a[0] == "init":
        if path.exists():
            print(f"Already exists, left as it is: {path}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.write(fd, b"ATLAN_CLIENT_ID=\nATLAN_CLIENT_SECRET=\n"); os.close(fd)
            print(f"Created {path} (readable by you only). Fill in both values after the = sign.")
    elif a[0] == "check":
        if not path.exists():
            sys.exit(f"No file at {path}: run init")
        text = path.read_text()
        for n in NAMES:
            filled = any(l.partition("=")[0].strip() == n and l.partition("=")[2].strip() for l in text.splitlines())
            print(f"{n}: {'filled in' if filled else 'empty'}")
    else:
        if len(a) != 4:
            sys.exit("usage: run <values> <admin connection> <rendered admin.sql>")
        sql, secrets = pathlib.Path(a[3]).read_text(), ()
        if ID_PH in sql or SECRET_PH in sql:
            secrets = read_client(path)
            sql = fill(sql, *secrets)
        out = subprocess.run(["snow", "sql", "-c", a[2], "--stdin"], input=sql, capture_output=True, text=True)
        print(mask(out.stdout, *secrets)); print(mask(out.stderr, *secrets), file=sys.stderr)
        sys.exit(out.returncode)


def selftest():
    import tempfile
    d = pathlib.Path(tempfile.mkdtemp())
    (d / "v.json").write_text(json.dumps({"trident_workspace_id": "workspace_x", "integration": "TEAM_INT",
                                           "oauth_client_path": str(d / "c.env")}))
    (d / "c.env").write_text("ATLAN_CLIENT_ID=old\nATLAN_CLIENT_ID='cid'\nATLAN_CLIENT_SECRET=s3cr3t\r\n")
    cid, sec = read_client(client_path(d / "v.json"))
    assert (cid, sec) == ("cid", "s3cr3t")
    assert fill(f"ID = {ID_PH} S = {SECRET_PH};", cid, sec) == "ID = 'cid' S = 's3cr3t';"
    assert mask("error near 's3cr3t' and cid", cid, sec) == "error near '[masked]' and [masked]"
    (d / "c.env").write_text("ATLAN_CLIENT_ID=a'b\nATLAN_CLIENT_SECRET=x\n")
    try:
        read_client(d / "c.env"); raise AssertionError("quote accepted")
    except SystemExit:
        pass
    print("selftest ok")


if __name__ == "__main__":
    selftest() if sys.argv[1:] == ["selftest"] else main(sys.argv[1:])
