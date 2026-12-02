#!/bin/sh
# Offline Cockpit add-on installer. Python 3.9+; no downloads or Herdr commands.
set -eu
addon_python=''
for candidate in "${COCKPIT_PYTHON:-python3}" python3.13 python3.12 python3.11 python3.10 python3.9; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -I -B -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
        addon_python=$candidate
        break
    fi
    if [ -n "${COCKPIT_PYTHON:-}" ]; then break; fi
done
if [ -z "$addon_python" ]; then
    echo 'A working Python 3.9+ is required; set COCKPIT_PYTHON to select it.' >&2
    exit 1
fi
exec "$addon_python" -I -B - "$@" <<'COCKPIT_ADDON_PROGRAM'

import argparse
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

RECEIPT = '.cockpit-addon.json'


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def file_path(name):
    parts = name.split('/')
    return (bool(re.fullmatch(r'[A-Za-z0-9_./+-]+', name))
            and all(part and not part.startswith('.') for part in parts)
            and not set(parts).intersection({'pro', 'tests', 'fixtures', 'node_modules',
                '__pycache__', 'run', 'runs', 'orders', 'records', 'transcripts'}))


def regular(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError('Refusing a symlink or nonregular file: ' + path.name)
    return path.read_bytes()


def child(target, name):
    path = target
    for part in name.split('/')[:-1]:
        path = path / part
        if not stat.S_ISDIR(path.lstat().st_mode):
            raise ValueError('Refusing a symlink or nondirectory: ' + part)
    return target / name


def verify(target, receipt, rows):
    if not stat.S_ISDIR(target.lstat().st_mode):
        raise ValueError('Destination is a symlink or not a directory.')
    try:
        saved = json.loads(regular(target / RECEIPT))
    except (OSError, ValueError):
        raise ValueError('Destination is unowned; no valid ownership receipt.')
    if saved != receipt:
        raise ValueError('A different patch or skill owns this name/build; use its installer to uninstall first.')
    for name, row in rows.items():
        path = child(target, name)
        try:
            intact = (checksum(regular(path)) == row['sha256']
                      and stat.S_IMODE(path.stat().st_mode) == row['mode'])
        except OSError:
            intact = False
        if not intact:
            raise ValueError('Installed file modified or missing: ' + name)


def lifecycle(args, target, package, digest, rows):
    receipt = {'installer': 'cockpit-addon-v1', 'kind': package['kind'],
               'name': package['name'], 'digest': digest,
               'files': {name: {'sha256': row['sha256'], 'mode': row['mode']}
                         for name, row in rows.items()}}
    exists = os.path.lexists(target)
    if exists:
        verify(target, receipt, rows)
    if args.command == 'status':
        print(('Installed (checksums verified): ' if exists else 'Not installed: ') + str(target))
        return
    if args.command == 'uninstall':
        if not exists:
            print('Not installed: ' + str(target))
            return
        # Validate every owned file before removing anything. Added files survive.
        directories = set()
        for name in rows:
            path = child(target, name)
            path.unlink()
            directories.update(parent for parent in path.parents if parent != target and target in parent.parents)
        for folder in sorted(directories, key=lambda p: len(p.parts), reverse=True):
            try:
                folder.rmdir()
            except OSError:
                pass
        (target / RECEIPT).unlink()
        try:
            target.rmdir()
        except OSError:
            print('Kept additional files in: ' + str(target))
        print('Uninstalled: ' + package['name'])
        return
    if exists:
        print('Already installed (checksums verified): ' + str(target))
        return
    stage = Path(tempfile.mkdtemp(prefix='.' + package['name'] + '-', dir=str(target.parent)))
    try:
        for name, row in rows.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(row['data'])
            path.chmod(row['mode'])
        (stage / RECEIPT).write_text(json.dumps(receipt, sort_keys=True) + '\n', encoding='ascii')
        stage.chmod(0o755)
        if os.path.lexists(target):
            raise ValueError('Destination appeared during install; nothing overwritten.')
        stage.rename(target)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    print('Installed: ' + str(target))


def run(payload, digest):
    if sys.version_info < (3, 9):
        raise ValueError('Python 3.9 or newer is required.')
    raw = base64.b64decode(payload, validate=True)
    if checksum(raw) != digest:
        raise ValueError('Embedded payload checksum mismatch.')
    package = json.loads(raw)
    if package['kind'] not in ('patch', 'skill') or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,40}', package['name']):
        raise ValueError('Invalid package identity.')
    rows = package['files']
    if not rows:
        raise ValueError('Empty package.')
    for name, row in rows.items():
        if not file_path(name) or row['mode'] not in (0o644, 0o755):
            raise ValueError('Invalid package path or mode.')
        row['data'] = base64.b64decode(row['data'], validate=True)
        if checksum(row['data']) != row['sha256']:
            raise ValueError('Embedded file checksum mismatch: ' + name)
    parser = argparse.ArgumentParser(description='Offline Cockpit ' + package['kind'] + ' installer.')
    parser.add_argument('command', choices=('install', 'uninstall', 'status'))
    if package['kind'] == 'patch':
        parser.add_argument('--config-dir', '--dir', dest='directory',
            default=os.environ.get('HERDR_PLUGIN_CONFIG_DIR', '~/.config/herdr/plugins/config/herdr-cockpit'),
            help='external Cockpit config folder; --dir is an alias')
    else:
        parser.add_argument('--dir', dest='directory', default='~/.claude/skills/' + package['name'],
                            help='exact skill destination folder, including its name')
    args = parser.parse_args()
    target = Path(args.directory).expanduser().absolute()
    if package['kind'] == 'patch':
        target = target / 'extensions' / package['name']
    if args.command == 'install':
        target.parent.mkdir(parents=True, exist_ok=True)
    elif not target.parent.exists():
        print('Not installed: ' + str(target))
        return
    # The user selects the parent; never follow a symlink at the owned destination.
    target = target.parent.resolve() / target.name
    parent = os.open(str(target.parent), os.O_RDONLY | os.O_DIRECTORY)
    try:
        # No lock files in the extension catalog. Cooperating installers serialize
        # against the parent directory, including separate installer processes.
        fcntl.flock(parent, fcntl.LOCK_EX | fcntl.LOCK_NB)
        lifecycle(args, target, package, digest, rows)
    finally:
        os.close(parent)

try:
    run('eyJmaWxlcyI6eyJSRUFETUUubWQiOnsiZGF0YSI6Ikl5QklaV3hzYnlCaWJHOWphd29LVW5WdUlHQnphQ0JvWld4c2J5MWliRzlqYXk1emFDQnBibk4wWVd4c1lDd2dkR2hsYmlCeVpXeHZZV1FLZEdobElHeHBkbVVnWm5KbFpTQndZV2RsTGlCVWFHVWdZMjl1Wm1sbklHUnBjbVZqZEc5eWVTQnBjeUJnSkVoRlVrUlNYMUJNVlVkSlRsOURUMDVHU1VkZlJFbFNZQ3dnWkdWbVlYVnNkR2x1WndwMGJ5QmdmaTh1WTI5dVptbG5MMmhsY21SeUwzQnNkV2RwYm5NdlkyOXVabWxuTDJobGNtUnlMV052WTJ0d2FYUmdMaUJUWld4bFkzUWdLaXBJWld4c2J5QmhaR1F0YjI0cUtpQnBiZ3AwYUdVZ2NHRm5aU0J1WVhacFoyRjBhVzl1TGlCT2J5QmlZV05yWlc1a0lISmxjM1JoY25RZ2IzSWdhVzV6ZEdGc2JHVnlJRzF2WkdsbWFXTmhkR2x2YmlCcGN5QnVaV1ZrWldRdUNncFVhR2x6SUhSbGJYQnNZWFJsSUhKbFoybHpkR1Z5Y3lCaElIQmhaMlVnZEdoeWIzVm5hQ0JnU0dWeVpISXVjbVZuYVhOMFpYSlFZV2RsWUM0Z1NYUWdjbVZoWkhNZ2RHaGxJR04xY25KbGJuUUtjSEp2YW1WamRDZHpJSE5qYjNCbFpDQjJhV1YzTENCMWMyVnpJSFJsZUhRZ2JtOWtaWE1zSUdGdVpDQnpaVzVrY3lCdWIzUm9hVzVuTGlCSmRITWdjM1I1YkdWemFHVmxkQ0IxYzJWekNtOXViSGtnYVhSeklHOTNiaUJqYkdGemN5NGdVbVZ1WVcxbElIUm9aU0JtYjJ4a1pYSXNJRzFoYm1sbVpYTjBJRzVoYldVc0lIQmhaMlVnU1VRZ1lXNWtJRU5UVXlCamJHRnpjeUIzYUdWdUNuTjBZWEowYVc1bklHRnViM1JvWlhJZ1lXUmtMVzl1TGlCUGJteDVJSFJvWlNCaGMzTmxkSE1nYm1GdFpXUWdhVzRnWUcxaGJtbG1aWE4wTG1wemIyNWdJR0Z5WlNCelpYSjJaV1E3Q25Sb2FYTWdVa1ZCUkUxRklHbHpJR3h2WTJGc0lHUnZZM1Z0Wlc1MFlYUnBiMjR1Q2dwVFpYUWdZQ0psYm1GaWJHVmtJam9nWm1Gc2MyVmdJR2x1SUhSb1pTQnRZVzVwWm1WemRDQmhibVFnY21Wc2IyRmtJSFJ2SUdScGMyRmliR1VnYVhRdUlFUmxiR1YwWlNCMGFHbHpDbVp2YkdSbGNpQmhibVFnY21Wc2IyRmtJSFJ2SUhKbGJXOTJaU0JwZEM0Z1lEOXpiM1Z5WTJVOVpHVnRiMkFnYm1WMlpYSWdiRzloWkhNZ1lXUmtMVzl1Y3k0Z1ZYTmxJR0EvWkdWaWRXYzlNV0FLZEc4Z2MyVmxJR3h2WVdScGJtY2daWEp5YjNKeklHRnVaQ0J6YTJsd2NHVmtJRzFoYm1sbVpYTjBjeTRnVTJWbElHQmtiMk56TDFCTVZVZEpUbE11YldSZ0lHbHVJRU52WTJ0d2FYUWdabTl5Q25Sb1pTQmpiMjF3YkdWMFpTQmhaR1F0YjI0Z1kyOXVkSEpoWTNRdUNncENkV2xzWkNCMGFHVWdjM1JoYm1SaGJHOXVaU0JoY25ScFptRmpkQ0JtY205dElIUm9aU0J5WlhCdmMybDBiM0o1SUhKdmIzUTZDZ3BnWUdCemFBcHdlWFJvYjI0eklDMUNJSFJ2YjJ4ekwyMWhhMlZmY0dGMFkyZ3VjSGtnWlhoaGJYQnNaWE12Y0dGMFkyaGxjeTlvWld4c2J5MWliRzlqYXlBdExXOTFkQ0JvWld4c2J5MWliRzlqYXk1emFBcHphQ0JvWld4c2J5MWliRzlqYXk1emFDQnBibk4wWVd4c0NuTm9JR2hsYkd4dkxXSnNiMk5yTG5Ob0lITjBZWFIxY3dwemFDQm9aV3hzYnkxaWJHOWpheTV6YUNCMWJtbHVjM1JoYkd3S1lHQmdDZ3BWYzJVZ1lDMHRZMjl1Wm1sbkxXUnBjaUJFU1ZKZ0lHTnZibk5wYzNSbGJuUnNlU0JtYjNJZ1lXNXZkR2hsY2lCbGVIUmxjbTVoYkNCamIyNW1hV2NnWkdseVpXTjBiM0o1TGdwVWFHVWdhVzV6ZEdGc2JHVnlJRzkzYm5NZ2IyNXNlU0IwYUdVZ2JXRnVhV1psYzNRc0lHeHBjM1JsWkNCaGMzTmxkSE1nWVc1a0lGSkZRVVJOUlRzZ2RHaGxJR2RsYm1WeVlYUmxaQXB6YUdWc2JDQm1hV3hsSUdseklHNXZkQ0JwYm1Oc2RXUmxaQ0JwYmlCcGRITWdiM2R1SUhCaGVXeHZZV1F1SUZKbGMzUnZjbVVnWVc1NUlHeHZZMkZzSUcxaGJtbG1aWE4wSUdWa2FYUnpDbUpsWm05eVpTQjFjMmx1WnlCMGFHVWdZMmhsWTJ0emRXMHRZMmhsWTJ0bFpDQjFibWx1YzNSaGJHd3VJRlJvWlNCbGVHRnRjR3hsSUhKbGNYVnBjbVZ6SUVOdlkydHdhWFFnWTI5eVpRb3dMakV1TUN3Z2FHRnpJRzV2SUhCaGRHTm9JR1JsY0dWdVpHVnVZMmxsY3lCaGJtUWdjbVZ3YkdGalpYTWdibThnWlhocGMzUnBibWNnY0dGblpYTXVDZz09IiwibW9kZSI6NDIwLCJzaGEyNTYiOiI1YzczNGVlMGVjYmYzMDAzZTE2MTljZWY1MTZjZmRkNDliNzlkMzljYWNlOTA4OTk4NzE4MGEyYmMxZTlhM2UyIn0sImJsb2NrLmNzcyI6eyJkYXRhIjoiTG1obGJHeHZMV0pzYjJOckxXTmhjbVFnZXdvZ0lHMWhjbWRwYmpvZ01YSmxiU0F3T3dvZ0lIQmhaR1JwYm1jNklERXVNalZ5WlcwN0NpQWdZbTl5WkdWeU9pQXhjSGdnYzI5c2FXUWdZM1Z5Y21WdWRFTnZiRzl5T3dvZ0lHSnZjbVJsY2kxeVlXUnBkWE02SURBdU56VnlaVzA3Q2lBZ2IzWmxjbVpzYjNjdGQzSmhjRG9nWVc1NWQyaGxjbVU3Q24wS0NpNW9aV3hzYnkxaWJHOWpheTFqWVhKa0lIQWdld29nSUcxaGVDMTNhV1IwYURvZ05qQmphRHNLSUNCdFlYSm5hVzR0WW14dlkyczZJREF1TnpWeVpXMDdDbjBLIiwibW9kZSI6NDIwLCJzaGEyNTYiOiI0OWM4NWNkNjY3NWRjZDJiMWIwMDRhMDM2NGRkOTNlMjA0YTVhMGRjYjIyM2IyOTNjMTQ1YzE2MmNiMGQ4ZTQ3In0sImJsb2NrLmpzIjp7ImRhdGEiOiJKM1Z6WlNCemRISnBZM1FuT3dvb0tDa2dQVDRnZXdvZ0lHTnZibk4wSUVnZ1BTQjNhVzVrYjNjdVNHVnlaSEk3Q2lBZ1NDNXlaV2RwYzNSbGNsQmhaMlVvZXdvZ0lDQWdhV1E2SUNkb1pXeHNieTFpYkc5amF5Y3NJR3hoWW1Wc09pQW5TR1ZzYkc4Z1lXUmtMVzl1Snl3Z2FXTnZiam9nSjJKdmVDY3NJRzl5WkdWeU9pQTVNQ3dLSUNBZ0lISmxibVJsY2loeWIyOTBMQ0IyYVdWM0tTQjdDaUFnSUNBZ0lHTnZibk4wSUdOaGNtUWdQU0JJTG1Wc0tDZGhjblJwWTJ4bEp5d2dkVzVrWldacGJtVmtMQ0J5YjI5MExDQW5hR1ZzYkc4dFlteHZZMnN0WTJGeVpDY3BPd29nSUNBZ0lDQklMbVZzS0Nkb01TY3NJQ2RJWld4c2J5Qm1jbTl0SUdGdUlHRmtaQzF2Ymljc0lHTmhjbVFwT3dvZ0lDQWdJQ0JJTG1Wc0tDZHdKeXdnWUU5aWMyVnlkbVZrSUdGblpXNTBjeUJwYmlCMGFHbHpJSFpwWlhjNklDUjdLSFpwWlhjdVlXZGxiblJ6SUh4OElGdGRLUzVzWlc1bmRHaDlZQ3dnWTJGeVpDazdDaUFnSUNBZ0lFZ3VaV3dvSjNBbkxDQW5WR2hwY3lCd1lXZGxJR3hwZG1WeklHOTFkSE5wWkdVZ2RHaGxJRU52WTJ0d2FYUWdhVzV6ZEdGc2JHRjBhVzl1TGljc0lHTmhjbVFwT3dvZ0lDQWdJQ0JJTG1KMWRIUnZiaWduUW1GamF5QjBieUJJYjIxbEp5d2dZMkZ5WkN3Z0tDa2dQVDRnU0M1bmJ5Z25hRzl0WlNjcEtUc0tJQ0FnSUgwS0lDQjlLVHNLZlNrb0tUc0siLCJtb2RlIjo0MjAsInNoYTI1NiI6IjA0YzA3Y2RlZGZhOGYxNTM0MWFjYzA5OTQyMzY3YzMyZjJlMGYwOTczMWQ3MmQ5ZTJkNjYyNGIxYjY0MGVjMzYifSwibWFuaWZlc3QuanNvbiI6eyJkYXRhIjoiZXdvZ0lDSnVZVzFsSWpvZ0ltaGxiR3h2TFdKc2IyTnJJaXdLSUNBaWRtVnljMmx2YmlJNklDSXhMakF1TUNJc0NpQWdJbVJsYzJOeWFYQjBhVzl1SWpvZ0lrRWdjMjFoYkd3Z2NHRm5aU0J6YUc5M2FXNW5JSFJvWlNCamRYSnlaVzUwSUhCeWIycGxZM1FuY3lCdlluTmxjblpsWkNCaFoyVnVkQ0JqYjNWdWRDNGlMQW9nSUNKbWFXeGxjeUk2SUZzS0lDQWdJQ0ppYkc5amF5NWpjM01pTEFvZ0lDQWdJbUpzYjJOckxtcHpJZ29nSUYwc0NpQWdJbVZ1WVdKc1pXUWlPaUIwY25WbExBb2dJQ0p5WlhGMWFYSmxjeUk2SUNJd0xqRXVNQ0lzQ2lBZ0ltRm1kR1Z5SWpvZ1cxMHNDaUFnSW5KbGNHeGhZMlZ6SWpvZ1cxMEtmUW89IiwibW9kZSI6NDIwLCJzaGEyNTYiOiI2N2EwYmNiZDVjMTZlMmJkNTk0NDBmYWJhNzc2MjcyOTA5MzRiZGY1YjRiZDRiMzQ0NGIzMGYxOWVlYmM1YjQxIn19LCJraW5kIjoicGF0Y2giLCJuYW1lIjoiaGVsbG8tYmxvY2sifQ==', '01da14fa0f67ab09dc39c8da94c63b25350c9850a0559a1eb906d61521d69dfb')
except (OSError, ValueError, KeyError, TypeError) as error:
    print("Installer refused: " + str(error), file=sys.stderr)
    sys.exit(1)
COCKPIT_ADDON_PROGRAM
