"""Resolver, transport, full-history and failure-recovery contract tests."""
from datetime import timedelta
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from django.test import TestCase, SimpleTestCase, override_settings
from django.utils import timezone

from folio import cloning, storage
from folio.graph_format import identity, node
from folio.models import Repository
from folio.repository_urls import parse_url, repository_path, clone_uri
from .accounts import token_digest
from .models import Account, DesktopSession, DesktopToken
from .repositories import save_repository
from .tests import document


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class ResolutionTests(TestCase):
    def setUp(self):
        self.owner = Account.objects.create_user('Writer', 'writer@example.test', 'pass', mobile='+919111111111')
        self.other = Account.objects.create_user('Other', 'other@example.test', 'pass', mobile='+919111111112')
        self.repo = save_repository(self.owner, {'name': 'Budget 2026', 'public': False})
        self.headers = self.session(self.owner, 'owner-token')

    def session(self, account, token):
        DesktopSession.objects.create(account=account, access=token_digest(token), epoch=account.get_session_auth_hash(),
            access_expires=timezone.now() + timedelta(minutes=15), expires=timezone.now() + timedelta(days=1))
        return {'Authorization': 'Bearer ' + token}

    def resolve(self, path=None, headers=None):
        return self.client.get('/api/clone/resolve/', {'path': path or '/writer/Budget%202026.docver'},
                               headers=headers if headers is not None else self.headers, secure=True)

    def test_personal_casefold_and_legacy(self):
        data = self.resolve('/WRITER/budget%202026.docver').json()
        self.assertEqual(data['repository'], self.repo.pk)
        self.assertEqual(data['canonical_url'], 'https://testserver/Writer/Budget%202026.docver')
        self.assertEqual(data['identity'], str(self.repo.clone_identity))
        self.assertEqual(self.resolve(f'/api/repositories/{self.repo.pk}/').json(), data)
        self.assertIn('no-store', self.resolve()['Cache-Control'])

    def test_organization_resolution(self):
        from .collaboration import save_organization
        org = save_organization(self.owner, {'name': 'Team', 'slug': 'team', 'email': 'team@example.test'})
        repo = save_repository(self.owner, {'name': 'Plan', 'organization': org})
        self.assertEqual(self.resolve('/TEAM/plan.docver').json()['repository'], repo.pk)

    def test_authentication_authorization_expiration_and_deleted(self):
        self.assertEqual(self.resolve(headers={}).status_code, 401)
        other_headers = self.session(self.other, 'other-token')
        self.assertEqual(self.resolve(headers=other_headers).status_code, 404)
        self.repo.public = True
        self.repo.save(update_fields=['public'])
        self.assertEqual(self.resolve(headers=other_headers).status_code, 200)
        self.assertEqual(self.resolve(headers={}).status_code, 401)
        DesktopSession.objects.filter(account=self.other).update(access_expires=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.resolve(headers=other_headers).status_code, 401)
        self.repo.status = 'DELETED'
        self.repo.save(update_fields=['status'])
        self.assertEqual(self.resolve().status_code, 404)

    def test_scoped_credentials_stay_scoped(self):
        token = 'repository-token'
        DesktopToken.objects.create(repository=self.repo, account=self.owner, digest=token_digest(token),
            session_hash=self.owner.get_session_auth_hash(), expires=timezone.now() + timedelta(hours=1))
        headers = {'Authorization': 'Bearer ' + token}
        self.assertEqual(self.resolve(headers=headers).status_code, 200)
        self.assertEqual(self.client.get(f'/api/repositories/{self.repo.pk}/graph/', headers=headers).status_code, 200)
        other = save_repository(self.owner, {'name': 'Another'})
        self.assertEqual(self.resolve(f'/api/repositories/{other.pk}/', headers=headers).status_code, 401)
        DesktopToken.objects.update(expires=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.resolve(headers=headers).status_code, 401)

    def test_rename_stable_identity_and_old_name_unavailable(self):
        original = self.resolve().json()
        save_repository(self.owner, {'name': 'Renamed'}, self.repo.pk)
        self.assertEqual(self.resolve().status_code, 404)
        renamed = self.client.get(f'/api/repositories/{self.repo.pk}/resolve/', headers=self.headers, secure=True).json()
        self.assertEqual(renamed['identity'], original['identity'])
        self.assertEqual(renamed['canonical_url'], 'https://testserver/Writer/Renamed.docver')

    def test_invalid_paths_and_website(self):
        for path in ('/writer/../x.docver', '/writer/%2fetc.docver', '/writer/%252e.docver', '/writer/%00.docver', '/writer/x.docver/extra'):
            self.assertEqual(self.resolve(path).status_code, 400)
        self.client.force_login(self.owner)
        page = self.client.get(f'/repositories/{self.repo.pk}/', secure=True)
        self.assertContains(page, 'https://testserver/Writer/Budget%202026.docver')
        self.assertContains(page, 'docver://clone?')
        self.assertNotContains(page, f'/api/repositories/{self.repo.pk}/')
        self.assertContains(self.client.get('/Writer/Budget%202026.docver', secure=True), 'Copy URL')

    def test_preexisting_unsafe_name_retains_numeric_resolution(self):
        self.repo.name = 'Old/Name'
        self.repo.name_key = 'old/name'
        self.repo.save(update_fields=['name', 'name_key'])
        data = self.resolve(f'/api/repositories/{self.repo.pk}/').json()
        self.assertTrue(data['legacy_only'])
        self.assertEqual(data['canonical_url'], f'https://testserver/api/repositories/{self.repo.pk}/')

    def test_client_resolution_to_authorized_graph(self):
        client = self.client
        class Opener:
            def open(self, request, timeout):
                parts = urlsplit(request.full_url)
                response = client.get(parts.path + ('?' + parts.query if parts.query else ''),
                    headers={'Authorization': request.get_header('Authorization')}, secure=True)
                if response.status_code >= 300:
                    raise HTTPError(request.full_url, response.status_code, 'refused', {}, BytesIO(response.content))
                return BytesIO(response.content)
        with patch('folio.cloning.build_opener', return_value=Opener()), patch('folio.remote.build_opener', return_value=Opener()):
            remote = cloning.resolve('https://testserver/Writer/Budget%202026.docver', 'https://testserver', token='owner-token')
            self.assertIn('refs', json.loads(remote.request('graph/')))
            save_repository(self.owner, {'name': 'New'}, self.repo.pk)
            renamed = cloning.resolve(remote.canonical_url, 'https://testserver', token='owner-token', identity=remote.identity)
            self.assertTrue(renamed.canonical_url.endswith('/New.docver'))
            with self.assertRaisesMessage(ValueError, 'Sign in again'):
                cloning.resolve(renamed.canonical_url, 'https://testserver', token='expired')


class URLTests(SimpleTestCase):
    def test_changed_stable_identity_is_rejected(self):
        old = {'origin': 'https://trusted.test', 'repository': 1, 'identity': str(uuid4())}
        payload = {'version': 1, 'repository': 1, 'identity': str(uuid4()), 'canonical_url': 'https://trusted.test/a/b.docver',
                   'default_branch': 'main', 'api_path': '/api/repositories/1/', 'graph_path': '/api/repositories/1/graph/'}
        opener = Mock()
        opener.open.side_effect = lambda *a, **k: BytesIO(json.dumps(payload).encode())
        with patch('folio.cloning.build_opener', return_value=opener), self.assertRaisesMessage(ValueError, 'changed repository identity'):
            cloning.resolve(payload['canonical_url'], 'https://trusted.test', token='secret', identity=old)

    def test_malicious_urls_never_load_credentials(self):
        bad = ['https://evil.test/a/b.docver', 'https://trusted.test@evil.test/a/b.docver',
            'https://trusted.test/a/b.docver?token=secret', 'https://trusted.test/a/b.docver#token',
            'https://trusted.test/a/%2e%2e.docver', 'https://trusted.test/a/%252f.docver',
            'https://trusted.test/a/%ZZ.docver', 'https://trusted.test:bad/a/b.docver',
            'http://trusted.test/a/b.docver', 'https://trusted.test/a/b.docver\n',
            'https://trusted.test\\@evil.test/a/b.docver']
        with patch('folio.cloning.access') as access:
            for url in bad:
                with self.subTest(url=url), self.assertRaises(ValueError):
                    cloning.resolve(url, 'https://trusted.test')
            access.assert_not_called()

    def test_uri_strictness_and_legacy_scheme(self):
        url = 'https://trusted.test/a/b.docver'
        query = urlencode({'url': url})
        for scheme in ('docver', 'foliohistory'):
            self.assertEqual(clone_uri(scheme + '://clone?' + query, 'https://trusted.test'), url)
        for suffix in ('&url=' + url, '&token=secret', '#fragment'):
            with self.assertRaises(ValueError):
                clone_uri('docver://clone?' + query + suffix, 'https://trusted.test')
        self.assertEqual(repository_path('Writer', 'Budget 2026'), '/Writer/Budget%202026.docver')

    def test_resolution_rejects_redirect_and_foreign_endpoints(self):
        opener = Mock()
        opener.open.side_effect = HTTPError('https://trusted.test', 302, 'redirect', {}, None)
        with patch('folio.cloning.build_opener', return_value=opener), self.assertRaises(ValueError):
            cloning.resolve('https://trusted.test/a/b.docver', 'https://trusted.test', token='secret')
        payload = {'version': 1, 'repository': 1, 'identity': str(uuid4()), 'canonical_url': 'https://trusted.test/a/b.docver',
                   'default_branch': 'main', 'api_path': 'https://evil.test/', 'graph_path': '/api/repositories/1/graph/'}
        opener.open.side_effect = lambda *a, **k: BytesIO(json.dumps(payload).encode())
        with patch('folio.cloning.build_opener', return_value=opener), self.assertRaises(ValueError):
            cloning.resolve('https://trusted.test/a/b.docver', 'https://trusted.test', token='secret')


class CloneTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'destination'
        self.root.mkdir()
        self.settings_override = override_settings(DATA=Path(self.temp.name) / 'store')
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.data = document('Complete history')
        self.digest = storage.digest(self.data)
        self.nodes = {}
        def add(message, parents, files):
            value = node(message, '', timezone.now().isoformat(), parents, files, 'Writer', 'writer@example.test')
            key = identity(value)
            self.nodes[key] = value
            return key
        self.base = add('Base', [], {'Report.docx': self.digest})
        self.left = add('Left', [self.base], {})
        self.right = add('Right', [self.base], {'Report.docx': self.digest})
        self.head = add('Merge', [self.left, self.right], {'Report.docx': self.digest})
        self.graph = {'nodes': dict(reversed(list(self.nodes.items()))), 'refs': {'main': self.head, 'topic': self.right, 'empty': None}}
        self.remote = Mock(canonical_url='https://trusted.test/Writer/Project.docver', default_branch='main')
        self.remote.identity = {'origin': 'https://trusted.test', 'repository': 1, 'identity': str(uuid4())}
        self.remote.request.side_effect = lambda suffix: json.dumps(self.graph).encode() if suffix == 'graph/' else self.data
        self.resolver = patch('folio.cloning.resolve', return_value=self.remote)
        self.resolver.start()
        self.addCleanup(self.resolver.stop)

    def clone(self, **options):
        return cloning.clone(self.root, self.remote.canonical_url, **options)

    def test_complete_history_merge_refs_authors_and_empty_branch(self):
        repo = self.clone()
        self.assertEqual(repo.commit_set.count(), 4)
        self.assertEqual(repo.branch_set.count(), 3)
        self.assertEqual(repo.remote_refs, self.graph['refs'])
        head = repo.commit_set.get(wire_key=self.head)
        self.assertEqual(head.parent_commit.wire_key, self.left)
        self.assertEqual(head.merge_parent.wire_key, self.right)
        self.assertEqual(head.author_name, 'Writer')
        self.assertEqual((self.root / 'Report.docx').read_bytes(), self.data)
        self.assertEqual(repo.remote_identity, self.remote.identity)
        self.assertEqual(sum(c.args[0].startswith('graph/?object=') for c in self.remote.request.call_args_list), 1)

    def test_selected_empty_branch(self):
        repo = self.clone(branch='empty')
        self.assertEqual(repo.active_branch, 'empty')
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(repo.commit_set.count(), 4)

    def test_corrupted_missing_and_cached_corrupted_objects(self):
        for failure in (b'corrupt', ValueError('Missing object')):
            def transfer(suffix):
                if suffix == 'graph/':
                    return json.dumps(self.graph).encode()
                if isinstance(failure, Exception):
                    raise failure
                return failure
            self.remote.request.side_effect = transfer
            with self.assertRaises(ValueError):
                self.clone()
            self.assertFalse(Repository.objects.exists())
            self.assertEqual(list(self.root.iterdir()), [])
        storage.store(self.data)
        storage.blob_path(self.digest).write_bytes(b'bad cache')
        with self.assertRaisesMessage(ValueError, 'verification'):
            self.clone()

    def test_cancellation_and_retry_reuse_verified_objects(self):
        cancel = [False]
        def progress(message):
            if message == 'Preparing working files':
                cancel[0] = True
        with self.assertRaises(cloning.CloneCancelled):
            self.clone(progress=progress, cancelled=lambda: cancel[0])
        self.assertFalse(Repository.objects.exists())
        self.assertEqual(list(self.root.iterdir()), [])
        self.remote.request.reset_mock()
        self.clone()
        self.assertEqual(self.remote.request.call_count, 1)

    def test_existing_destination_and_concurrent_file_are_preserved(self):
        path = self.root / 'keep.txt'
        path.write_text('unrelated')
        with self.assertRaises(ValueError):
            self.clone()
        self.assertEqual(path.read_text(), 'unrelated')
        path.unlink()
        def progress(message):
            if message == 'Installing working files':
                path.write_text('concurrent')
        with self.assertRaises(ValueError):
            self.clone(progress=progress)
        self.assertEqual(path.read_text(), 'concurrent')
        self.assertFalse(Repository.objects.exists())

    def test_network_retry_and_invalid_graph(self):
        self.remote.request.side_effect = [URLError('offline'), json.dumps(self.graph).encode(), self.data]
        self.clone()
        self.assertEqual(self.remote.request.call_count, 3)

    def test_invalid_graph_is_rejected_before_import(self):
        self.graph['refs']['main'] = 'missing'
        with self.assertRaises(ValueError):
            self.clone()
        self.assertFalse(Repository.objects.exists())

    def test_install_failure_rolls_back_database_and_files(self):
        with patch('folio.cloning.install_download', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.clone()
        self.assertFalse(Repository.objects.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_partial_install_failure_removes_only_our_files(self):
        from folio.remote import install_download
        value = node('Two files', '', timezone.now().isoformat(), [],
                     {'Folder/One.docx': self.digest, 'Two.docx': self.digest})
        key = identity(value)
        self.graph = {'nodes': {key: value}, 'refs': {'main': key}}
        count = [0]
        def install(path, data, expected):
            count[0] += 1
            if count[0] == 2:
                (self.root / 'unrelated.txt').write_text('Keep')
                raise OSError('disk full')
            install_download(path, data, expected)
        with patch('folio.cloning.install_download', side_effect=install), self.assertRaises(OSError):
            self.clone()
        self.assertFalse(Repository.objects.exists())
        self.assertEqual([p.name for p in self.root.iterdir()], ['unrelated.txt'])
