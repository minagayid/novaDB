"""Rate limiting behind a tunnel or reverse proxy.

The limiter used to key on the socket peer only. Behind a tunnel every request
arrives from the connector, so every user shared one bucket and the per-client
limit silently became a global one. These tests pin the two behaviours that
matter: a forwarded header is believed only when the peer is a trusted proxy,
and a global ceiling still exists so one client cannot saturate the box.
"""

import http.client
import ipaddress
import json
import threading
from contextlib import contextmanager

import pytest

from novadb import Engine
from novadb.server import NovaHandler, ThreadingHTTPServer, _parse_trusted_proxies


def _post(port, headers=None):
    payload = json.dumps({"sql": "SHOW TABLES"}).encode()
    base = {"Content-Type": "application/json"}
    base.update(headers or {})
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    connection.request("POST", "/query", payload, base)
    response = connection.getresponse()
    response.read()
    status = response.status
    connection.close()
    return status


@contextmanager
def _serving(per_client, trusted=(), global_limit=None):
    NovaHandler.engine = Engine()
    NovaHandler.token = None
    NovaHandler.identity_store = None
    NovaHandler.max_body_bytes = 1_048_576
    NovaHandler.requests_per_minute = per_client
    NovaHandler.global_requests_per_minute = global_limit
    NovaHandler.trusted_proxies = tuple(ipaddress.ip_network(item, strict=False) for item in trusted)
    NovaHandler._request_windows.clear()
    NovaHandler._global_window.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), NovaHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        NovaHandler.trusted_proxies = ()
        NovaHandler.global_requests_per_minute = None
        NovaHandler._request_windows.clear()
        NovaHandler._global_window.clear()


def test_spoofed_forwarded_header_does_not_buy_a_bucket():
    # No trusted proxies: the header is untrusted input and must be ignored,
    # otherwise any client could reset its own limit by inventing an address.
    with _serving(per_client=2) as port:
        assert _post(port, {"X-Forwarded-For": "1.1.1.1"}) == 200
        assert _post(port, {"X-Forwarded-For": "1.1.1.2"}) == 200
        assert _post(port, {"X-Forwarded-For": "1.1.1.3"}) == 429


def test_trusted_proxy_keys_each_client_separately():
    with _serving(per_client=2, trusted=("127.0.0.1/32",)) as port:
        assert _post(port, {"X-Forwarded-For": "9.9.9.9"}) == 200
        assert _post(port, {"X-Forwarded-For": "9.9.9.9"}) == 200
        assert _post(port, {"X-Forwarded-For": "9.9.9.9"}) == 429
        # A different client behind the same proxy is unaffected.
        assert _post(port, {"X-Forwarded-For": "8.8.8.8"}) == 200


def test_forwarded_chain_counts_the_real_client_not_a_spoofed_prefix():
    # A client controls everything to the left of the hop the proxy appended, so a
    # fake prefix must not buy it a fresh bucket.
    with _serving(per_client=1, trusted=("127.0.0.1/32",)) as port:
        assert _post(port, {"X-Forwarded-For": "1.2.3.4"}) == 200
        assert _post(port, {"X-Forwarded-For": "9.9.9.9, 1.2.3.4"}) == 429


def test_trusted_proxy_skips_its_own_hops():
    # When the chain contains our own proxies, the client is the nearest hop that
    # is not one of them, whatever they append behind it.
    with _serving(per_client=1, trusted=("127.0.0.1/32", "10.0.0.0/8")) as port:
        assert _post(port, {"X-Forwarded-For": "1.2.3.4, 10.0.0.7"}) == 200
        assert _post(port, {"X-Forwarded-For": "1.2.3.4, 10.0.0.9"}) == 429
        # A genuinely different client still gets its own bucket.
        assert _post(port, {"X-Forwarded-For": "5.6.7.8, 10.0.0.7"}) == 200


def test_cf_connecting_ip_wins_over_forwarded_for():
    with _serving(per_client=1, trusted=("127.0.0.1/32",)) as port:
        assert _post(port, {"CF-Connecting-IP": "5.5.5.5"}) == 200
        assert _post(port, {"CF-Connecting-IP": "5.5.5.5", "X-Forwarded-For": "6.6.6.6"}) == 429
        assert _post(port, {"CF-Connecting-IP": "7.7.7.7"}) == 200


def test_garbage_forwarded_header_falls_back_to_peer():
    with _serving(per_client=1, trusted=("127.0.0.1/32",)) as port:
        assert _post(port, {"X-Forwarded-For": "not-an-address"}) == 200
        assert _post(port, {"X-Forwarded-For": "also-not-an-address"}) == 429


def test_global_ceiling_caps_every_client():
    # Per-client limits alone let many clients saturate the box together.
    with _serving(per_client=100, trusted=("127.0.0.1/32",), global_limit=3) as port:
        assert _post(port, {"X-Forwarded-For": "1.0.0.1"}) == 200
        assert _post(port, {"X-Forwarded-For": "1.0.0.2"}) == 200
        assert _post(port, {"X-Forwarded-For": "1.0.0.3"}) == 200
        assert _post(port, {"X-Forwarded-For": "1.0.0.4"}) == 429


def test_parse_trusted_proxies_rejects_garbage():
    assert _parse_trusted_proxies(None) == ()
    assert _parse_trusted_proxies("  ") == ()
    parsed = _parse_trusted_proxies("127.0.0.1/32, 10.0.0.0/8")
    assert len(parsed) == 2
    with pytest.raises(ValueError):
        _parse_trusted_proxies("10.0.0.0/8, nonsense")
