"""自检的连接检查量到 TLS 握手做完，不是只连上 TCP。不联网：连接、时钟、上下文都传假的。"""
from __future__ import annotations

import socket
import ssl
import unittest
from unittest import mock

import _support  # noqa: F401  把 backend 加进 sys.path

import diagnose


class FakeClock:
    """只会被外部推着走的假时钟。"""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeTLS:
    """握手成功后的假 TLS 套接字：只需要 close。"""

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeSocket:
    """TCP 连上后的假套接字。"""

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeContext:
    """假 SSLContext：记下 server_hostname，按给定秒数推进时钟，或抛出指定异常。"""

    def __init__(self, clock, handshake=0.9, exc=None):
        self.clock = clock
        self.handshake = handshake
        self.exc = exc
        self.hostnames = []
        self.tls = []

    def wrap_socket(self, sock, server_hostname=None):
        self.hostnames.append(server_hostname)
        if self.exc is not None:
            raise self.exc
        self.clock.advance(self.handshake)
        tls = FakeTLS()
        self.tls.append(tls)
        return tls


def fake_connect(clock, tcp=0.001, exc=None):
    """假 TCP 连接：推进 tcp 秒，返回假套接字；给了 exc 就直接抛。"""

    def connect(address, timeout=None):
        assert address[1] == 443, address
        if exc is not None:
            raise exc
        clock.advance(tcp)
        return FakeSocket()

    return connect


class RecordingConnect:
    """假 TCP 连接：记下每次给出的套接字，方便断言它有没有被关掉。"""

    def __init__(self, clock, tcp=0.001, exc=None):
        self.clock = clock
        self.tcp = tcp
        self.exc = exc
        self.sockets = []

    def __call__(self, address, timeout=None):
        assert address[1] == 443, address
        if self.exc is not None:
            raise self.exc
        self.clock.advance(self.tcp)
        sock = FakeSocket()
        self.sockets.append(sock)
        return sock


class TlsConnectTests(unittest.TestCase):
    """socket_connect 真握手、量到握手完成为止。"""

    def test_wrap_socket_gets_the_hostname(self):
        clock = FakeClock()
        context = FakeContext(clock)
        diagnose.socket_connect("management.us-east-1.kiro.dev", clock=clock,
                                connect=fake_connect(clock), context=context)
        self.assertEqual(context.hostnames, ["management.us-east-1.kiro.dev"])

    def test_reports_the_time_including_the_handshake(self):
        clock = FakeClock()
        context = FakeContext(clock, handshake=0.9)
        ok, elapsed = diagnose.socket_connect(
            "management.us-east-1.kiro.dev", clock=clock,
            connect=fake_connect(clock, tcp=0.001), context=context)
        self.assertTrue(ok)
        self.assertGreaterEqual(elapsed, 0.9)
        self.assertTrue(context.tls[0].closed, "握手成功后 TLS 连接要关掉")

    def test_ssl_error_is_not_ok(self):
        clock = FakeClock()
        context = FakeContext(clock, exc=ssl.SSLError("bad certificate"))
        connect = RecordingConnect(clock)
        ok, elapsed = diagnose.socket_connect(
            "management.us-east-1.kiro.dev", clock=clock,
            connect=connect, context=context)
        self.assertFalse(ok)
        self.assertIsInstance(elapsed, float)
        self.assertTrue(connect.sockets[0].closed, "握手失败时那个套接字要关掉")

    def test_handshake_timeout_is_not_ok(self):
        clock = FakeClock()
        context = FakeContext(clock, exc=socket.timeout("timed out"))
        connect = RecordingConnect(clock)
        ok, elapsed = diagnose.socket_connect(
            "management.us-east-1.kiro.dev", clock=clock,
            connect=connect, context=context)
        self.assertFalse(ok)
        self.assertIsInstance(elapsed, float)
        self.assertTrue(connect.sockets[0].closed, "握手超时时那个套接字要关掉")

    def test_connect_oserror_is_not_ok(self):
        clock = FakeClock()
        context = FakeContext(clock)
        ok, elapsed = diagnose.socket_connect(
            "management.us-east-1.kiro.dev", clock=clock,
            connect=fake_connect(clock, exc=OSError("refused")), context=context)
        self.assertFalse(ok)
        self.assertIsInstance(elapsed, float)

    def test_check_network_uses_this_function_by_default(self):
        captured = {}

        def fake_connect_all(targets, connector, attempts, timeout, clock):
            captured["connector"] = connector
            return [[(True, 0.0) for _ in range(attempts)] for _ in targets]

        with mock.patch.object(diagnose, "_connect_all", side_effect=fake_connect_all):
            diagnose.check_network(idc_region="us-east-1")
        self.assertIs(captured["connector"], diagnose.socket_connect)


class DefaultContextTests(unittest.TestCase):
    """不传 context 时自己造的上下文，证书和主机名都照常验。"""

    def test_default_context_is_made_once_and_keeps_the_checks_on(self):
        """只造一个上下文，主机名交给它，验证级别和主机名校验都没被改掉。"""
        clock = FakeClock()
        real_create = ssl.create_default_context
        made = {"contexts": []}

        def create():
            context = real_create()
            made["contexts"].append(context)
            return context

        connect = RecordingConnect(clock)
        with mock.patch.object(diagnose.ssl, "create_default_context",
                               side_effect=create) as factory:
            with mock.patch.object(ssl.SSLContext, "wrap_socket",
                                   autospec=True, return_value=FakeTLS()) as wrapped:
                ok, elapsed = diagnose.socket_connect(
                    "management.us-east-1.kiro.dev", clock=clock, connect=connect)
        self.assertTrue(ok)
        self.assertEqual(factory.call_count, 1, "只造一个上下文")
        self.assertEqual(len(made["contexts"]), 1)
        self.assertEqual(wrapped.call_count, 1)
        self.assertEqual(wrapped.call_args.kwargs.get("server_hostname"),
                         "management.us-east-1.kiro.dev", "主机名要交给握手")
        context = made["contexts"][0]
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED, "证书要照常验")
        self.assertTrue(context.check_hostname, "主机名要照常验")


if __name__ == "__main__":
    unittest.main()