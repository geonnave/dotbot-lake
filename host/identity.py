# SPDX-License-Identifier: BSD-3-Clause
"""Per-device EDHOC identity of a robot, derived from its 64-bit device id.

DEMO GRADE: the private keys derive from DEMO_MASTER, a constant in this
repository, so anyone with the source can compute any robot's private key. It
gives each robot a distinct, stable identity the host recomputes without
provisioning. Mirrors device-identity/src/lib.rs byte for byte (the derivation
is documented there); host/test_offline.py checks both against the same
known-answer vectors.

The host binds the identity to the radio: the kid in ID_CRED_I is the device id
(8 bytes, big-endian), and it must equal the mari source address of the frame
(`header.source`) that carried message_3. See `resolve_cred_i`.
"""

from __future__ import annotations

import functools
import hashlib
import hmac

DEMO_MASTER = bytes.fromhex("0eb46782e19e7b301032e8707fb36d3877708cc1651c6a15317763ce385f807b")
SALT = b"dotbot-lake demo v1"

# P-256 group order.
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551

KID_LABEL = 0x04


class IdentityError(ValueError):
    """ID_CRED_I does not name an acceptable identity for this sender."""


def kid(device_id: int) -> bytes:
    return device_id.to_bytes(8, "big")


def _hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, length: int = 32) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    okm, block, counter = b"", b"", 1
    while len(okm) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        okm += block
        counter += 1
    return okm[:length]


def derive_private_key(device_id: int) -> bytes:
    """The private scalar, 32 big-endian bytes in [1, n-1]."""
    k = kid(device_id)
    for counter in range(256):
        info = k if counter == 0 else k + bytes([counter])
        okm = _hkdf_sha256(DEMO_MASTER, SALT, info)
        if 0 < int.from_bytes(okm, "big") < N:
            return okm
    raise AssertionError("256 consecutive HKDF outputs outside [1, n-1]")


@functools.lru_cache(maxsize=64)
def public_key(device_id: int) -> tuple[bytes, bytes]:
    """(x, y) of the device's P-256 public key."""
    from cryptography.hazmat.primitives.asymmetric import ec

    sk = ec.derive_private_key(int.from_bytes(derive_private_key(device_id), "big"), ec.SECP256R1())
    nums = sk.public_key().public_numbers()
    return nums.x.to_bytes(32, "big"), nums.y.to_bytes(32, "big")


def ccs(device_id: int) -> bytes:
    """CRED_I of the device: a CCS shaped like the RFC 9529-style test CRED_I."""
    x, y = public_key(device_id)
    return (
        bytes([0xA2, 0x02, 0x70])  # map(2), sub: tstr(16)
        + f"{device_id:016X}".encode()
        + bytes([0x08, 0xA1, 0x01, 0xA5])  # cnf: {COSE_Key: map(5)
        + bytes([0x01, 0x02])  # kty: EC2
        + bytes([0x02, 0x48]) + kid(device_id)  # kid: bstr(8)
        + bytes([0x20, 0x01])  # crv: P-256
        + bytes([0x21, 0x58, 0x20]) + x
        + bytes([0x22, 0x58, 0x20]) + y
    )


def fingerprint(device_id: int) -> str:
    """First 4 bytes of the public key x, as the robot logs it (pk=)."""
    return public_key(device_id)[0][:4].hex()


def kid_from_id_cred(id_cred: bytes) -> bytes | None:
    """The kid of a by-reference ID_CRED ({4: bstr}, full form as lakers returns it)."""
    id_cred = bytes(id_cred)
    if len(id_cred) >= 3 and id_cred[0] == 0xA1 and id_cred[1] == KID_LABEL:
        head = id_cred[2]
        if 0x40 <= head <= 0x57 and len(id_cred) == 3 + (head - 0x40):
            return id_cred[3:]
    return None


def resolve_cred_i(
    src: int,
    id_cred_i: bytes,
    *,
    legacy_cred: bytes | None = None,
    bind: bool = True,
) -> bytes:
    """CRED_I for a message_3 from radio address `src` carrying `id_cred_i`.

    - kid of 8 bytes: the device identity of that device id. With `bind`
      (the default) the device id must equal `src`, or IdentityError.
    - `legacy_cred` (the shared test credential), when given: accepted when
      ID_CRED_I is exactly its kid reference. Not bound to the address.
    - anything else: IdentityError.
    """
    k = kid_from_id_cred(id_cred_i)
    if k is not None and len(k) == 8:
        claimed = int.from_bytes(k, "big")
        if bind and claimed != src:
            raise IdentityError(f"kid {claimed:016X} does not match source address {src:016X}")
        return ccs(claimed)
    if legacy_cred is not None:
        import lakers

        try:
            return bytes(lakers.credential_check_or_fetch(bytes(id_cred_i), legacy_cred))
        except Exception:  # pylint: disable=broad-except
            pass
    raise IdentityError(f"unknown ID_CRED_I {bytes(id_cred_i).hex()}")


def describe(src: int, id_cred_i: bytes, *, bind: bool = True) -> dict:
    """What ID_CRED_I names, for the log and the live events; never raises.

    A device identity gives `kid` (16 hex digits), `pk` (fingerprint) and
    `bind`: "ok" (kid == src), "mismatch", or "off" (binding disabled). Any
    other ID_CRED_I gives only bind="legacy" (the shared test credential, or
    an unknown one that resolve_cred_i rejects).
    """
    k = kid_from_id_cred(id_cred_i)
    if k is None or len(k) != 8:
        return {"bind": "legacy"}
    claimed = int.from_bytes(k, "big")
    if claimed == src:
        state = "ok"
    else:
        state = "mismatch" if bind else "off"
    return {"kid": f"{claimed:016X}", "pk": fingerprint(claimed), "bind": state}
