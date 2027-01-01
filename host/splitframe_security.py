"""Splitframe's security: the PC's TLS identity, the tablets paired with it, and the pairing code.

Only the Python standard library is used. It can encrypt (the ssl module) but can't make a key or a
certificate, so this module makes them itself: a P-256 key and a self-signed X.509 certificate, written
as PEM for ssl.SSLContext.load_cert_chain. The tablet doesn't check the certificate against any
authority: it remembers the certificate's SHA-256 fingerprint when it pairs, and after that it sends its
secret only to a PC with that same fingerprint.

Pairing over Wi-Fi, after the TLS handshake (all lines are JSON):
  tablet -> PC   hello with "id" and "commit" = SHA-256 of a random nonce the tablet keeps for now
  PC -> tablet   {"status": "pairing", "nonce": <PC nonce, hex>}
  tablet -> PC   {"nonce": <tablet nonce, hex>}            (the PC checks it against the commit)
  both show      pairing_code(fingerprint, id, tablet nonce, PC nonce): 6 digits
  PC -> tablet   {"status": "paired", "secret": ...} once the user allows it on the PC, or
                 {"status": "denied"}
The tablet commits to its nonce before it sees the PC's, and the PC sends its nonce before it sees the
tablet's, so someone in the middle can't try keys until the two codes happen to match: with a different
certificate they match one time in a million.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

# --- P-256 (secp256r1) ---------------------------------------------------------------------------------

_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_A = _P - 3
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
      0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def _double(pt):
    """Doubles a point in Jacobian coordinates (X, Y, Z); None is the point at infinity."""
    if pt is None:
        return None
    x, y, z = pt
    if y == 0:
        return None
    ysq = y * y % _P
    s = 4 * x * ysq % _P
    zsq = z * z % _P
    m = 3 * (x - zsq) * (x + zsq) % _P  # a = -3
    nx = (m * m - 2 * s) % _P
    ny = (m * (s - nx) - 8 * ysq * ysq) % _P
    nz = 2 * y * z % _P
    return nx, ny, nz


def _add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1, z1 = p1
    x2, y2, z2 = p2
    z1sq, z2sq = z1 * z1 % _P, z2 * z2 % _P
    u1, u2 = x1 * z2sq % _P, x2 * z1sq % _P
    s1, s2 = y1 * z2sq * z2 % _P, y2 * z1sq * z1 % _P
    if u1 == u2:
        return _double(p1) if s1 == s2 else None
    h, r = (u2 - u1) % _P, (s2 - s1) % _P
    hsq = h * h % _P
    hcu = hsq * h % _P
    nx = (r * r - hcu - 2 * u1 * hsq) % _P
    ny = (r * (u1 * hsq - nx) - s1 * hcu) % _P
    nz = h * z1 * z2 % _P
    return nx, ny, nz


def _multiply(k, point=_G):
    """k * point, as affine (x, y)."""
    result = None
    addend = (point[0], point[1], 1)
    while k:
        if k & 1:
            result = _add(result, addend)
        addend = _double(addend)
        k >>= 1
    if result is None:
        raise ValueError("point at infinity")
    x, y, z = result
    zinv = pow(z, -1, _P)
    return x * zinv * zinv % _P, y * zinv * zinv * zinv % _P


def on_curve(point):
    x, y = point
    return (y * y - (x * x * x + _A * x + _B)) % _P == 0


def generate_key():
    """A new P-256 key pair: (private scalar, public point)."""
    d = secrets.randbelow(_N - 1) + 1
    return d, _multiply(d)


def sign(d, message: bytes):
    """ECDSA with SHA-256: (r, s)."""
    e = int.from_bytes(hashlib.sha256(message).digest(), "big")
    while True:
        k = secrets.randbelow(_N - 1) + 1
        r = _multiply(k)[0] % _N
        if r == 0:
            continue
        s = pow(k, -1, _N) * (e + r * d) % _N
        if s:
            return r, s


def verify(public, message: bytes, signature) -> bool:
    r, s = signature
    if not (0 < r < _N and 0 < s < _N):
        return False
    e = int.from_bytes(hashlib.sha256(message).digest(), "big")
    w = pow(s, -1, _N)
    p1 = _multiply(e * w % _N)
    p2 = _multiply(r * w % _N, public)
    total = _add((p1[0], p1[1], 1), (p2[0], p2[1], 1))
    if total is None:
        return False
    x, _y, z = total
    return x * pow(z * z, -1, _P) % _P % _N == r


# --- DER and PEM ---------------------------------------------------------------------------------------

def _der(tag: int, content: bytes) -> bytes:
    n = len(content)
    if n < 0x80:
        length = bytes([n])
    else:
        raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
        length = bytes([0x80 | len(raw)]) + raw
    return bytes([tag]) + length + content


def _seq(*items: bytes) -> bytes:
    return _der(0x30, b"".join(items))


def _int(value: int) -> bytes:
    raw = value.to_bytes(max(1, (value.bit_length() + 8) // 8), "big")  # room for a leading 0 if needed
    while len(raw) > 1 and raw[0] == 0 and raw[1] < 0x80:
        raw = raw[1:]
    return _der(0x02, raw)


def _oid(dotted: str) -> bytes:
    parts = [int(p) for p in dotted.split(".")]
    body = bytearray([40 * parts[0] + parts[1]])
    for part in parts[2:]:
        chunk = [part & 0x7F]
        part >>= 7
        while part:
            chunk.append(0x80 | (part & 0x7F))
            part >>= 7
        body += bytes(reversed(chunk))
    return _der(0x06, bytes(body))


def _bits(data: bytes) -> bytes:
    return _der(0x03, b"\x00" + data)


_EC_PUBLIC_KEY = "1.2.840.10045.2.1"
_PRIME256V1 = "1.2.840.10045.3.1.7"
_ECDSA_SHA256 = "1.2.840.10045.4.3.2"
_COMMON_NAME = "2.5.4.3"


def _point_bytes(point) -> bytes:
    return b"\x04" + point[0].to_bytes(32, "big") + point[1].to_bytes(32, "big")


def _pem(label: str, der: bytes) -> str:
    import base64
    body = base64.b64encode(der).decode()
    lines = [body[i:i + 64] for i in range(0, len(body), 64)]
    return f"-----BEGIN {label}-----\n" + "\n".join(lines) + f"\n-----END {label}-----\n"


def self_signed_certificate(d, public, common_name="Splitframe", now=None):
    """A DER X.509 v3 certificate for `public`, signed with `d`, that doesn't expire."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    name = _seq(_der(0x31, _seq(_oid(_COMMON_NAME), _der(0x0C, common_name.encode()))))
    not_before = (now - datetime.timedelta(days=1)).strftime("%y%m%d%H%M%SZ").encode()
    validity = _seq(_der(0x17, not_before), _der(0x18, b"99991231235959Z"))  # "no well-defined expiration"
    algorithm = _seq(_oid(_ECDSA_SHA256))
    spki = _seq(_seq(_oid(_EC_PUBLIC_KEY), _oid(_PRIME256V1)), _bits(_point_bytes(public)))
    tbs = _seq(
        _der(0xA0, _int(2)),                        # version: v3
        _int(int.from_bytes(secrets.token_bytes(16), "big") >> 1),  # positive serial number
        algorithm, name, validity, name, spki,
    )
    r, s = sign(d, tbs)
    return _seq(tbs, algorithm, _bits(_seq(_int(r), _int(s))))


def private_key_der(d, public) -> bytes:
    """SEC 1 ECPrivateKey ("EC PRIVATE KEY")."""
    return _seq(_int(1), _der(0x04, d.to_bytes(32, "big")),
                _der(0xA0, _oid(_PRIME256V1)), _der(0xA1, _bits(_point_bytes(public))))


def fingerprint(cert_der: bytes) -> str:
    """How tablets recognise this PC: SHA-256 of its certificate, lowercase hex."""
    return hashlib.sha256(cert_der).hexdigest()


def _pem_to_der(text: str) -> bytes:
    import base64
    body = "".join(line for line in text.splitlines() if line and not line.startswith("-----"))
    return base64.b64decode(body)


class Identity:
    """The PC's key and certificate, made once and kept in `directory`."""

    def __init__(self, directory: str):
        self.cert_path = os.path.join(directory, "certificate.pem")
        self.key_path = os.path.join(directory, "key.pem")
        if not (os.path.isfile(self.cert_path) and os.path.isfile(self.key_path)):
            os.makedirs(directory, exist_ok=True)
            d, public = generate_key()
            _write_private(self.key_path, _pem("EC PRIVATE KEY", private_key_der(d, public)))
            _write_private(self.cert_path, _pem("CERTIFICATE", self_signed_certificate(d, public)))
            self.created = True
        else:
            self.created = False
        with open(self.cert_path) as f:
            self.cert_der = _pem_to_der(f.read())
        self.fingerprint = fingerprint(self.cert_der)

    def server_context(self):
        import ssl
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(self.cert_path, self.key_path)
        return context


def _write_private(path: str, text: str) -> None:
    """Writes a file only this user can read (on Windows, %LOCALAPPDATA% already is)."""
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


# --- Pairing -------------------------------------------------------------------------------------------

def commitment(nonce: bytes) -> str:
    return hashlib.sha256(b"splitframe-commit-v1" + nonce).hexdigest()


def pairing_code(host_fingerprint: str, tablet_id: str, tablet_nonce: bytes, host_nonce: bytes) -> str:
    """The 6 digits both screens show, as "123 456"."""
    digest = hashlib.sha256(b"splitframe-pair-v1" + bytes.fromhex(host_fingerprint) + tablet_id.encode()
                            + tablet_nonce + host_nonce).digest()
    number = int.from_bytes(digest[:8], "big") % 1_000_000
    return f"{number // 1000:03d} {number % 1000:03d}"


def _secret_hash(secret: str) -> str:
    return hashlib.sha256(b"splitframe-secret-v1" + secret.encode()).hexdigest()


class Pairings:
    """The tablets allowed to connect, kept in a JSON file. Thread-safe."""

    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        self.tablets: dict[str, dict] = {}
        try:
            with open(path, encoding="utf-8") as f:
                self.tablets = dict(json.load(f).get("tablets", {}))
        except (OSError, ValueError):
            pass

    def _save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        _write_private(self.path, json.dumps({"tablets": self.tablets}, indent=2))

    def add(self, tablet_id: str, name: str) -> str:
        """Pairs (or pairs again) a tablet; returns the secret to send it."""
        secret = secrets.token_urlsafe(32)
        with self.lock:
            now = int(time.time())
            self.tablets[tablet_id] = {"name": name, "secret": _secret_hash(secret), "paired": now,
                                       "last_seen": now}
            self._save()
        return secret

    def check(self, tablet_id: str, secret: str) -> bool:
        with self.lock:
            entry = self.tablets.get(tablet_id)
            if not entry or not isinstance(secret, str):
                return False
            if not hmac.compare_digest(entry["secret"], _secret_hash(secret)):
                return False
            entry["last_seen"] = int(time.time())
            try:
                self._save()
            except OSError:
                pass  # only the "last seen" time is lost
            return True

    def remove(self, tablet_id: str) -> bool:
        with self.lock:
            if self.tablets.pop(tablet_id, None) is None:
                return False
            self._save()
            return True

    def remove_all(self) -> set[str]:
        """Returns the ids of the tablets it removed."""
        with self.lock:
            ids = set(self.tablets)
            if ids:
                self.tablets = {}
                self._save()
            return ids

    def listing(self) -> list[dict]:
        """For the status page: id, name, paired, last_seen; most recently seen first."""
        with self.lock:
            items = [{"id": k, "name": v.get("name", "a tablet"), "paired": v.get("paired", 0),
                      "last_seen": v.get("last_seen", 0)} for k, v in self.tablets.items()]
        return sorted(items, key=lambda t: -t["last_seen"])
