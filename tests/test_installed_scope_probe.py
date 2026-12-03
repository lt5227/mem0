"""Safety regressions for the disposable installed-client transport probe."""

import importlib.util
from pathlib import Path

import pytest


@pytest.fixture
def probe():
    path = Path(__file__).resolve().parents[1] / 'scripts/probe_installed_scope_clients.py'
    spec = importlib.util.spec_from_file_location('installed_probe_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_probe_refuses_to_cleanup_a_real_user(probe):
    class Never:
        def request(self, *args, **kwargs):
            pytest.fail('a non-probe user must never reach the service')
    with pytest.raises(ValueError, match='probe user'):
        probe.cleanup_user(Never(), 'lilei', {'project-a', 'project-b'})


def test_cleanup_validates_the_entire_inventory_before_any_delete(probe):
    user = 'installed-probe-user-random'
    calls = []
    class Service:
        def request(self, method, path, body=None, query=None):
            calls.append(method)
            assert method == 'GET'
            return {'results': [{'id': 'safe', 'user_id': user, 'scope': 'project',
                                 'metadata': {'project_id': 'project-a'}},
                                {'id': 'unsafe', 'user_id': 'someone-else', 'scope': 'project',
                                 'metadata': {'project_id': 'project-b'}}]}
    with pytest.raises(RuntimeError, match='outside'):
        probe.cleanup_user(Service(), user, {'project-a', 'project-b'})
    assert calls == ['GET']


def test_cleanup_is_user_and_project_scoped_then_confirms_zero_remaining(probe):
    user = 'installed-probe-user-random'
    rows = [{'id': 'one', 'user_id': user, 'scope': 'project', 'metadata': {'project_id': 'project-a'}}]
    class Service:
        def request(self, method, path, body=None, query=None):
            assert query['user_id'] == user
            if method == 'DELETE':
                assert query['scope'] == 'project' and query['project_id'] == 'project-a'
                rows.clear()
                return {}
            return {'results': rows.copy()}
    assert probe.cleanup_user(Service(), user, {'project-a', 'project-b'}) == ['one']


def test_probe_endpoint_rejects_embedded_credentials_and_query_redirection(probe):
    assert probe.normalize_endpoint('http://127.0.0.1:18888/') == 'http://127.0.0.1:18888'
    for endpoint in ('file:///tmp/mem0', 'http://secret@127.0.0.1:8888', 'http://127.0.0.1:8888?target=elsewhere'):
        with pytest.raises(ValueError):
            probe.normalize_endpoint(endpoint)
