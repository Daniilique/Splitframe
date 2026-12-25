"""Tests for the PC's TLS identity, pairing, and the TLS channel the host streams over."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import socket
import ssl
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import splitframe_host as h
import splitframe_security as sec


class CurveTest(unittest.TestCase):
    def test_keys_are_on_the_curve_and_signatures_verify(self):
        d, public = sec.generate_key()
        self.assertTrue(sec.on_curve(public))
        signature = sec.sign(d, b"splitframe")
        self.assertTrue(sec.verify(public, b"splitframe", signature))
        self.assertFalse(sec.verify(public, b"splitframf", signature))
        other = sec.generate_key()[1]
        self.assertFalse(sec.verify(other, b"splitframe", signature))

    def test_der_integers_are_minimal_and_positive(self):
        self.assertEqual(sec._int(0), b"\x02\x01\x00")
        self.assertEqual(sec._int(127), b"\x02\x01\x7f")
        self.assertEqual(sec._int(128), b"\x02\x02\x00\x80")
        self.assertEqual(sec._int(256), b"\x02\x02\x01\x00")

    def test_oid_encoding(self):
        self.assertEqual(sec._oid("1.2.840.10045.2.1").hex(), "06072a8648ce3d0201")


class IdentityTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_certificate_works_with_openssl_and_verifies(self):
        identity = sec.Identity(self.dir)
        self.assertTrue(identity.created)
        server = identity.server_context()
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client.check_hostname = False
        client.load_verify_locations(identity.cert_path)  # checks the self-signature
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)

        def serve():
            conn, _ = listener.accept()
            tls = server.wrap_socket(conn, server_side=True)
            tls.sendall(b"hi")
            tls.close()

        threading.Thread(target=serve, daemon=True).start()
        with client.wrap_socket(socket.create_connection(listener.getsockname())) as tls:
            self.assertEqual(tls.recv(2), b"hi")
            self.assertEqual(sec.fingerprint(tls.getpeercert(True)), identity.fingerprint)
        listener.close()

    def test_identity_is_kept(self):
        first = sec.Identity(self.dir)
        again = sec.Identity(self.dir)
        self.assertFalse(again.created)
        self.assertEqual(first.fingerprint, again.fingerprint)
        self.assertEqual(len(first.fingerprint), 64)


class PairingsTest(unittest.TestCase):
    def test_add_check_remove_and_persist(self):
        path = os.path.join(tempfile.mkdtemp(), "pairings.json")
        pairings = sec.Pairings(path)
        secret = pairings.add("ab" * 8, "Tab")
        self.assertTrue(pairings.check("ab" * 8, secret))
        self.assertFalse(pairings.check("ab" * 8, secret + "x"))
        self.assertFalse(pairings.check("cd" * 8, secret))
        self.assertFalse(pairings.check("ab" * 8, None))
        with open(path) as f:
            self.assertNotIn(secret, f.read())  # only a hash is stored
        reloaded = sec.Pairings(path)
        self.assertTrue(reloaded.check("ab" * 8, secret))
        self.assertEqual([t["name"] for t in reloaded.listing()], ["Tab"])
        self.assertTrue(reloaded.remove("ab" * 8))
        self.assertFalse(sec.Pairings(path).check("ab" * 8, secret))

    def test_pairing_code(self):
        fp = "11" * 32
        code = sec.pairing_code(fp, "ab" * 8, b"t" * 16, b"h" * 16)
        self.assertRegex(code, r"^\d{3} \d{3}$")
        self.assertEqual(code, sec.pairing_code(fp, "ab" * 8, b"t" * 16, b"h" * 16))
        self.assertNotEqual(code, sec.pairing_code("22" * 32, "ab" * 8, b"t" * 16, b"h" * 16))


class TlsChannelTest(unittest.TestCase):
    """The host reads input on one thread while video and audio go out on others."""

    def test_concurrent_reads_and_writes_arrive_intact(self):
        identity = sec.Identity(tempfile.mkdtemp())
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        client_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client_ctx.check_hostname = False
        client_ctx.verify_mode = ssl.CERT_NONE
        received_by_host = bytearray()
        upload = secrets.token_bytes(200_000)

        def host():
            conn, _ = listener.accept()
            channel = h.TlsChannel(conn, identity.server_context())
            channel.settimeout(None)

            def reader():
                while len(received_by_host) < len(upload):
                    data = channel.recv(4096)
                    if not data:
                        return
                    received_by_host.extend(data)

            def writer(tag):
                for seq in range(150):
                    body = secrets.token_bytes(secrets.randbelow(40_000))
                    head = struct.pack(">BHI", tag, seq, len(body)) + hashlib.sha256(body).digest()
                    channel.sendall(head + body)

            threads = [threading.Thread(target=reader)] + [threading.Thread(target=writer, args=(t,)) for t in (1, 2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
            channel.sendall(b"\xff")  # end marker

        threading.Thread(target=host, daemon=True).start()
        # The tablet side reads and writes at once too, so it can't be a plain SSLSocket either
        # (those aren't safe across threads: on Windows that broke this test now and then).
        tls = h.TlsChannel(socket.create_connection(listener.getsockname()), client_ctx, server_side=False)
        tls.settimeout(30)
        threading.Thread(target=tls.sendall, args=(upload,), daemon=True).start()

        def exact(n):
            data = b""
            while len(data) < n:
                chunk = tls.recv(n - len(data))
                self.assertTrue(chunk, "connection closed early")
                data += chunk
            return data

        next_seq = {1: 0, 2: 0}
        while True:
            tag = exact(1)[0]
            if tag == 0xFF:
                break
            seq, length = struct.unpack(">HI", exact(6))
            digest = exact(32)
            body = exact(length)
            self.assertEqual(hashlib.sha256(body).digest(), digest)
            self.assertEqual(seq, next_seq[tag])  # each writer's messages in order, none mixed up
            next_seq[tag] += 1
        self.assertEqual(next_seq, {1: 150, 2: 150})
        self.assertEqual(bytes(received_by_host), upload)
        tls.close()
        listener.close()


class FakeRequests:
    def __init__(self, answer):
        self.answer = answer
        self.codes = []

    def ask(self, name, address, code):
        self.codes.append(code)
        return self.answer


class AuthorizeTest(unittest.TestCase):
    """The handshake after TLS, with a scripted tablet on the other end of a socket pair."""

    def setUp(self):
        self.identity = sec.Identity(tempfile.mkdtemp())
        self.pairings = sec.Pairings(os.path.join(tempfile.mkdtemp(), "pairings.json"))
        self.host_end, self.tablet = socket.socketpair()
        self.tablet.settimeout(5)
        self.addCleanup(self.host_end.close)
        self.addCleanup(self.tablet.close)

    def run_host(self, hello, address, requests):
        result = {}
        thread = threading.Thread(target=lambda: result.setdefault(
            "ok", h.authorize(self.host_end, hello, address, self.identity, self.pairings, requests)))
        thread.start()
        return thread, result

    def line(self):
        return json.loads(h.read_line(self.tablet))

    def test_usb_pairs_at_once_and_the_secret_works_later(self):
        thread, result = self.run_host({"id": "ab" * 8, "name": "Tab"}, "127.0.0.1", FakeRequests(False))
        reply = self.line()
        thread.join()
        self.assertTrue(result["ok"])
        self.assertEqual(reply["status"], "paired")
        thread, result = self.run_host({"id": "ab" * 8, "secret": reply["secret"]}, "192.168.1.5",
                                       FakeRequests(False))
        self.assertEqual(self.line(), {"status": "ok", **h.stream_features()})
        thread.join()
        self.assertTrue(result["ok"])

    def test_clipboard_is_advertised_only_when_sharing_is_on(self):
        with mock.patch.object(h, "CLIPBOARD", None):
            self.assertFalse(h.stream_features()["clipboard"])
        with mock.patch.object(h, "CLIPBOARD", object()):
            self.assertTrue(h.stream_features()["clipboard"])
        self.assertTrue(h.stream_features()["lag_reports"])

    def test_pairing_requests_are_limited(self):
        requests = h.PairingRequests()
        answers = []
        waiting = threading.Thread(target=lambda: answers.append(
            requests.ask("Tab", "192.168.1.5", "123456", timeout=5)))
        waiting.start()
        for _ in range(100):
            if requests.listing():
                break
            time.sleep(0.01)
        self.assertFalse(requests.ask("Tab again", "192.168.1.5", "654321", timeout=5))  # same address
        for i in range(h.PairingRequests.MAX_PENDING - 1):
            threading.Thread(target=requests.ask, args=(f"T{i}", f"192.168.1.{10 + i}", "1", 1),
                             daemon=True).start()
        for _ in range(100):
            if len(requests.listing()) == h.PairingRequests.MAX_PENDING:
                break
            time.sleep(0.01)
        self.assertFalse(requests.ask("One too many", "192.168.1.99", "1", timeout=5))
        requests.answer(requests.listing()[0]["request"], True)
        waiting.join()
        self.assertEqual(answers, [True])

    def wifi_pairing(self, answer, reveal=None):
        nonce = secrets.token_bytes(16)
        requests = FakeRequests(answer)
        hello = {"id": "cd" * 8, "name": "Tab", "commit": sec.commitment(nonce)}
        thread, result = self.run_host(hello, "192.168.1.5", requests)
        reply = self.line()
        self.assertEqual(reply["status"], "pairing")
        self.tablet.sendall((json.dumps({"nonce": (reveal or nonce).hex()}) + "\n").encode())
        final = self.line()
        thread.join()
        return nonce, bytes.fromhex(reply["nonce"]), requests, final, result["ok"]

    def test_wifi_pairing_shows_the_same_code_on_both_sides(self):
        nonce, host_nonce, requests, final, ok = self.wifi_pairing(True)
        self.assertTrue(ok)
        self.assertEqual(final["status"], "paired")
        self.assertEqual(requests.codes, [sec.pairing_code(self.identity.fingerprint, "cd" * 8, nonce, host_nonce)])
        self.assertTrue(self.pairings.check("cd" * 8, final["secret"]))

    def test_wifi_pairing_refused(self):
        *_, final, ok = self.wifi_pairing(False)
        self.assertFalse(ok)
        self.assertEqual(final, {"status": "denied"})
        self.assertEqual(self.pairings.listing(), [])

    def test_a_nonce_that_doesnt_match_the_commitment_is_rejected(self):
        *_, final, ok = self.wifi_pairing(True, reveal=secrets.token_bytes(16))
        self.assertFalse(ok)
        self.assertEqual(final["status"], "error")
        self.assertEqual(self.pairings.listing(), [])

    def test_a_wrong_secret_over_wifi_needs_pairing(self):
        self.pairings.add("ab" * 8, "Tab")
        thread, result = self.run_host({"id": "ab" * 8, "secret": "guess"}, "192.168.1.5", FakeRequests(True))
        self.assertEqual(self.line()["status"], "error")  # no commitment sent, so no pairing either
        thread.join()
        self.assertFalse(result["ok"])

    def test_old_or_odd_hellos_are_refused(self):
        for hello in ({}, {"id": "not hex!"}, {"id": 5}):
            with self.subTest(hello=hello):
                thread, result = self.run_host(hello, "127.0.0.1", FakeRequests(True))
                self.assertEqual(self.line()["status"], "error")
                thread.join()
                self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()
