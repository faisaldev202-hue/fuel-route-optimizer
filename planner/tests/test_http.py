import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from planner import http
from planner.exceptions import UpstreamServiceError


@pytest.fixture
def bad_gateway():
    """A local server that answers every request with 502, counting the attempts."""
    attempts = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            attempts.append(self.path)
            self.send_response(502)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/", attempts
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize(("retry", "expected_attempts"), [(True, 2), (False, 1)], ids=["retry", "no-retry"])
def test_gateway_errors_are_retried_once_unless_retries_are_off(bad_gateway, retry, expected_attempts):
    url, attempts = bad_gateway

    with pytest.raises(UpstreamServiceError):
        http.get_json("test", url, {}, retry=retry)

    assert len(attempts) == expected_attempts
