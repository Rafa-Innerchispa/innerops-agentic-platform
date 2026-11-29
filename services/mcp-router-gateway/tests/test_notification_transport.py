"""Real HTTP regressions for the strict SDK handshake; no production endpoints."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from types import SimpleNamespace
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from mcp_router_gateway.backend import JsonRpcBackendClient
from mcp_router_gateway.errors import BackendError
from mcp_router_gateway.router import RouterReply
from mcp_router_gateway.server import RouterHttpHandler


@contextmanager
def serve(handler):
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/mcp'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def backend_handler(status, body):
    class Backend(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            self.send_response(status)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    return Backend


@pytest.mark.parametrize('method', ['notifications/initialized', 'notifications/cancelled'])
def test_backend_accepts_empty_202_for_notifications(method):
    with serve(backend_handler(202, b'')) as url:
        result = JsonRpcBackendClient(url).request({'jsonrpc':'2.0', 'method':method})
        assert result.payload == {}


@pytest.mark.parametrize('payload', [
    {'jsonrpc':'2.0', 'id':1, 'method':'initialize'},
    {'jsonrpc':'2.0', 'id':2, 'method':'tools/list'},
    {'jsonrpc':'2.0', 'id':None, 'method':'notifications/initialized'},
])
def test_empty_202_does_not_hide_missing_rpc_responses(payload):
    with serve(backend_handler(202, b'')) as url:
        with pytest.raises(BackendError, match='non-JSON'):
            JsonRpcBackendClient(url).request(payload)


def test_non_json_200_still_fails_for_notifications():
    with serve(backend_handler(200, b'not json')) as url:
        with pytest.raises(BackendError, match='non-JSON'):
            JsonRpcBackendClient(url).request({'jsonrpc':'2.0', 'method':'notifications/initialized'})


class StubRouter:
    config = SimpleNamespace(auth_mode='oauth_passthrough', bearer_token='',
                             public_url='https://example.invalid/mcp', oauth_resource='https://example.invalid/mcp')

    def __init__(self):
        self.calls = []

    def handle_with_session(self, payload, **kwargs):
        self.calls.append((payload, kwargs))
        response = {'jsonrpc':'2.0', 'result':{}}
        if 'id' in payload:
            response['id'] = payload['id']
        return RouterReply(response, session_id='test-session')


def router_handler(router):
    class Handler(RouterHttpHandler):
        pass
    Handler.router = router
    return Handler


@pytest.mark.parametrize('accept', ['application/json', 'application/json, text/event-stream'])
def test_http_notification_returns_202_without_body_or_content_type(accept):
    router = StubRouter()
    with serve(router_handler(router)) as url:
        notification = {'jsonrpc':'2.0', 'method':'notifications/initialized'}
        request = Request(url, data=json.dumps(notification).encode(), headers={
            'Content-Type':'application/json', 'Accept':accept, 'Authorization':'Bearer test-only',
            'Mcp-Session-Id':'test-session'})
        with urlopen(request, timeout=2) as response:
            assert response.status == 202
            assert response.read() == b''
            assert response.headers.get('Content-Type') is None
            assert response.headers.get('Mcp-Session-Id') == 'test-session'
        assert router.calls == [(notification, {'session_id':'test-session','authorization':'Bearer test-only'})]


def test_notification_without_authorization_still_gets_401():
    router = StubRouter()
    with serve(router_handler(router)) as url:
        request = Request(url, data=b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
                          headers={'Content-Type':'application/json'})
        with pytest.raises(HTTPError) as error:
            urlopen(request, timeout=2)
        assert error.value.code == 401
        assert router.calls == []


def test_rpc_request_keeps_its_id_and_normal_json_result():
    router = StubRouter()
    with serve(router_handler(router)) as url:
        request = Request(url, data=b'{"jsonrpc":"2.0","id":42,"method":"tools/list"}',
                          headers={'Content-Type':'application/json','Authorization':'Bearer test-only'})
        with urlopen(request, timeout=2) as response:
            assert response.status == 200
            assert json.load(response) == {'jsonrpc':'2.0','id':42,'result':{}}
