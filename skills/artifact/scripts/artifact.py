#!/usr/bin/env python3
"""Task-scoped artifact registry for agents sharing a POSIX host."""

import argparse
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import uuid


LIVE = ('active', 'published', 'archived')
HANDOFF_FIELDS = ('artifact_id', 'project', 'task_id', 'name', 'kind', 'content_hash', 'size_bytes',
                  'description', 'agent', 'harness', 'model', 'run_id', 'created_at', 'supersedes', 'depends_on')
MOUNT = Path('/Volumes/Extended')
CODE = MOUNT / 'UserData/Code'
SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS store (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, project TEXT NOT NULL, task_id TEXT NOT NULL,
    agent TEXT NOT NULL, harness TEXT NOT NULL, model TEXT, session TEXT, worktree TEXT,
    storage TEXT NOT NULL, status TEXT NOT NULL, created_at INTEGER NOT NULL,
    finished_at INTEGER, scratch_ttl_seconds INTEGER NOT NULL, scratch_state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_by_task ON runs(project, task_id);
CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs, name TEXT NOT NULL,
    kind TEXT NOT NULL, status TEXT NOT NULL, created_at INTEGER NOT NULL, description TEXT,
    content_hash TEXT, size_bytes INTEGER, locator TEXT, supersedes TEXT REFERENCES artifacts,
    origin TEXT, deleted_at INTEGER
);
CREATE INDEX IF NOT EXISTS artifacts_by_run ON artifacts(run_id);
CREATE TABLE IF NOT EXISTS dependencies (
    artifact_id TEXT NOT NULL REFERENCES artifacts ON DELETE CASCADE,
    dependency_id TEXT NOT NULL REFERENCES artifacts,
    PRIMARY KEY (artifact_id, dependency_id)
);
CREATE INDEX IF NOT EXISTS dependencies_by_source ON dependencies(dependency_id);
CREATE TABLE IF NOT EXISTS holds (
    artifact_id TEXT NOT NULL REFERENCES artifacts, run_id TEXT NOT NULL REFERENCES runs,
    created_at INTEGER NOT NULL, PRIMARY KEY (artifact_id, run_id)
);
"""


class ArtifactError(Exception):
    pass


def now():
    return int(time.time())


def slug(value):
    if not re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,127}', value):
        raise argparse.ArgumentTypeError('use 1–128 lowercase letters, digits, dots, underscores or hyphens')
    return value


def ttl_seconds(value):
    try:
        hours = Decimal(value)
        if not hours.is_finite() or not 0 <= hours <= Decimal(2**31):
            raise ValueError
        return int(hours * 3600)
    except (InvalidOperation, ValueError):
        raise argparse.ArgumentTypeError('scratch TTL must be a nonnegative number of hours') from None


def filename(value):
    if (not isinstance(value, str) or value in ('', '.', '..') or '/' in value or '\\' in value
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or len(value.encode('utf-8')) > 255):
        raise ArtifactError('artifact name must be a single filename of at most 255 UTF-8 bytes')
    return value


def directory_below(base, parts, *, create=False):
    """Open a managed namespace without following links or switching filesystems."""
    device = base.stat().st_dev
    path = base
    for part in parts:
        path /= part
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_dev != device:
            raise ArtifactError(f'unsafe managed directory: {path}')
    return path


def check_tree(path):
    device = path.lstat().st_dev

    def raise_walk_error(error):
        raise error

    for current, dirs, _ in os.walk(path, followlinks=False, onerror=raise_walk_error):
        for child in dirs:
            entry = Path(current, child)
            info = entry.lstat()
            if stat.S_ISDIR(info.st_mode) and (info.st_dev != device or entry.is_mount()):
                raise ArtifactError(f'mounted directory inside cleanup target: {entry}')


def digest_file(path, destination=None):
    digest = hashlib.sha256()
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ArtifactError(f'expected a regular file: {path}')
        size = 0
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(chunk)
            size += len(chunk)
            if destination is not None:
                destination.write(chunk)
        after = os.fstat(source.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns) or size != before.st_size:
            raise ArtifactError(f'file changed while reading: {path}')
    return digest.hexdigest(), size


@contextmanager
def open_registry(path, *, create, artifact_root=False):
    path = Path(path).expanduser()
    volumes = Path('/Volumes')
    if artifact_root:
        if not path.is_absolute():
            raise ArtifactError('--root requires an absolute directory')
        resolved = path.resolve()
        for candidate in (path, resolved):
            if volumes in candidate.parents:
                mount = volumes / candidate.relative_to(volumes).parts[0]
                if not mount.is_mount():
                    raise ArtifactError(f'artifact volume is not mounted: {mount}')
        if not resolved.is_dir():
            raise ArtifactError(f'artifact root is unavailable: {resolved}')
        root = directory_below(resolved, ('.registry',), create=create)
    else:
        root = path.resolve()
        if root == volumes or volumes in root.parents:
            raise ArtifactError('the legacy registry needs an internal path outside /Volumes')
        if create:
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
    db_path = root / 'registry.sqlite3'
    if not create and not db_path.is_file():
        raise ArtifactError(f'no registry at {root}; first run artifact init')
    if db_path.is_symlink():
        raise ArtifactError(f'registry database is a symbolic link: {db_path}')
    flags = os.O_RDWR | os.O_NOFOLLOW | (os.O_CREAT if create else 0)
    with os.fdopen(os.open(root / '.lock', flags, 0o600), 'rb') as lock:
        # One lock covers database transitions and their filesystem operations.
        fcntl.flock(lock, fcntl.LOCK_EX)
        db = sqlite3.connect(db_path)
        try:
            db.row_factory = sqlite3.Row
            db.executescript(SCHEMA)
            db.execute('INSERT INTO store SELECT ? WHERE NOT EXISTS (SELECT 1 FROM store)', (uuid.uuid4().hex,))
            db.commit()
            yield Registry(root, db, artifact_root=root.parent if artifact_root else None)
        finally:
            db.close()


class Registry:
    def __init__(self, root, db, *, artifact_root=None):
        self.root = root
        self.db = db
        self.artifact_root = artifact_root
        self.store_id = db.execute('SELECT id FROM store').fetchone()['id']

    def run(self, run_id, *, active=False):
        row = self.db.execute('SELECT * FROM runs WHERE run_id = ?', (run_id,)).fetchone()
        if row is None:
            raise ArtifactError(f'unknown run: {run_id}')
        if active and row['status'] != 'active':
            raise ArtifactError(f'run is {row["status"]}: {run_id}')
        return row

    def artifact(self, artifact_id, *, live=False):
        row = self.db.execute('SELECT * FROM artifacts WHERE artifact_id = ?', (artifact_id,)).fetchone()
        if row is None:
            raise ArtifactError(f'unknown artifact: {artifact_id}')
        if live and row['status'] not in LIVE:
            raise ArtifactError(f'artifact is {row["status"]}: {artifact_id}')
        return row

    def backend(self, storage):
        if self.artifact_root is not None:
            return self.artifact_root, ()
        if storage == 'internal':
            return self.root, ('data',)
        code_link = Path.home() / 'code'
        if (not MOUNT.is_mount() or not CODE.is_dir() or not code_link.is_symlink()
                or code_link.resolve() != CODE or CODE.resolve() != CODE
                or CODE.stat().st_dev != MOUNT.stat().st_dev):
            raise ArtifactError(f'SSD unavailable: expected mounted {MOUNT} and ~/code -> {CODE}')
        return CODE, ('.agent-artifacts', self.store_id)

    def task_location(self, run):
        base, prefix = self.backend(run['storage'])
        return base, (*prefix, run['project'], run['task_id'])

    @staticmethod
    def artifact_parts(row):
        return ('outputs' if row['kind'] == 'output' else 'evidence', row['artifact_id'])

    def init(self, args):
        if args.run:
            run = self.run(args.run)
            if ((run['project'], run['task_id'], run['agent']) != (args.project, args.task, args.agent)
                    or (args.storage is not None and args.storage != run['storage'])):
                raise ArtifactError('resume requires the original project, task, agent and storage')
            if run['status'] == 'finished':
                raise ArtifactError('finished runs have ended; start a new run for the task')
        else:
            if args.harness is None:
                raise ArtifactError('a new run requires --harness')
            storage = 'root' if self.artifact_root is not None else args.storage or 'internal'
            self.backend(storage)
            run_id = uuid.uuid4().hex
            with self.db:
                self.db.execute('INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (
                    run_id, args.project, args.task, args.agent, args.harness, args.model,
                    args.session, args.worktree, storage, 'active', now(), None,
                    args.scratch_ttl_hours, 'creating',
                ))
            run = self.run(run_id)
        base, parts = self.task_location(run)
        scratch = directory_below(base, (*parts, 'scratch', run['run_id']),
                                  create=run['scratch_state'] == 'creating')
        with self.db:
            self.db.execute("UPDATE runs SET status = 'active', scratch_state = 'present' WHERE run_id = ?",
                            (run['run_id'],))
        return {**dict(self.run(run['run_id'])), 'task_root': str(scratch.parent.parent), 'scratch': str(scratch)}

    def finish(self, args):
        run = self.run(args.run)
        if args.freeze and run['status'] == 'finished':
            raise ArtifactError('finished runs cannot be frozen')
        status = 'frozen' if args.freeze else 'finished'
        with self.db:
            if run['status'] != status:
                self.db.execute('UPDATE runs SET status = ?, finished_at = ? WHERE run_id = ?', (
                    status, None if args.freeze else now(), args.run,
                ))
        return dict(self.run(args.run))

    def dependencies(self, artifact_id):
        return [row['dependency_id'] for row in self.db.execute(
            'SELECT dependency_id FROM dependencies WHERE artifact_id = ? ORDER BY dependency_id', (artifact_id,)
        )]

    def references(self, artifact_id):
        holds = self.db.execute('SELECT run_id, created_at FROM holds WHERE artifact_id = ? ORDER BY run_id',
                                (artifact_id,))
        dependents = self.db.execute("""
            SELECT a.artifact_id FROM dependencies d JOIN artifacts a USING (artifact_id)
            WHERE d.dependency_id = ? AND a.status != 'deleted' ORDER BY a.artifact_id
        """, (artifact_id,))
        return {'holds': [dict(row) for row in holds], 'dependents': [row['artifact_id'] for row in dependents]}

    def summary(self, row):
        run = self.run(row['run_id'])
        result = dict(row)
        result['origin'] = json.loads(row['origin']) if row['origin'] else None
        result['depends_on'] = self.dependencies(row['artifact_id'])
        result.update({key: run[key] for key in ('project', 'task_id', 'agent', 'harness', 'model', 'session',
                                                 'worktree', 'storage')})
        result['relative_path'] = None if row['locator'] else str(Path(*self.artifact_parts(row), row['name']))
        result['retention_policy'] = 'explicit_archive_and_delete' if row['kind'] == 'output' else 'until_released'
        return result

    def ls(self, args):
        rows = self.db.execute("""
            SELECT a.* FROM artifacts a JOIN runs r USING (run_id)
            WHERE (? IS NULL OR r.project = ?) AND (? IS NULL OR r.task_id = ?)
              AND (? IS NULL OR a.kind = ?) AND (? OR a.status IN ('active', 'published', 'archived'))
            ORDER BY a.created_at, a.rowid
        """, (args.project, args.project, args.task, args.task, args.kind, args.kind, args.all))
        return [self.summary(row) for row in rows]

    def manifest(self, args):
        runs = self.db.execute('SELECT * FROM runs WHERE project = ? AND task_id = ? ORDER BY created_at, rowid',
                               (args.project, args.task)).fetchall()
        if not runs:
            raise ArtifactError(f'unknown task: {args.project}/{args.task}')
        artifacts = self.ls(argparse.Namespace(project=args.project, task=args.task, kind=None, all=True))
        for row in artifacts:
            row.update(self.references(row['artifact_id']))
        return {'version': 1, 'project': args.project, 'task_id': args.task,
                'runs': [dict(row) for row in runs], 'artifacts': artifacts}

    def register(self, args, *, origin=None):
        run = self.run(args.run, active=True)
        name = filename(args.name if args.name is not None else args.file.name if args.file else '')
        if args.ref is not None and (not args.ref.strip() or any(ord(char) < 32 for char in args.ref)):
            raise ArtifactError('provide a nonempty reference without control characters')
        if args.supersedes:
            prior = self.artifact(args.supersedes, live=True)
            prior_run = self.run(prior['run_id'])
            if (args.kind != 'output' or prior['kind'] != 'output' or prior['name'] != name
                    or (prior_run['project'], prior_run['task_id']) != (run['project'], run['task_id'])):
                raise ArtifactError('supersedes must point to an output with the same name in this task')
        artifact_id = origin['artifact_id'] if origin else uuid.uuid4().hex
        final_status = 'published' if args.kind == 'output' else 'active'
        with self.db:
            self.db.execute("""
                INSERT INTO artifacts (artifact_id, run_id, name, kind, status, created_at, description,
                                       locator, supersedes, origin) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (artifact_id, args.run, name, args.kind, 'staging' if args.file else final_status, now(),
                  args.description, args.ref, args.supersedes, json.dumps(origin, ensure_ascii=False) if origin else None))
            for dependency in set(args.depends_on):
                self.artifact(dependency, live=True)
                self.db.execute('INSERT INTO dependencies VALUES (?, ?)', (artifact_id, dependency))
        if args.file is not None:
            row = self.artifact(artifact_id)
            try:
                base, parts = self.task_location(run)
                folder = directory_below(base, (*parts, *self.artifact_parts(row)), create=True)
                with tempfile.NamedTemporaryFile(dir=folder, prefix='.pending-', delete=False) as temp:
                    digest, size = digest_file(args.file, temp)
                    if origin and (digest, size) != (origin['content_hash'], origin['size_bytes']):
                        raise ArtifactError('received file differs from the handoff descriptor')
                    temp.flush()
                    os.fsync(temp.fileno())
                    os.fchmod(temp.fileno(), 0o400)
                os.replace(temp.name, folder / name)
                with self.db:
                    self.db.execute('UPDATE artifacts SET status = ?, content_hash = ?, size_bytes = ? WHERE artifact_id = ?',
                                    (final_status, digest, size, artifact_id))
            except (OSError, sqlite3.Error, ArtifactError) as error:
                try:
                    self.collect_stage(row)
                except (OSError, sqlite3.Error, ArtifactError) as cleanup_error:
                    raise ArtifactError(f'{error}; staged artifact {artifact_id} remains: {cleanup_error}') from error
                raise
        return self.summary(self.artifact(artifact_id))

    def get(self, args):
        row = self.artifact(args.artifact, live=True)
        result = self.summary(row)
        result.update(self.references(args.artifact))
        if row['locator'] is None:
            base, parts = self.task_location(self.run(row['run_id']))
            path = directory_below(base, (*parts, *self.artifact_parts(row))) / row['name']
            if digest_file(path) != (row['content_hash'], row['size_bytes']):
                raise ArtifactError(f'content verification failed: {args.artifact}')
            result['path'] = str(path)
        return result

    def share(self, args):
        row = self.get(args)
        if row['locator'] is not None:
            raise ArtifactError('share describes managed files; use get to retrieve an existing reference')
        if row['origin']:
            return row['origin']
        return {'version': 1, **{key: row[key] for key in HANDOFF_FIELDS}}

    def receive(self, args):
        origin = json.loads(args.descriptor.read_text(encoding='utf-8'))
        run = self.run(args.run, active=True)
        if (not isinstance(origin, dict) or set(origin) != {'version', *HANDOFF_FIELDS}
                or type(origin['version']) is not int or origin['version'] != 1):
            raise ArtifactError('expected a version 1 handoff descriptor')
        if (origin.get('project'), origin.get('task_id')) != (run['project'], run['task_id']):
            raise ArtifactError('handoff descriptor must match the receiving run project and task')
        string_fields = ('artifact_id', 'content_hash', 'agent', 'harness', 'run_id')
        optional_strings = ('description', 'model', 'supersedes')
        if (any(not isinstance(origin[key], str) for key in string_fields)
                or any(origin[key] is not None and not isinstance(origin[key], str) for key in optional_strings)
                or not re.fullmatch(r'[0-9a-f]{32}', origin['artifact_id'])
                or not re.fullmatch(r'[0-9a-f]{64}', origin['content_hash'])
                or type(origin['size_bytes']) is not int or origin['size_bytes'] < 0
                or type(origin['created_at']) is not int
                or not isinstance(origin['depends_on'], list)
                or any(not isinstance(value, str) for value in origin['depends_on'])
                or origin['kind'] not in ('output', 'evidence')):
            raise ArtifactError('invalid handoff descriptor fields')
        artifact_id = origin['artifact_id']
        filename(origin.get('name'))
        existing = self.db.execute('SELECT * FROM artifacts WHERE artifact_id = ?', (artifact_id,)).fetchone()
        if existing and existing['status'] == 'staging' and existing['origin'] and json.loads(existing['origin']) == origin:
            self.collect_stage(existing)
            existing = None
        if existing:
            named = argparse.Namespace(artifact=artifact_id)
            if self.share(named) != origin or digest_file(args.file) != (origin['content_hash'], origin['size_bytes']):
                raise ArtifactError(f'artifact identity or content conflict: {artifact_id}')
            return self.summary(existing)
        return self.register(argparse.Namespace(run=args.run, file=args.file, ref=None, kind=origin['kind'],
                                                name=origin['name'], description=origin.get('description'),
                                                supersedes=None, depends_on=[]), origin=origin)

    def hold(self, args):
        self.artifact(args.artifact, live=True)
        self.run(args.run, active=True)
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO holds VALUES (?, ?, ?)', (args.artifact, args.run, now()))
        return self.references(args.artifact)

    def release(self, args):
        self.artifact(args.artifact)
        self.run(args.run)
        with self.db:
            self.db.execute('DELETE FROM holds WHERE artifact_id = ? AND run_id = ?', (args.artifact, args.run))
        return self.references(args.artifact)

    def archive(self, args):
        self.artifact(args.artifact, live=True)
        with self.db:
            self.db.execute("UPDATE artifacts SET status = 'archived' WHERE artifact_id = ?", (args.artifact,))
        return self.summary(self.artifact(args.artifact))

    def owned_path(self, run, suffix):
        base, parts = self.task_location(run)
        try:
            return directory_below(base, (*parts, *suffix))
        except FileNotFoundError:
            return None

    def remove_owned(self, run, suffix):
        path = self.owned_path(run, suffix)
        if path is not None:
            if not shutil.rmtree.avoids_symlink_attacks:
                raise ArtifactError('this host lacks symlink-safe directory removal')
            check_tree(path)
            shutil.rmtree(path)
        base, parts = self.task_location(run)
        for parent in ((*parts, suffix[0]), parts, parts[:-1]):
            try:
                directory_below(base, parent).rmdir()
            except FileNotFoundError:
                continue
            except OSError as error:
                if error.errno in (errno.ENOTEMPTY, errno.EEXIST):
                    break
                raise

    def collect_stage(self, row):
        self.remove_owned(self.run(row['run_id']), self.artifact_parts(row))
        with self.db:
            self.db.execute('DELETE FROM artifacts WHERE artifact_id = ?', (row['artifact_id'],))

    def remove_artifact(self, row):
        if row['locator'] is None:
            self.remove_owned(self.run(row['run_id']), self.artifact_parts(row))
        with self.db:
            self.db.execute("UPDATE artifacts SET status = 'deleted', deleted_at = ? WHERE artifact_id = ?",
                            (now(), row['artifact_id']))

    def delete(self, args):
        row = self.artifact(args.artifact)
        if row['status'] == 'deleted':
            return {'artifact_id': args.artifact, 'status': 'deleted'}
        if row['status'] == 'staging':
            raise ArtifactError('use task gc to remove an interrupted registration')
        refs = self.references(args.artifact)
        if refs['holds'] or refs['dependents']:
            return {'artifact_id': args.artifact, 'status': 'blocked', **refs}
        if row['kind'] == 'output' and row['status'] not in ('archived', 'deleting'):
            raise ArtifactError('archive the output before requesting its deletion')
        if row['locator'] is None:
            path = self.owned_path(self.run(row['run_id']), self.artifact_parts(row))
            if path is not None and not args.apply:
                check_tree(path)
        if not args.apply:
            return {'artifact_id': args.artifact, 'status': 'candidate', 'locator_only': row['locator'] is not None}
        with self.db:
            self.db.execute("UPDATE artifacts SET status = 'deleting' WHERE artifact_id = ?", (args.artifact,))
        self.remove_artifact(row)
        return {'artifact_id': args.artifact, 'status': 'deleted'}

    def gc(self, args):
        runs = self.db.execute('SELECT * FROM runs WHERE project = ? AND task_id = ? ORDER BY created_at, rowid',
                               (args.project, args.task)).fetchall()
        if not runs:
            raise ArtifactError(f'unknown task: {args.project}/{args.task}')
        results = []
        for run in runs:
            if (run['status'] == 'finished' and run['scratch_state'] != 'deleted'
                    and now() >= run['finished_at'] + run['scratch_ttl_seconds']):
                suffix = ('scratch', run['run_id'])
                result = {'run_id': run['run_id'], 'kind': 'scratch', 'status': 'candidate'}
                try:
                    path = self.owned_path(run, suffix)
                    if path is not None and not args.apply:
                        check_tree(path)
                    if args.apply:
                        self.remove_owned(run, suffix)
                        with self.db:
                            self.db.execute("UPDATE runs SET scratch_state = 'deleted' WHERE run_id = ?", (run['run_id'],))
                        result['status'] = 'deleted'
                except (OSError, ArtifactError) as error:
                    result.update(status='blocked', reason=str(error))
                results.append(result)
            stages = self.db.execute("SELECT * FROM artifacts WHERE run_id = ? AND status IN ('staging', 'deleting')",
                                     (run['run_id'],)).fetchall()
            for row in stages:
                result = {'artifact_id': row['artifact_id'], 'kind': row['status'], 'status': 'candidate'}
                try:
                    refs = self.references(row['artifact_id'])
                    if refs['holds'] or refs['dependents']:
                        result.update(status='blocked', **refs)
                    elif args.apply:
                        if row['status'] == 'staging':
                            self.collect_stage(row)
                        else:
                            self.remove_artifact(row)
                        result['status'] = 'deleted'
                    elif row['locator'] is None:
                        path = self.owned_path(run, self.artifact_parts(row))
                        if path is not None:
                            check_tree(path)
                except (OSError, ArtifactError) as error:
                    result.update(status='blocked', reason=str(error))
                results.append(result)
        return {'project': args.project, 'task_id': args.task, 'applied': args.apply, 'entries': results}


def argument_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    location = parser.add_mutually_exclusive_group()
    location.add_argument('--root', type=Path, help='existing ARTIFACT_ROOT from global AGENTS.md')
    location.add_argument('--store', help='legacy registry directory (or AGENT_ARTIFACT_STORE)')
    commands = parser.add_subparsers(dest='command', required=True)

    def task_args(command):
        command.add_argument('project', type=slug)
        command.add_argument('task', type=slug)

    def apply_args(command):
        apply = command.add_mutually_exclusive_group()
        apply.add_argument('--apply', action='store_true', help='execute the reviewed cleanup')
        apply.add_argument('--dry-run', action='store_true', help='show candidates without removing anything (default)')

    init = commands.add_parser('init', help='start a task run or resume an existing run')
    task_args(init)
    init.add_argument('--agent', required=True)
    init.add_argument('--harness')
    init.add_argument('--model')
    init.add_argument('--session')
    init.add_argument('--worktree')
    init.add_argument('--run', help='resume with this run ID')
    init.add_argument('--storage', choices=('internal', 'ssd'), help='legacy storage backend')
    init.add_argument('--scratch-ttl-hours', type=ttl_seconds, default=0)

    finish = commands.add_parser('finish', help='end a run or freeze it for later recovery')
    finish.add_argument('run')
    finish.add_argument('--freeze', action='store_true')

    for verb, kind in (('record', 'evidence'), ('publish', 'output')):
        command = commands.add_parser(verb, help=f'register a file or existing reference as {kind}')
        command.set_defaults(handler='register', kind=kind, supersedes=None)
        command.add_argument('run')
        source = command.add_mutually_exclusive_group(required=True)
        source.add_argument('--file', type=Path)
        source.add_argument('--ref', help='existing Git revision, authorized delivery link or other locator')
        command.add_argument('--name', help='artifact filename; required for a reference')
        command.add_argument('--description')
        command.add_argument('--depends-on', action='append', default=[], metavar='ARTIFACT_ID')
        if kind == 'output':
            command.add_argument('--supersedes', metavar='ARTIFACT_ID')

    listing = commands.add_parser('ls', help='query registered artifacts')
    listing.add_argument('--project', type=slug)
    listing.add_argument('--task', type=slug)
    listing.add_argument('--kind', choices=('evidence', 'output'))
    listing.add_argument('--all', action='store_true', help='include interrupted and deleted records')

    task_args(commands.add_parser('manifest', help='print a task manifest with provenance and references'))
    for verb, help_text in (
        ('get', 'resolve and verify an artifact'), ('share', 'print a portable managed-file descriptor'),
        ('archive', 'retain an artifact and mark it archived'), ('delete', 'review or remove a specific artifact'),
    ):
        command = commands.add_parser(verb, help=help_text)
        command.add_argument('artifact')
        if verb == 'delete':
            apply_args(command)

    receive = commands.add_parser('receive', help='verify and register a transferred file under its original ID')
    receive.add_argument('run')
    receive.add_argument('--file', required=True, type=Path)
    receive.add_argument('--descriptor', required=True, type=Path)

    for verb in ('hold', 'release'):
        command = commands.add_parser(verb, help=f'{verb.capitalize()} an artifact for a consuming run')
        command.add_argument('artifact')
        command.add_argument('run')

    gc = commands.add_parser('gc', help='review or collect finished task scratch and interrupted operations')
    task_args(gc)
    apply_args(gc)
    return parser


def main():
    parser = argument_parser()
    args = parser.parse_args()
    if args.root is not None and args.command == 'init' and args.storage is not None:
        parser.error('--storage is only available with the legacy registry')
    location = args.root if args.root is not None else args.store
    if location is None:
        location = os.environ.get('AGENT_ARTIFACT_STORE', Path.home() / '.local/share/agent-artifacts')
    try:
        with open_registry(location, create=args.command == 'init', artifact_root=args.root is not None) as registry:
            result = getattr(registry, getattr(args, 'handler', args.command))(args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, sqlite3.Error, ValueError, ArtifactError) as error:
        print(f'artifact: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
