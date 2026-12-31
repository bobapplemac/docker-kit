# File:        lib/install.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Docker Kit snapshot inspection and publication.
# SPDX-License-Identifier: 0BSD
"""Docker Kit snapshot inspection and publication. Run with Debian python3 -I -B."""

import argparse
import fcntl
import gzip
import hashlib
import io
import json
import keyword
import os
import platform
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone

STATE = Path('/var/lib/docker-kit')
TOOLS = STATE / 'tools'
HOST = STATE / 'host'
ENFORCEMENT = Path('/var/lib/docker-kit-networkless')
RECEIPT = STATE / 'installed.json'
LEDGER = TOOLS / 'integrity.json'
MARKER = STATE / 'in-progress.json'
CONFIG = Path('/etc/docker-kit.yaml')
SUMMARY = {'healthy':'✓ Healthy', 'limited':'! Healthy with limitations', 'attention':'✗ Requires attention'}
COMMANDS = ('docker-kit', 'docker-backup', 'docker-cleanup', 'docker-monitor', 'docker-restore')
LIB = Path('/usr/local/lib/docker-kit')
FIXED = {
    **{f'bin/{name}': Path('/usr/local/bin') / name for name in COMMANDS},
    'REVISION': Path('/usr/local/share/docker-kit/REVISION'),
    'standards/rules.json': Path('/usr/local/share/docker-kit/rules.json'),
}
# Minimum command dependencies, not an enumeration of distributed modules.
CORE = {'lib/' + name + '.py' for name in 'install checks config lint native projects runtime show'.split()}
ENGINE_PACKAGES = 'jq iproute2 util-linux curl ca-certificates'.split()
PACKAGES = ENGINE_PACKAGES + ['python3', 'python3-yaml', 'python3-prompt-toolkit', 'python3-croniter', 'acl', 'pigz']
MAIN = 'https://codeload.github.com/bobapplemac/docker-kit/tar.gz/refs/heads/main'
MAX_SIZE = 4 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def module(name):
    return (re.fullmatch(r'lib/[a-z][a-z0-9_]{0,63}\.py', name)
            and not name.startswith('lib/test_') and not name.endswith('_test.py')
            and name not in ('lib/yaml.py', 'lib/test.py', 'lib/conftest.py')
            and not keyword.iskeyword(name[4:-3]) and name[4:-3] not in sys.stdlib_module_names)


def destination(name):
    if name in FIXED:
        return FIXED[name]
    require(module(name), f'Invalid private component {name!a}.')
    return LIB / name[4:]


def eligible(name):
    if name in FIXED:
        return True
    if not name.startswith('lib/') or '/' in name[4:] or not name.endswith('.py'):
        return False
    if name in ('lib/test.py', 'lib/conftest.py') or name.startswith(('lib/.', 'lib/test_')) or name.endswith('_test.py'):
        return False
    destination(name)
    return True


def validate_inventory(names):
    require(FIXED.keys() <= names and len(names) <= 256, 'Incomplete or oversized inventory.')
    for name in names:
        destination(name)


def digest(content):
    return hashlib.sha256(content).hexdigest()


def mode(name):
    return 0o755 if name.startswith('bin/') else 0o644


def revision(record):
    value = record.get('revision') if isinstance(record, dict) else None
    return value if isinstance(value, str) and re.fullmatch('r[1-9][0-9]{0,15}', value) else None


def manifest_digest(hashes):
    manifest = ''.join(f'{name}\t{hashes[name]}\n' for name in sorted(hashes))
    return digest(manifest.encode())


def provenance(files, commit):
    validate_inventory(files.keys())
    require(CORE <= files.keys(), "Missing required private module.")
    hashes = {name: digest(files[name]) for name in sorted(files)}
    version = files['REVISION'].decode('ascii').removesuffix('\n')
    require(files['REVISION'].endswith(b'\n') and revision({'revision': version}), 'Invalid REVISION file.')
    for name, content in files.items():
        require(0 < len(content) <= MAX_SIZE, f'Invalid component size for {name}.')
        if name.endswith('.py'):
            compile(content, name, 'exec')
        elif name.startswith('bin/'):
            require(content.startswith(b'#!/usr/bin/env bash\n')
                    and subprocess.run(['/bin/bash', '-n'], input=content, stderr=subprocess.DEVNULL,
                                       timeout=10).returncode == 0, f'Invalid script {name}.')
    catalog = json.loads(files['standards/rules.json'])
    require(isinstance(catalog, dict) and isinstance(catalog.get('ruleset'), str)
            and re.fullmatch(r'[\w.-]+', catalog['ruleset']) and catalog.get('rules'),
            'Invalid rule catalog.')
    return dict(commit=commit, components=hashes, digest=manifest_digest(hashes),
                revision=version, ruleset=catalog['ruleset'])


def archive(path, ref=None):
    prefix = 'docker-kit-' + (ref or 'main') + '/'
    files = {}
    with gzip.open(path) as stream:
        data = stream.read(64 * 1024 * 1024 + 1)
    require(len(data) <= 64 * 1024 * 1024, 'Oversized installation archive.')
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as source:
        seen = set()
        for member in source:
            if not member.name.startswith(prefix):
                continue
            name = member.name.removeprefix(prefix)
            require(not any(part in ('', '.', '..') for part in name.split('/')) and '\\' not in name,
                    f'Ambiguous archive path {name!a}.')
            require(name not in seen, f'Duplicate archive member {name!a}.')
            seen.add(name)
            if name in ('lib', 'bin', 'standards'):
                require(member.isdir(), f'Expected directory {name}.')
            if name.startswith('lib/'):
                require(member.isdir() or member.isreg(), f'Unsafe private archive member {name!a}.')
            if not eligible(name):
                continue
            require(name not in files and member.isfile() and not member.issparse()
                    and 0 < member.size <= MAX_SIZE, f'Invalid or duplicate archive member {name}.')
            files[name] = source.extractfile(member).read()
        commit = source.pax_headers.get('comment', '')
    require(not ref or ref == commit, 'Unexpected commit in repair archive.')
    return files, commit if re.fullmatch('[a-f0-9]{40}', commit) else None


def snapshot(args, ref=None):
    if args.checkout and not ref:
        files = {}
        for directory_name in ('bin', 'lib', 'standards'):
            require(stat.S_ISDIR((args.checkout / directory_name).lstat().st_mode),
                    f'Invalid source directory {directory_name}.')
        names = list(FIXED)
        for entry in sorted((args.checkout / 'lib').iterdir()):
            require(not entry.is_symlink() and (entry.is_dir() or entry.is_file()), f'Unsafe private source {entry.name!a}.')
            name = 'lib/' + entry.name
            if eligible(name):
                names.append(name)
        for name in names:
            path = args.checkout / name
            require(stat.S_ISREG(path.lstat().st_mode) and path.stat().st_size <= MAX_SIZE,
                    f'Check source {name}.')
            files[name] = path.read_bytes()
        return files, provenance(files, None)
    if args.archive and not ref:
        files, commit = archive(args.archive)
    else:
        with tempfile.TemporaryDirectory(dir='/tmp') as work:
            url = MAIN.removesuffix('refs/heads/main') + ref if ref else MAIN
            path = Path(work) / 'main.tar.gz'
            subprocess.run(['curl', '--disable', '-fsSL', '--proto', '=https', '--proto-redir',
                            '=https', '--connect-timeout', '10', '--max-time', '60',
                            '--max-filesize', '16777216', '-o', path, url],
                           check=True)
            files, commit = archive(path, ref)
    return files, provenance(files, commit)


def repair_source(args, current, ledger, pending):
    # Prefer a verified local copy. A bootstrap may also supply the exact bytes.
    # An interrupted update rolls back to the last successful installation.
    original = ledger or pending['target']
    wanted = original['components']
    commit = original.get('commit')
    if CORE <= wanted.keys():
        local = {key: current[key] for key in wanted if key in current}
        if {key: digest(data) for key, data in local.items()} == wanted:
            return local, provenance(local, commit)
        sources = []
        if args.checkout or args.archive or not commit:
            sources.append(lambda: snapshot(args))
        if isinstance(commit, str) and re.fullmatch('[0-9a-f]{40}', commit):
            sources.append(lambda: snapshot(args, commit))
        for source in sources:
            try:
                files, candidate = source()
            except (ValueError, SyntaxError, OSError, EOFError, tarfile.TarError, subprocess.SubprocessError):
                continue
            if candidate['components'] == wanted:
                candidate['commit'] = commit
                return files, candidate
    print('Exact repair unavailable. Could not verify the original installation files.')
    require(not args.yes and ask('Review an upgrade to the latest Docker Kit instead? [y/N] ')
            in ('y', 'yes'), 'Repair cancelled. Retry with the original source or explicitly update.')
    args.archive = args.checkout = None
    return snapshot(args)


def info(path):
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def directory(path):
    for part in (*reversed(path.parents), path):
        st = info(part)
        if st:
            require(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022,
                    f'Unsafe directory at {part}.')


def read(path, permissions=None):
    st = info(path)
    if not st:
        return None
    require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == st.st_gid == 0
            and not st.st_mode & 0o7022 and st.st_size <= MAX_SIZE
            and (permissions is None or stat.S_IMODE(st.st_mode) == permissions),
            f'Unsafe file, owner, size or permissions at {path}. Review before retrying.')
    return path.read_bytes()


def atomic(path, content, permissions, *, group=None):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.docker-kit.', delete=False) as tmp:
        try:
            tmp.write(content)
            tmp.flush()
            if group is not None:
                os.fchown(tmp.fileno(), 0, group)
            os.fchmod(tmp.fileno(), permissions)
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
            fd = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), 'Duplicate installation record key.')
    return result


def validate_record(record, *, pending=False):
    require(isinstance(record, dict) and revision(record), 'Invalid installation record.')
    require('commit' in record and isinstance(record.get('ruleset'), str)
            and re.fullmatch(r'[\w.-]+', record['ruleset']), 'Invalid installation provenance.')
    if not pending:
        require(isinstance(record.get('installed_at'), str)
                and datetime.fromisoformat(record['installed_at']).tzinfo, 'Invalid installation time.')
    hashes = record.get('components')
    require(isinstance(hashes, dict), 'Missing component inventory.')
    validate_inventory(hashes.keys())
    require(all(isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value) for value in hashes.values())
            and manifest_digest(hashes) == record.get('digest')
            and hashes['REVISION'] == digest((record['revision'] + '\n').encode())
            and (record.get('commit') is None or re.fullmatch('[a-f0-9]{40}', record['commit'])),
            'Review the damaged integrity record before retrying.')
    if record['revision'] == 'r13':
        require((CORE - {'lib/projects.py', 'lib/show.py'}) | {'lib/inspection.py'} <= hashes.keys(),
                'Incomplete earlier installation.')
    else:
        require(CORE <= hashes.keys(), 'Missing required private module.')
    return record


def records():
    # Only root-protected evidence establishes ownership.
    raw = read(LEDGER, 0o600)
    ledger = validate_record(json.loads(raw, object_pairs_hook=unique)) if raw is not None else {}
    raw = read(MARKER, 0o600)
    if raw is None:
        return ledger, {}
    pending = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(pending, dict) and set(pending) == {'target', 'retiring'},
            'Review the damaged interruption marker.')
    target = validate_record(pending['target'], pending=True)
    retiring = pending['retiring']
    require(isinstance(retiring, dict) and len(retiring) <= 256 and all(
        module(name) and name not in target['components'] and re.fullmatch('[a-f0-9]{64}', value)
        for name, value in retiring.items()), 'Invalid retirement evidence.')
    return ledger, pending


def legacy():
    # The old installer recorded either one hash or both sides of a replacement.
    old = {}
    tracking = []
    for tool in COMMANDS:
        path = Path('/usr/local/sbin') / tool
        record = TOOLS / (tool + '.sha256')
        # The Engine entry checksum covers bin/docker-kit, never sbin.
        data = read(record, 0o600)
        hashes = []
        if data is not None:
            hashes = data.decode().splitlines()
            require(1 <= len(hashes) <= 2 and all(re.fullmatch('[a-f0-9]{64}', x) for x in hashes),
                    f'Invalid ownership evidence at {record}.')
            tracking.append(record)
        if info(path):
            require(hashes, f'Unrecognized executable at {path}. Review before migration.')
            old[path] = (read(path), hashes)
    return old, tracking


def missing_packages(packages=PACKAGES):
    missing = []
    for package in packages:
        status = subprocess.run(['dpkg-query', '-W', '-f=${db:Status-Status}', package],
                                capture_output=True, timeout=10)
        if status.stdout != b'installed':
            missing.append(package)
    return missing


def prerequisites(missing):
    if not missing:
        return
    os_release = platform.freedesktop_os_release()
    require(os_release.get('ID') == 'debian' and os_release.get('VERSION_ID') == '13',
            'Automatic prerequisite installation requires Debian 13 Trixie.')
    require(not subprocess.check_output(['dpkg', '--audit'], timeout=30),
            'Resolve outstanding package operations before installing prerequisites.')
    apt = ['apt-get', '-o', 'DPkg::Lock::Timeout=30', '-o', 'Acquire::http::Timeout=20',
           '-o', 'Acquire::https::Timeout=20', '-o', 'Acquire::Retries=2']
    print('Installing missing prerequisites:', *missing, flush=True)
    subprocess.run(apt + ['-o', 'APT::Update::Error-Mode=any', 'update'],
                   stdin=subprocess.DEVNULL, check=True)
    plan = ['--no-remove', '--no-install-recommends', '-o',
            'Dpkg::Options::=--force-confold', 'install', *missing]
    simulation = subprocess.run(apt + ['-s', *plan], capture_output=True, check=True, timeout=60)
    require(not re.search(rb'^(Inst [^ ]+ \[|(?:Inst|Conf) (?:docker|containerd|runc))', simulation.stdout, re.M),
            'APT would change installed packages or the Engine. Review dependencies separately.')
    subprocess.run(apt + ['-y', *plan],
                   env=dict(os.environ, DEBIAN_FRONTEND='noninteractive', NEEDRESTART_SUSPEND='1'),
                   stdin=subprocess.DEVNULL, check=True)
    require(not missing_packages(missing), 'Incomplete APT installation.')
    print('Installed dependencies.')


def ask(prompt, default=''):
    if not sys.stdin.isatty():
        return default
    return input(prompt).strip().lower() or default


def authorize(args, modified, removing):
    if not modified:
        return
    print('Modified or unmanaged installation files detected')
    for path in sorted(modified):
        print('  Remove ' if path in removing else '  Replace', path)
    require(args.replace_modified or (not args.yes and ask(
        'Replace or remove the listed local files? [y/N] ') in ('y', 'yes')),
        'Cancelled. Save local changes first or authorize with --replace-modified.')


def compare(installed, candidate, current, missing):
    previous = installed.get('components', {}) if installed else {}
    incoming = candidate['components']
    retired = sorted(previous.keys() - incoming.keys())
    changed = sorted(name for name, value in incoming.items()
                     if current.get(name) != value or previous.get(name) != value)
    return dict(installed=installed, available=candidate, update_available=bool(changed or retired),
                changed_components=changed, retired_components=retired, missing_packages=missing)


def preview(report, current):
    installed = report['installed']
    if installed:
        print('  Installed    ', revision(installed) or 'Earlier installation')
    print('  Available    ', report['available']['revision'])
    if installed:
        for name in report['changed_components']:
            print('  Replace' if name in current else '  Add    ', name)
        for name in report['retired_components']:
            print('  Retire ', name)
    if report['missing_packages']:
        print('  Install packages   ', *report['missing_packages'])


def publish(files, candidate, current, old, tracking, retired):
    # Keep the previous ledger intact until replacements and retirement verify.
    marker = dict(target=candidate, retiring=retired)
    atomic(MARKER, json.dumps(marker).encode(), 0o600)
    for name in sorted(files):
        path = destination(name)
        directory(path.parent)
        require(read(path) == current.get(name), f'Concurrent change at {path}.')
        if current.get(name) != files[name] or stat.S_IMODE(path.stat().st_mode) != mode(name):
            atomic(path, files[name], mode(name))
            if name.startswith('bin/'):
                print('  Installed', path.name)
    for name in files:
        path = destination(name)
        require(read(path, mode(name)) == files[name], f'Verification failed at {path}.')
    for name in sorted(retired):
        path = destination(name)
        directory(path.parent)
        require(read(path) == current.get(name), f'Concurrent change at {path}.')
        if name in current:
            path.unlink()
            print('  Retired', path)
        require(not info(path), f'Retirement failed at {path}.')
    if retired:
        fd = os.open(LIB, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    for path, (data, _) in old.items():
        require(read(path) == data, f'Concurrent change at {path}.')
        path.unlink()
    for path in tracking:
        path.unlink()
    if info(HOST / 'entry.sha256') or info(HOST / 'identity'):
        atomic(HOST / 'entry.sha256', (candidate['components']['bin/docker-kit'] + '\n').encode(), 0o600)
    receipt = dict(candidate, installed_at=datetime.now(timezone.utc).isoformat())
    encoded = (json.dumps(receipt, indent=2, sort_keys=True) + '\n').encode()
    atomic(LEDGER, encoded, 0o600)
    atomic(RECEIPT, encoded, 0o644)
    require(read(LEDGER, 0o600) == read(RECEIPT, 0o644) == encoded, 'Receipt verification failed.')
    MARKER.unlink()
    print('Docker Kit', candidate['revision'], 'installation verified.')


def uninstall(args, current, modified, ledger, pending, old, public):
    require(ledger and not pending and not old, 'Complete installation with install.sh before removal.')
    targets = {destination(name): value for name, value in current.items()}
    targets[RECEIPT] = public
    targets[LEDGER] = read(LEDGER, 0o600)
    require(json.loads(targets[LEDGER]) == ledger, 'Concurrent change to installation records.')
    settings = read(CONFIG) if args.purge else None
    reset = None
    if settings is not None:
        require('lib/config.py' in current and LIB / 'config.py' not in modified, 'Repair the configuration reader before purging.')
        root = configure(current['lib/config.py'], False)['stack_root']
        if root != '/opt':
            reset = root
            print(f'Purge resets stack discovery from {root} to /opt. Stop scheduled operations first.')
            print('Restore stack_root before resuming monitoring, backups or cleanup. Undeployed images may lose protection.')
        targets[CONFIG] = settings
    release = args.purge and (info(HOST) or info(STATE/'network.json'))
    def retire(action):
        require(not modified and 'lib/engine.py' in current, 'Repair or update the tools to r24 or newer before purging management records.')
        subprocess.run(['/usr/bin/python3', '-IB', LIB/'engine.py', 'retire', 'purge', action],
                       check=True, timeout=30)
    if release:
        retire('preview')
    for path in targets:
        print('Remove', path)
    print('Keep Docker, workloads, schedules and saved edits.' if args.purge else
          'Keep Docker, host management records, workloads, schedules and historical saved edits.')
    if info(ENFORCEMENT):
        print('Keep networkless authorization, systemd protection and recovery records at', ENFORCEMENT)
    for path in [Path('/etc/crontab'), *Path('/etc/cron.d').glob('*'),
                 *Path('/var/spool/cron/crontabs').glob('*')]:
        if info(path) and stat.S_ISREG(path.lstat().st_mode) and re.search(
                rb'^[ \t]*[^#\s].*docker-(kit|backup|restore|cleanup|monitor)\b', path.read_bytes(), re.M):
            print('Review operator schedules in', ascii(str(path)))
    if args.dry_run:
        return
    if reset:
        answer = args.confirm_stack_root
        if answer is None and not args.yes and sys.stdin.isatty():
            answer = input(f'Type {reset} to acknowledge the discovery reset: ').strip()
        require(answer == reset, f'Review the root change. For automation include --confirm-stack-root {reset}.')
    elif args.confirm_stack_root:
        raise ValueError('No matching non-default stack root to confirm.')
    authorize(args, modified, targets)
    require(args.yes or ask('Type uninstall to proceed: ') == 'uninstall', 'Uninstall cancelled.')
    # Recheck the entire approved set after the prompt, before the first deletion.
    for path, expected in targets.items():
        directory(path.parent)
        require(read(path) == expected, f'Concurrent change at {path}. Review removal again.')
    if release:
        retire('apply')
    for path, expected in targets.items():
        if expected is not None:
            path.unlink()
    for path in (LIB, FIXED['standards/rules.json'].parent, TOOLS, STATE):
        try:
            path.rmdir()
        except OSError:
            pass


def configure(content, initial):
    # Import exactly the selected module after approval, without adding a
    # writable checkout, installed module directory or application to sys.path.
    import types
    config = types.ModuleType('config')
    exec(compile(content, 'config.py', 'exec'), config.__dict__)
    if initial:
        return config.initialize()
    else:
        return config.load()


def engine_present():
    return (shutil.which('docker') or shutil.which('dockerd')
            or any(info(Path(name)) for name in ['/run/docker.sock', '/etc/systemd/system/docker.service',
                                                 '/usr/lib/systemd/system/docker.service']))


def doctor(args, issues, current, modified, missing, pending):
    managed = bool(info(HOST / 'identity'))
    host = 'managed' if managed else 'unmanaged' if engine_present() else 'absent'
    detail = ''
    config = 'passed'
    if pending or (LIB / 'config.py') in modified or 'lib/config.py' not in current:
        config = 'unchecked'
        issues.append('Host configuration unchecked. Repair installer files first.')
    else:
        try:
            configure(current['lib/config.py'], False)
        except (ValueError, OSError, ImportError) as exc:
            config = 'review'
            issues.append(f'Check {CONFIG}: {exc}')
    status = 'absent'
    network = 'managed' if info(STATE/'network.json') else 'independent'
    checks = dict(details=[], limitations=[], issues=[])
    if host != 'absent' or network == 'managed' or info(HOST) or info(ENFORCEMENT):
        status = 'unchecked'
        needed = {'bin/docker-kit', 'lib/engine_safety.py', 'lib/engine.py', 'lib/engine_network.py',
                  'lib/engine_policy.py', 'lib/networkless.py', 'lib/native.py'}
        if pending or modified or not needed <= current.keys():
            checks['issues'].append('Engine checks unavailable. Repair Docker Kit first.')
        else:
            try:
                check = subprocess.run(['/bin/bash', FIXED['bin/docker-kit'], 'engine', 'doctor', '--json'],
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=180)
                result = json.loads(check.stdout)
                for key in checks:
                    checks[key] = result[key]
                status = 'review' if check.returncode else result['assessment']
                if status != 'review':
                    network = result['network']
            except (subprocess.TimeoutExpired, ValueError, KeyError, TypeError, OSError):
                checks['issues'].append('Engine inspection failed. Run docker-kit engine doctor for details.')
    else:
        checks['limitations'].append('Docker absent. Local source inspection remains available.')
    healthy = not issues and not checks['issues'] and status in ('healthy', 'limited', 'absent')
    assessment = 'attention' if not healthy else 'limited' if checks['limitations'] else 'healthy'
    detail = '\n'.join(m for group in checks.values() for m in group)
    if args.json:
        print(json.dumps(dict(schema='docker-kit.doctor/2', healthy=healthy, assessment=assessment,
                              toolkit_issues=issues, missing_packages=missing, configuration=config,
                              engine=host, engine_status=status, engine_detail=detail, network=network,
                              infrastructure=checks), sort_keys=True))
    else:
        print('Docker Kit · Host inspection\n')
        for entry in issues or ['Toolkit commands and prerequisites passed.']:
            print('  ' + ('✗ ' if issues else '✓ ') + entry)
        for prefix, messages in ((' ', checks['details']), ('!', checks['limitations']), ('✗', checks['issues'])):
            for message in messages:
                print(f'  {prefix} {message}')
        print('\n  '+SUMMARY[assessment])
    if args.check or args.json or healthy:
        return int(not healthy)
    if not issues and not (args.repair and info(ENFORCEMENT)):
        if managed and not args.yes and ask('Preview Engine repair? [y/N] ') in ('y', 'yes'):
            subprocess.run([FIXED['bin/docker-kit'], 'engine', 'repair', '--dry-run'], check=True)
        return 1
    if not args.repair and ask('Repair Docker Kit? [y/N] ') not in ('y', 'yes'):
        return 1
    return None


def menu(existing, issues, ledger):
    if not sys.stdin.isatty():
        print('To configure Docker Engine, run sudo docker-kit engine install.')
        return 'tools'
    present = engine_present()
    compose = False
    if os.access('/usr/bin/docker', os.X_OK):
        try:
            with tempfile.TemporaryDirectory() as home:
                compose = subprocess.run(['/usr/bin/docker', '--host', 'unix:///dev/null', 'compose', 'version'], capture_output=True,
                                         env=dict(PATH='/usr/bin:/bin', HOME=home, DOCKER_CONFIG=home),
                                         timeout=10).returncode == 0
        except subprocess.TimeoutExpired:
            pass
    print('  Host              ', ''.join(c for c in platform.node() if c.isprintable()))
    print('  Operating system  ', platform.freedesktop_os_release().get('PRETTY_NAME'))
    print('  Docker Engine     ', 'Detected' if present else 'Not detected')
    print('  Docker Compose    ', 'Detected' if compose else 'Not detected')
    print('  Docker Kit        ', revision(ledger) or ('Earlier or incomplete' if existing else 'Not installed'))
    if existing:
        for issue in issues:
            print(issue)
        print('\n  [1] Update Docker Kit\n  [2] Verify installation\n  [3] Repair installation'
              '\n  [4] Review Docker Engine configuration\n  [5] Uninstall Docker Kit\n  [6] Cancel')
        repairable = ledger and CORE <= ledger['components'].keys()
        default = '3' if issues and repairable else '1' if issues else '2'
        choices = {'1': 'tools', '2': 'verify', '3': 'repair', '4': 'review', '5': 'uninstall'}
    else:
        print('\n  [1] Docker Engine and Docker Kit\n  [2] Docker Engine only'
              '\n  [3] Docker Kit only\n  [4] Cancel')
        default = '3' if present else '1'
        choices = {'1': 'review' if present else 'engine', '2': 'engine-only', '3': 'tools'}
    choice = ask(f'Selection [{default}]: ', default)
    require(choice in choices, 'Cancelled.')
    return choices[choice]


def maintain_policy(args, files, candidate):
    """Host-side recovery also works with no installed commands or usable Docker API."""
    require({'lib/networkless.py', 'lib/engine_policy.py'} <= files.keys(),
            'Use the current bootstrap to recover networkless enforcement.')
    options = ['preview'] if args.dry_run else ['replace'] if args.replace_modified else []
    with tempfile.TemporaryDirectory(dir='/run') as work:
        for name, content in files.items():
            if name.startswith('lib/'):
                (Path(work)/Path(name).name).write_bytes(content)
        result = subprocess.call(['/usr/bin/python3', '-IB', Path(work)/'engine_policy.py',
                                  'repair', candidate['revision'], *options], timeout=150)
        require(not result, 'Check networkless enforcement. Retry with install.sh --repair-networkless.')


def engine_only(args, lock):
    if not args.dry_run:
        prerequisites(missing_packages(ENGINE_PACKAGES))
    options = ['--dry-run'] if args.dry_run else []
    if args.engine_only:
        options.append('--engine-only')
    entry = FIXED['bin/docker-kit'] if Path(__file__) == LIB / 'install.py' else (
        Path(__file__).resolve().parents[1] / 'bin/docker-kit')
    # The streamed bootstrap extracts just its entry points. Use the same
    # validated snapshot for private host checks without installing the toolkit.
    with tempfile.TemporaryDirectory(dir='/run') as work:
        if args.archive:
            files, _ = snapshot(args)
            for name, content in files.items():
                target = Path(work)/name
                target.parent.mkdir(exist_ok=True)
                target.write_bytes(content)
            entry = Path(work)/'bin/docker-kit'
        fcntl.flock(lock, fcntl.LOCK_UN)
        return subprocess.call(['/bin/bash', entry, 'engine', 'install', *options, *args.engine_options])


def run(args, lock):
    checking = args.action == 'update' and args.check
    require(checking or not os.geteuid(), 'Run as root or use update --check.')
    if args.action == 'install':
        print('Docker Kit · Installation', flush=True)
        if args.archive:
            print('  Source        github.com/bobapplemac/docker-kit (main)', flush=True)
        elif args.checkout:
            print('  Source        Local checkout', flush=True)
        if args.repair_networkless:
            maintain_policy(args, *snapshot(args))
            return 0
        if args.engine_only or args.dry_run:
            return engine_only(args, lock)
    for path in {STATE, LIB, Path('/usr/local/sbin'), *(p.parent for p in FIXED.values())}:
        directory(path)
    public = read(RECEIPT)
    if checking:
        require(not info(MARKER), 'Interrupted installation detected. Run doctor or the bootstrap.')
        installed = validate_record(json.loads(public, object_pairs_hook=unique)) if public is not None else {}
        _, candidate = snapshot(args)
        names = installed.get('components', {}).keys() | candidate['components'].keys()
        hashes = {name: digest(value) for name in names if (value := read(destination(name))) is not None}
        report = compare(installed or None, candidate, hashes, missing_packages())
        if args.json:
            print(json.dumps(report, sort_keys=True))
        else:
            preview(report, hashes)
            if not report['update_available']:
                print('Docker Kit is up to date.')
        return 0

    for path in (TOOLS, HOST):
        directory(path)
    ledger, pending = records()
    require(public is None or ledger or pending, 'Orphaned public receipt. Review ownership before installing.')
    old, tracking = legacy()
    owned = ledger.get('components', {})
    started = {**pending.get('retiring', {}), **pending.get('target', {}).get('components', {})}
    current, modified, issues = {}, set(), []
    for name in sorted(owned.keys() | started.keys()):
        path = destination(name)
        value = read(path)
        if value is None:
            issues.append(f'Missing toolkit component {path}.')
            continue
        current[name] = value
        if stat.S_IMODE(path.stat().st_mode) != mode(name):
            issues.append(f'Incorrect permissions at {path}.')
        if digest(value) not in (owned.get(name), started.get(name)):
            modified.add(path)
    for path, (data, allowed) in old.items():
        if digest(data) not in allowed:
            modified.add(path)
    issues.extend(f'Local modifications at {path}.' for path in sorted(modified))
    known = {destination(name) for name in current}
    for folder in (LIB, FIXED['REVISION'].parent):
        if not info(folder):
            continue
        for path in sorted(folder.iterdir()):
            if path in known:
                continue
            require(stat.S_ISREG(path.lstat().st_mode), f'Review unexpected object at {str(path)!a}.')
            if folder == LIB:
                require(path.suffix not in ('.pyc', '.pyo', '.so') and
                        (path.suffix != '.py' or (path.stem not in sys.stdlib_module_names
                         and path.name != 'yaml.py' and read(path) is not None)),
                        f'Review unsafe import shadow at {str(path)!a}.')
            print(f'Warning: unmanaged file {str(path)!a}.', file=sys.stderr)
    if args.action == 'uninstall':
        uninstall(args, current, modified, ledger, pending, old, public)
        return 0

    if info(STATE) and stat.S_IMODE(STATE.stat().st_mode) != 0o755:
        issues.append('Public receipt directory needs mode 0755.')
    if ledger and not CORE <= owned.keys():
        issues.append('Earlier Docker Kit installation. Update with the current bootstrap.')
    if ledger and info(HOST / 'identity'):
        expected_entry = (ledger['components']['bin/docker-kit'] + '\n').encode()
        if read(HOST / 'entry.sha256', 0o600) != expected_entry:
            issues.append('Missing or inconsistent Engine entry checksum.')
    if pending:
        issues.append('Interrupted installation detected.')
    if old or tracking:
        issues.append('Migrate previous /usr/local/sbin toolkit commands. Review operator schedules.')
    if not ledger:
        issues.append('No installation record.')
    elif public != read(LEDGER) or stat.S_IMODE(RECEIPT.stat().st_mode) != 0o644:
        issues.append('Missing or inconsistent public receipt.')
    missing = missing_packages()
    if missing:
        issues.append('Missing prerequisites: ' + ', '.join(missing))
    operation = 'tools'
    if args.action == 'doctor' and not ledger and not pending:
        raise ValueError('Missing integrity record. Review ownership before installing.')
    if args.action == 'doctor' and not args.checking_again:
        result = doctor(args, issues, current, modified, missing, pending)
        if result is not None:
            return result
        args.checking_again = True
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return run(args, lock)
    if args.action == 'install':
        if args.with_engine:
            operation = 'engine'
        elif not args.tools_only:
            operation = menu(bool(ledger or pending or old or tracking), issues, ledger)
            if operation == 'engine-only':
                args.engine_only = True
                return engine_only(args, lock)
            if operation == 'uninstall':
                uninstall(args, current, modified, ledger, pending, old, public)
                return 0
            if operation == 'repair':
                args.action = 'doctor'
                args.repair = True
            if operation == 'review' and (ledger or pending or old or tracking):
                require(not issues, 'Complete toolkit repair before Engine review.')
                return engine_action(args, lock, operation)
            if operation == 'verify':
                fcntl.flock(lock, fcntl.LOCK_SH)
                args.check = True
                return doctor(args, issues, current, modified, missing, pending)
    # A missing HTTPS client cannot fetch its own replacement.
    transport = [pkg for pkg in missing if pkg in ('curl', 'ca-certificates')]
    if transport and not (args.archive or args.checkout):
        require(args.yes or ask('Install missing HTTPS prerequisites? [y/N] ') in ('y', 'yes'),
                'Review the missing curl or CA package.')
        prerequisites(transport)
        missing = missing_packages()
    if args.action == 'doctor':
        files, candidate = repair_source(args, current, ledger, pending)
    else:
        files, candidate = snapshot(args)
    # Preserve only verified installation hashes across retries. Approval
    # to retire an edit must not authorize a later rollback to overwrite it.
    retired = {name: value for name, value in {**owned, **started}.items() if name not in files}
    for name in files.keys() - owned.keys() - started.keys():
        path = destination(name)
        value = read(path)
        if value is not None:
            modified.add(path)
            current[name] = value
    hashes = {name: digest(data) for name, data in current.items()}
    report = compare(ledger, candidate, hashes, missing)
    service_policy = False
    if info(ENFORCEMENT):
        if args.action == 'doctor':
            service_policy = True
        elif ledger and 'lib/engine_policy.py' in owned:
            # The independent publication may have been interrupted after the
            # toolkit ledger committed. Never execute an unchecked local helper.
            service_policy = bool(issues or report['update_available']) or subprocess.run(
                ['/usr/bin/python3', '-IB', LIB/'engine_policy.py', 'matches'],
                stderr=subprocess.DEVNULL, timeout=15).returncode != 0
    if service_policy:
        print('Also verify and service the existing networkless authorization component. Keep Docker running.')
    report['retired_components'] = sorted(retired)
    authorize(args, modified, {destination(name) for name in retired} | old.keys())
    preview(report, current)
    for issue in issues:
        if not issue.startswith(('Missing toolkit component', 'No installation record')):
            print(issue)
    interactive_refresh = sys.stdin.isatty() and (ledger or pending or old or tracking)
    if (args.action != 'install' or interactive_refresh) and (issues or report['update_available'] or service_policy):
        require(args.yes or ask('Apply the proposed toolkit changes? [y/N] ') in ('y', 'yes'),
                'Cancelled. Review changes or use --yes.')
    prerequisites(missing)
    creating = not ledger and not info(CONFIG)
    configure(files['lib/config.py'], not ledger)
    if creating and info(CONFIG):
        print('Created', CONFIG)
    if issues or report['update_available']:
        for path in {STATE, LIB, *(p.parent for p in FIXED.values())}:
            if not info(path):
                path.mkdir(parents=True, exist_ok=True)
                path.chmod(0o755)
        if stat.S_IMODE(STATE.stat().st_mode) != 0o755:
            STATE.chmod(0o755)
        TOOLS.mkdir(mode=0o700, exist_ok=True)
        publish(files, candidate, current, old, tracking, retired)
    else:
        print('Docker Kit is up to date.')
    if service_policy:
        maintain_policy(args, files, candidate)
    if args.action == 'doctor':
        args.check = True
        fcntl.flock(lock, fcntl.LOCK_SH)
        return doctor(args, [], files, {}, [], {})
    return engine_action(args, lock, operation)


def engine_action(args, lock, operation):
    fcntl.flock(lock, fcntl.LOCK_UN)
    entry = FIXED['bin/docker-kit']
    if operation == 'review':
        if info(HOST / 'identity'):
            return subprocess.call([entry, 'engine', 'doctor'])
        if engine_present():
            result = subprocess.call([entry, 'engine', 'doctor'])
            if info(ENFORCEMENT):
                if result:
                    return result
                args.engine_options = ['--profile', 'networkless']
            print('Review the following plan before adopting Docker Engine.', flush=True)
        result = subprocess.call([entry, 'engine', 'install', '--dry-run', *args.engine_options])
        if result or ask('Proceed with Engine configuration? [y/N] ') not in ('y', 'yes'):
            return result
        operation = 'engine'
    if operation == 'engine':
        return subprocess.call([entry, 'engine', 'install', *args.engine_options])
    return 0


def main():
    parser = argparse.ArgumentParser(prog='docker-kit', allow_abbrev=False)
    parser.set_defaults(checking_again=False, check=False, json=False, yes=False, repair=False, archive=None,
                        checkout=None, dry_run=False, purge=False, confirm_stack_root=None, engine_options=[])
    commands = parser.add_subparsers(dest='action', required=True)
    install = commands.add_parser('install', allow_abbrev=False)
    install.add_argument('--checkout', type=Path)
    install.add_argument('--archive', type=Path)
    install.add_argument('--tools-only', action='store_true')
    install.add_argument('--with-engine', action='store_true')
    install.add_argument('--repair-networkless', action='store_true')
    for flag in ('--engine-only', '--uninstall', '--purge', '--yes', '--dry-run'):
        install.add_argument(flag, action='store_true')
    install.add_argument('options', nargs='*')
    for name in ('update', 'doctor'):
        cmd = commands.add_parser(name, allow_abbrev=False)
        cmd.add_argument('--check', action='store_true')
        cmd.add_argument('--json', action='store_true')
        cmd.add_argument('--yes', action='store_true')
        if name == 'doctor':
            cmd.add_argument('--repair', action='store_true')
    remove = commands.add_parser('uninstall', allow_abbrev=False)
    remove.add_argument('--dry-run', action='store_true')
    remove.add_argument('--purge', action='store_true')
    remove.add_argument('--confirm-stack-root')
    remove.add_argument('--yes', action='store_true')
    for cmd in commands.choices.values():
        cmd.add_argument('--replace-modified', action='store_true')
    args = parser.parse_args()
    if args.replace_modified and (args.check or args.json or args.dry_run or
                                  args.action == 'doctor' and not args.repair or
                                  args.action == 'install' and args.engine_only):
        parser.error('Use --replace-modified only for explicit toolkit changes.')
    if args.action == 'install':
        args.engine_options = args.options
        if args.uninstall:
            args.action = 'uninstall'
    if ((args.json and args.action == 'update' and not args.check)
            or (args.check or args.json) and (args.yes or args.repair)
            or args.action == 'doctor' and args.yes and not args.repair):
        parser.error('Use --json for checks and --yes for update, doctor --repair or uninstall.')
    shared = args.check or args.json or args.dry_run or args.action == 'doctor'
    lock = os.open('/var/lib', os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        return run(args, lock)
    finally:
        os.close(lock)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except BlockingIOError:
        message = 'Another Docker Kit operation is running. Retry after it finishes.'
        if '--json' in sys.argv:
            print(json.dumps({'error': message}))
            sys.exit(1)
        sys.exit(f'docker-kit: {message}')
    except KeyboardInterrupt:
        sys.exit('Cancelled. Rerun install.sh if interrupted.')
    except (ValueError, TypeError, SyntaxError, OSError, EOFError, ImportError, tarfile.TarError,
            subprocess.SubprocessError) as exc:
        if '--json' in sys.argv:
            print(json.dumps({'error': str(exc)}))
        else:
            print(f'docker-kit: {exc}', file=sys.stderr)
        sys.exit(1)
