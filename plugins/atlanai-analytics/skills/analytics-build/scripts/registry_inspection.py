"""Read-only Atlan Trident inspection through aireg, the installed CLI; no credential reads or writes."""
import json
import math
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlencode, urlsplit

MAX_BYTES = 2_000_000


def parse_response(raw):
    # Schema responses need a different budget from small user-authored candidates.
    if len(raw) > MAX_BYTES:
        raise ValueError('registry_response_limits')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('registry_invalid_response')
            result[key] = value
        return result
    try:
        value = json.loads(raw, object_pairs_hook=pairs,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError('registry_invalid_response')))
        remaining = 50000
        def visit(item, depth=0):
            nonlocal remaining
            remaining -= 1
            if remaining < 0 or depth > 32:
                raise ValueError('registry_response_limits')
            if isinstance(item, dict):
                if len(item) > 1000 or any(len(k) > 256 for k in item):
                    raise ValueError('registry_response_limits')
                for child in item.values(): visit(child, depth + 1)
            elif isinstance(item, list):
                if len(item) > 1000: raise ValueError('registry_response_limits')
                for child in item: visit(child, depth + 1)
            elif isinstance(item, str):
                if len(item) > 32768: raise ValueError('registry_response_limits')
                if any(ord(c) < 32 and c not in '\n\r\t' for c in item):
                    raise ValueError('registry_invalid_response')
            elif isinstance(item, float) and not math.isfinite(item):
                raise ValueError('registry_invalid_response')
        visit(value)
        return value
    except (UnicodeError, RecursionError, TypeError, json.JSONDecodeError):
        raise ValueError('registry_invalid_response') from None


def inspect_contract(client, selected):
    # Fetch only the needed kind. Unrelated kinds and catalog pagination cannot block it.
    kind = client.api(selected, 'get', '/kinds/metric')
    if not isinstance(kind, dict) or kind.get('kind') != 'metric':
        raise ValueError('registry_kind_contract_mismatch')
    statuses = [kind[k] for k in ('status', 'kind_status') if k in kind]
    if not statuses or any(s != 'active' for s in statuses):
        raise ValueError('registry_metric_unsupported')
    manifest = kind.get('manifest')
    if not isinstance(manifest, dict) or not isinstance(manifest.get('properties'), dict) or 'definition' not in manifest['properties']:
        raise ValueError('registry_kind_contract_mismatch')
    workspace = client.api(selected, 'get', '/workspaces/' + selected['workspace_id'], fields=(('include', 'permissions'),))
    if not isinstance(workspace, dict) or workspace.get('id') != selected['workspace_id']:
        raise ValueError('registry_workspace_contract_mismatch')
    permissions = workspace.get('permissions', {})
    if not isinstance(permissions, dict):
        raise ValueError('registry_workspace_contract_mismatch')
    return {'target': selected, 'metric_supported': True, 'releasable': manifest.get('x-gateway-releasable') is True,
            'write_permission': 'observed_allowed' if permissions.get('can_create_content') is True and workspace.get('workspace_status') == 'active' else 'unverified_or_denied',
            'workspace_status': workspace.get('workspace_status'), 'profile_admission': 'unverified', '_manifest': manifest}


class ReadCLI:
    """`aireg atlan api` reads, signed in the way aireg is: its own sign-in, else the desktop app's."""

    def __init__(self):
        self.executable = shutil.which('aireg')

    def run(self, arguments):
        if not self.executable: raise ValueError('registry_not_installed')
        try:
            with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
                result = subprocess.run([self.executable, '--json', *arguments], stdin=subprocess.DEVNULL,
                                        stdout=out, stderr=err, timeout=35, check=False)
                out.seek(0)
                raw = out.read(MAX_BYTES + 1)
        except (OSError, subprocess.TimeoutExpired):
            raise ValueError('registry_call_failed') from None
        if not result.returncode:
            envelope = parse_response(raw)  # a success keeps its own size and shape errors
        else:
            try:
                envelope = parse_response(raw)
            except ValueError:
                envelope = None
        if result.returncode or not isinstance(envelope, dict) or envelope.get('ok') is not True:
            # aireg's stable error code only; its message and stderr never leave this function.
            error = envelope.get('error') if isinstance(envelope, dict) else None
            code = error.get('code') if isinstance(error, dict) else None
            raise ValueError('registry_auth_required' if code == 'unauthorized' else
                             'registry_permission_denied' if code == 'forbidden' else 'registry_call_failed')
        data = envelope.get('data')
        if not isinstance(data, dict):
            raise ValueError('registry_invalid_response')
        return data

    def registries(self, origin):
        """The names aireg gives this gateway, resolved as `aireg atlan api` does: project over user."""
        declared = {}
        for scope in (['-g'], []):
            try:
                rows = self.run(['registry', 'list', *scope]).get('registries')
            except ValueError:
                continue  # outside a project there is no project scope
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, dict) and isinstance(row.get('registry'), str):
                    declared[row['registry']] = row.get('address')
        return sorted(name for name, address in declared.items()
                      if isinstance(address, str) and address.rstrip('/') == origin.rstrip('/'))

    def api(self, selected, method, path, fields=()):
        if not isinstance(selected, dict) or set(selected) != {'gateway_origin','workspace_id'}:
            raise ValueError('invalid_arguments')
        workspace = selected.get('workspace_id')
        origin = selected.get('gateway_origin')
        if not isinstance(workspace, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,127}', workspace):
            raise ValueError('invalid_arguments')
        parsed = urlsplit(origin) if isinstance(origin, str) else None
        if not parsed or parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ('','/') or parsed.query or parsed.fragment:
            raise ValueError('invalid_arguments')
        if method != 'get' or path not in ('/kinds/metric', '/workspaces/' + workspace) or fields not in ((), (('include','permissions'),)):
            raise ValueError('invalid_arguments')
        # aireg sends a sign-in only to the address it declares, so a gateway it does not declare
        # is one the person has not signed aireg in to.
        if not self.executable: raise ValueError('registry_not_installed')
        names = self.registries(origin)
        if not names:
            raise ValueError('registry_auth_required')
        target = '/registry/v1' + path + ('?' + urlencode(fields) if fields else '')
        failure = None
        for name in names:  # several organizations may share one gateway; the first that reads wins
            try:
                body = self.run(['atlan', 'api', 'get', target, '--registry', name]).get('body')
            except ValueError as exc:
                failure = exc
                continue
            if body is None:
                raise ValueError('registry_invalid_response')
            return body
        raise failure
