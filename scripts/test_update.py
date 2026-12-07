"""Isolated update orchestration tests: real Git repos, simulated Docker commands."""
import os
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import tarfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
MOCK = r'''#!/usr/bin/env python3
import io, os, sys, tarfile
args = sys.argv[1:]
with open(os.environ['DOCKER_LOG'], 'a') as f:
    f.write(' '.join(args) + '\n')
fail = os.environ.get('FAIL_PHASE')
if fail == 'build' and args[-1:] == ['build']: sys.exit(7)
if fail == 'backup' and 'pg_dump' in args: sys.exit(8)
if fail == 'migrate' and args[-4:] == ['run', '--rm', '--no-deps', 'migrate']: sys.exit(9)
if fail == 'db-validate' and 'pg_restore' in args: sys.exit(10)
if os.environ.get('OLD_IMAGE_MISSING') == '1' and 'sha256:old-image' in args:
    print('No such image: sha256:old-image', file=sys.stderr); sys.exit(11)
if 'ps' in args: print('old-api')
elif args[:1] == ['inspect']: print('sha256:old-image')
elif 'images' in args: print('[]')
elif 'pg_dump' in args: print('simulated-db')
elif args[:1] == ['cp']:
    assert args[1:] == ['old-api:/data/archive/.', '-'], args
    if fail == 'archive': sys.exit(12)
    if fail == 'archive-invalid':
        sys.stdout.buffer.write(b'not-a-tar-archive'); sys.exit(0)
    if fail == 'archive-partial':
        sys.stdout.buffer.write(b'partial-stream'); sys.exit(13)
    with tarfile.open(fileobj=sys.stdout.buffer, mode='w|') as tf:
        data = b'archived-document'
        info = tarfile.TarInfo('document.txt'); info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
'''


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.origin = self.root / 'origin'
        self.repo = self.root / 'server'
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        mock = self.bin / 'docker'
        mock.write_text(MOCK)
        mock.chmod(0o755)
        self.log = self.root / 'docker.log'
        self.env = dict(os.environ, PATH=f'{self.bin}:{os.environ["PATH"]}', DOCKER_LOG=str(self.log))
        self.git(self.root, 'init', '-b', 'main', str(self.origin))
        self.git(self.origin, 'config', 'user.email', 'test@example.invalid')
        self.git(self.origin, 'config', 'user.name', 'Update test')
        shutil.copy2(ROOT / '一键更新.sh', self.origin)
        (self.origin / '一键部署.sh').write_text('#!/bin/bash\nexit 0\n')
        (self.origin / '.gitignore').write_text('.env\nruntime/\n')
        (self.origin / 'compose.yaml').write_text('services: {}\n')
        (self.origin / 'version.txt').write_text('old')
        self.git(self.origin, 'add', '.')
        self.git(self.origin, 'commit', '-m', 'initial')
        self.git(self.root, 'clone', str(self.origin), str(self.repo))
        (self.repo / '.env').write_text('TEST_ONLY=not-a-secret\n')
        (self.origin / 'version.txt').write_text('new')
        self.git(self.origin, 'commit', '-am', 'next')

    def git(self, path, *args):
        return subprocess.run(['git', '-C', str(path), *args], check=True, capture_output=True, text=True).stdout.strip()

    def update(self, failure='', **environment):
        result = subprocess.run(['bash', './一键更新.sh'], cwd=self.repo,
                                env=dict(self.env, FAIL_PHASE=failure, **environment), capture_output=True, text=True)
        self.output = result.stdout + result.stderr
        self.commands = self.log.read_text() if self.log.exists() else ''
        return result.returncode

    def test_success_orders_backup_before_migration_and_keeps_secrets(self):
        self.assertEqual(self.update(), 0, self.output)
        self.assertEqual((self.repo / 'version.txt').read_text(), 'new')
        backup, = (self.repo / 'runtime/backups').iterdir()
        self.assertTrue((backup / 'COMPLETE').exists())
        self.assertEqual((backup / 'environment.env').stat().st_mode & 0o777, 0o600)
        subprocess.run(['sha256sum', '--check', '--quiet', 'SHA256SUMS'], cwd=backup, check=True)
        self.assertLess(self.commands.index('stop web api worker'), self.commands.index('pg_dump'))
        self.assertLess(self.commands.index('pg_dump'), self.commands.index('cp old-api:/data/archive/. -'))
        self.assertLess(self.commands.index('cp old-api:/data/archive/. -'), self.commands.index('run --rm --no-deps migrate'))
        self.assertLess(self.commands.index('pg_dump'), self.commands.index('run --rm --no-deps migrate'))

    def test_missing_old_api_image_does_not_block_archive_backup(self):
        self.assertEqual(self.update(OLD_IMAGE_MISSING='1'), 0, self.output)
        self.assertNotIn('--volumes-from', self.commands)
        self.assertIn('cp old-api:/data/archive/. -', self.commands)
        backup, = (self.repo / 'runtime/backups').iterdir()
        with tarfile.open(backup / 'archive.tar.gz') as archive:
            self.assertEqual(archive.extractfile('document.txt').read(), b'archived-document')
        self.assertFalse((backup / 'archive.tar.gz.partial').exists())
        self.assertTrue((backup / 'COMPLETE').exists())

    def test_archive_failures_never_complete_or_migrate_and_restart_old_containers(self):
        for phase in ['archive', 'archive-partial', 'archive-invalid']:
            with self.subTest(phase=phase):
                self.log.write_text('')
                self.assertNotEqual(self.update(phase), 0, self.output)
                self.assertIn('start api worker web', self.commands)
                self.assertNotIn('run --rm --no-deps migrate', self.commands)
                self.assertFalse(list((self.repo / 'runtime/backups').glob('*/COMPLETE')))
                self.assertFalse(list((self.repo / 'runtime/backups').glob('*/archive.tar.gz')))
                self.assertTrue(list((self.repo / 'runtime/backups').glob('*/archive.tar.gz.partial')))

    def test_invalid_database_backup_stops_before_copy_and_migration(self):
        self.assertNotEqual(self.update('db-validate'), 0)
        self.assertNotIn('cp old-api:', self.commands)
        self.assertNotIn('run --rm --no-deps migrate', self.commands)
        self.assertIn('start api worker web', self.commands)
        self.assertFalse(list((self.repo / 'runtime/backups').glob('*/COMPLETE')))

    def test_retry_with_source_ahead_keeps_original_deployment_snapshot(self):
        deployed = self.git(self.repo, 'rev-parse', 'HEAD')
        directory = self.repo / 'runtime/deployment'
        directory.mkdir(parents=True)
        (directory / 'commit').write_text(deployed + '\n')
        self.assertNotEqual(self.update('archive'), 0)
        source = self.git(self.repo, 'rev-parse', 'HEAD')
        self.assertNotEqual(source, deployed)
        self.assertEqual((directory / 'commit').read_text().strip(), deployed)
        self.assertEqual(self.update(OLD_IMAGE_MISSING='1'), 0, self.output)
        complete, = (self.repo / 'runtime/backups').glob('*/COMPLETE')
        backup = complete.parent
        self.assertEqual((backup / 'source-commit.txt').read_text().strip(), source)
        self.assertEqual((backup / 'deployed-commit.txt').read_text().strip(), deployed)
        with tarfile.open(backup / 'source.tar.gz') as archive:
            self.assertEqual(archive.extractfile('version.txt').read(), b'old')
        self.assertIn('deployed-commit.txt', (backup / 'SHA256SUMS').read_text())
        self.assertEqual((directory / 'commit').read_text().strip(), source)
        self.assertEqual(len(list((self.repo / 'runtime/backups').iterdir())), 2)

    def test_host_service_drives_real_script_and_persists_success(self):
        spec = importlib.util.spec_from_file_location('update_service', ROOT / 'deploy/update_service.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        updater = module.Updater(self.repo, 'main')

        def wait():
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                state = updater.snapshot()
                if state['job']['status'] != 'running':
                    self.assertEqual(state['job']['status'], 'succeeded', state)
                    return state
                time.sleep(0.01)
            self.fail('updater timed out')

        with patch.dict(os.environ, self.env):
            updater.dispatch({'action': 'check', 'actor_id': 'test-admin'})
            target = wait()['release']['target']
            updater.dispatch({'action': 'update', 'actor_id': 'test-admin', 'target': target})
            state = wait()
        self.assertEqual(state['current'], target)
        self.assertEqual(state['job']['phase'], 'complete')
        self.assertTrue(list((self.repo / 'runtime/backups').glob('*/COMPLETE')))

    def test_build_failure_does_not_stop_services(self):
        self.assertNotEqual(self.update('build'), 0)
        self.assertNotIn('stop web api worker', self.commands)
        self.assertNotIn('pg_dump', self.commands)

    def test_backup_failure_restarts_old_containers_without_migration(self):
        self.assertNotEqual(self.update('backup'), 0)
        self.assertIn('start api worker web', self.commands)
        self.assertNotIn('run --rm --no-deps migrate', self.commands)
        self.assertFalse(list((self.repo / 'runtime/backups').glob('*/COMPLETE')))

    def test_migration_failure_keeps_writers_stopped_and_retains_backup(self):
        self.assertNotEqual(self.update('migrate'), 0)
        self.assertIn('stop web api worker', self.commands)
        self.assertNotIn('start api worker web', self.commands)
        self.assertTrue(list((self.repo / 'runtime/backups').glob('*/COMPLETE')))

    def test_dirty_tree_is_rejected_without_docker(self):
        (self.repo / 'version.txt').write_text('local-edit')
        self.assertNotEqual(self.update(), 0)
        self.assertEqual(self.commands, '')
        self.assertEqual((self.repo / 'version.txt').read_text(), 'local-edit')

    def test_changed_remote_target_is_rejected_before_build_or_stop(self):
        self.assertNotEqual(self.update(XUCHUAN_UPDATE_TARGET='f' * 40, XUCHUAN_UPDATE_BRANCH='main'), 0)
        self.assertNotIn(' build', self.commands)
        self.assertNotIn('stop web api worker', self.commands)
        self.assertEqual((self.repo / 'version.txt').read_text(), 'old')

    def test_wrong_release_branch_is_rejected(self):
        self.assertNotEqual(self.update(XUCHUAN_UPDATE_BRANCH='other'), 0)
        self.assertNotIn('stop web api worker', self.commands)

    def test_running_script_survives_its_own_replacement(self):
        (self.origin / '一键更新.sh').write_text('#!/bin/bash\nexit 42\n')
        self.git(self.origin, 'commit', '-am', 'replace updater in next version')
        self.assertEqual(self.update(), 0, self.output)
        self.assertTrue(list((self.repo / 'runtime/backups').glob('*/COMPLETE')))

    def test_diverged_branch_is_rejected_without_replacing_code(self):
        self.git(self.repo, 'config', 'user.email', 'test@example.invalid')
        self.git(self.repo, 'config', 'user.name', 'Update test')
        (self.repo / 'local.txt').write_text('local')
        self.git(self.repo, 'add', '.')
        self.git(self.repo, 'commit', '-m', 'local change')
        self.assertNotEqual(self.update(), 0)
        self.assertNotIn('stop web api worker', self.commands)
        self.assertEqual((self.repo / 'version.txt').read_text(), 'old')


if __name__ == '__main__':
    unittest.main()
