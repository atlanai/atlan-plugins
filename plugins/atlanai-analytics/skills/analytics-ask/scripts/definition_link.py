#!/usr/bin/env python3
"""Compose a Metrics app proof URL from verified, non-secret connection metadata."""

import argparse
import json
import subprocess
import re
from urllib.parse import quote, urlencode, urlsplit


def definition_link(origin: str, org: str, kind: str, handle: str, workspace: str) -> str:
    parsed = urlsplit(origin)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment
            or parsed.path not in ("", "/") or any(c.isspace() for c in origin)
            or any(c in origin for c in "\\<>\"")):
        raise ValueError("Use the verified HTTPS dashboard origin without a path or credentials")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", org):
        raise ValueError("Use the organization's verified URL slug")
    routes = {"metric": ("metric_", "/m/"), "sql_query": ("sql_query_", "/queries/")}
    if kind not in routes:
        raise ValueError("Expected metric or sql_query")
    prefix, route = routes[kind]
    if not re.fullmatch(re.escape(prefix) + r"[A-Za-z0-9_-]+", handle):
        raise ValueError("The artifact handle must match its kind")
    if not re.fullmatch(r"workspace_[A-Za-z0-9_-]+", workspace):
        raise ValueError("Use the artifact's workspace handle")
    inner = route + quote(handle, safe="") + "?" + urlencode({"workspace": workspace})
    outer = urlencode({"path": inner, "ws": workspace}, quote_via=quote)
    return origin.rstrip("/") + "/" + quote(org, safe="") + "/apps/metric?" + outer


class CliReadError(ValueError):
    """A failed aireg read. Its message stays generic; `code` is aireg's error code only."""

    def __init__(self, code: str):
        super().__init__("I couldn't read this from Atlan Trident.")
        self.code = code


def _aireg(arguments):
    """Run one `aireg --json` command, which owns authentication; return its `data` only."""
    try:
        result = subprocess.run(["aireg", "--json", *arguments], capture_output=True, text=True,
                                stdin=subprocess.DEVNULL, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("aireg, the Atlan Trident CLI, isn't installed or isn't responding.") from exc
    try:
        value = json.loads(result.stdout)
    except (TypeError, json.JSONDecodeError):
        value = None
    if result.returncode or not isinstance(value, dict) or value.get("ok") is not True:
        # Never echo stderr, a message or a response body into a user-facing error. Keep only
        # aireg's error code: a not_found and an unauthorized need different next steps.
        error = value.get("error") if isinstance(value, dict) else None
        code = error.get("code") if isinstance(error, dict) else None
        raise CliReadError(code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,32}", code)
                           else "read_failed")
    data = value.get("data")
    if not isinstance(data, dict):
        raise ValueError("Atlan sent back something I couldn't read.")
    return data


def _registries(gateway: str) -> list:
    """The names aireg gives this gateway, as `aireg atlan api` resolves a name: project over user."""
    declared = {}
    for scope in (["-g"], []):
        try:
            rows = _aireg(["registry", "list", *scope]).get("registries")
        except CliReadError:
            continue  # outside a project there is no project scope
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and isinstance(row.get("registry"), str):
                declared[row["registry"]] = row.get("address")
    origin = gateway.rstrip("/")
    return sorted(name for name, address in declared.items()
                  if isinstance(address, str) and address.rstrip("/") == origin)


def _get(registry: str, path: str) -> dict:
    """One signed-in GET through `aireg atlan api`: the response body, never a credential."""
    body = _aireg(["atlan", "api", "get", path, "--registry", registry]).get("body")
    if not isinstance(body, dict):
        raise ValueError("Atlan sent back something I couldn't read.")
    return body


def _identity(registry: str):
    """The signed-in organization's id and its memberships, from the self-profile."""
    identity = _get(registry, "/registry/v1/users/me")
    org_id, orgs = identity.get("org_id"), identity.get("orgs")
    if not isinstance(org_id, str) or not org_id or not isinstance(orgs, list):
        raise ValueError("I couldn't confirm which Atlan organization you're signed in to.")
    return org_id, [{"id": o.get("id"), "slug": o.get("slug")} for o in orgs if isinstance(o, dict)]


def resolve_link(gateway: str, origin: str, kind: str, handle: str, workspace: str) -> str:
    return _resolve_link(gateway, origin, kind, handle, workspace)


def _resolve_link(gateway: str, origin: str, kind: str, handle: str, workspace: str) -> str:
    # Validate all URL/path components before invoking the CLI.
    definition_link(origin, "validated-later", kind, handle, workspace)
    definition_link(gateway, "validated-later", kind, handle, workspace)
    names = _registries(gateway)
    if not names:
        raise ValueError("aireg, the Atlan Trident CLI, has no registry at this chat's Atlan "
                         "address, or isn't installed.")
    hidden = []
    for registry in names:
        try:
            org_id, orgs = _identity(registry)
        except CliReadError as exc:
            if exc.code != "unauthorized":
                raise
            raise ValueError("aireg isn't signed in to Atlan. Sign in with `aireg auth login "
                             + registry + "`, then ask me again.") from None
        matches = [org for org in orgs if org["id"] == org_id]
        if len(matches) != 1 or not isinstance(matches[0]["slug"], str):
            raise ValueError("I couldn't find the web address of your Atlan organization.")
        link = definition_link(origin, matches[0]["slug"], kind, handle, workspace)
        try:
            artifact = _get(registry, "/registry/v1/artifacts/" + kind + "/" + handle)
        except CliReadError as exc:
            if exc.code != "not_found":
                raise
            hidden.append((matches[0]["slug"], orgs, org_id))
            continue
        if artifact.get("id") != handle or artifact.get("workspace_id") != workspace:
            raise ValueError("aireg can't confirm this item is in the same workspace as this "
                             "chat, so I didn't link it.")
        # A concurrent sign-in switch must not compose a link from two different accounts.
        if _identity(registry)[0] != org_id:
            raise ValueError("Your Atlan sign-in changed while I was making links. Ask again, "
                             "and I'll retry.")
        return link
    # A PERSON CAN BELONG TO SEVERAL ORGANIZATIONS, and aireg and the MCP connection can be
    # signed in to different ones. Name the organizations aireg reads and the others, so the
    # fix (sign aireg in to the artifact's organization) is one step.
    read = sorted({slug for slug, _, _ in hidden})
    seen = {org_id for _, _, org_id in hidden}
    others = sorted({o["slug"] for _, orgs, _ in hidden for o in orgs
                     if o["id"] not in seen and isinstance(o["slug"], str)})
    if others:
        raise ValueError(
            "aireg is signed in to '" + "', '".join(read) + "', which can't see this item. "
            "It's likely in another of your organizations: " + ", ".join(others) + ". Declare "
            "that organization with `aireg registry add " + gateway.rstrip("/") + " --as <name> "
            "--config organisation=<its org id> -g`, sign in with `aireg auth login <name>`, "
            "then ask me again.")
    raise CliReadError("not_found")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", default="https://api.atlan.com",
                        help="Gateway origin of the current MCP connection")
    parser.add_argument("--origin", default="https://app.atlan.com",
                        help="Verified dashboard origin for that environment")
    for name in ("kind", "handle", "workspace"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    try:
        print(resolve_link(**vars(args)))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
