//! Per-device EDHOC identity for a DotBot, derived from its 64-bit device id.
//!
//! DEMO GRADE. Every private key is a function of a master secret that is a
//! constant in this repository ([`DEMO_MASTER`]), so anyone with the source can
//! compute the private key of any robot. It gives each robot a distinct,
//! stable identity that the host can recompute without provisioning, which is
//! what the demo needs; it is not a key management scheme.
//!
//! Derivation (mirrored byte for byte by `host/identity.py`):
//!
//! ```text
//! kid      = device_id as 8 bytes, big-endian (so its hex reads like the
//!            "%016X" the robot and the host print)
//! okm      = HKDF-SHA256(salt = "dotbot-lake demo v1", IKM = DEMO_MASTER,
//!                        info = kid, L = 32)               attempt 0
//!            HKDF-SHA256(..., info = kid || [c], L = 32)   attempt c = 1, 2, ...
//! sk       = okm as a big-endian integer, taken at the first attempt with
//!            0 < okm < n (n = the P-256 group order)
//! pk       = sk * G, uncompressed (x, y)
//! CRED     = CCS {2: subject, 8: {1: COSE_Key {1: 2, 2: kid, -1: 1, -2: x, -3: y}}}
//!            with subject = the 16 uppercase hex digits of the device id
//! ```
//!
//! The retry is there for completeness: an HKDF output falls outside
//! [1, n-1] with probability about 2^-32.

#![no_std]

use elliptic_curve::sec1::ToEncodedPoint;
use hkdf::Hkdf;
use p256::{NonZeroScalar, ProjectivePoint};
use sha2::Sha256;

/// Demo master secret. Public on purpose, see the crate docs.
pub const DEMO_MASTER: [u8; 32] = [
    0x0e, 0xb4, 0x67, 0x82, 0xe1, 0x9e, 0x7b, 0x30, 0x10, 0x32, 0xe8, 0x70, 0x7f, 0xb3, 0x6d, 0x38,
    0x77, 0x70, 0x8c, 0xc1, 0x65, 0x1c, 0x6a, 0x15, 0x31, 0x77, 0x63, 0xce, 0x38, 0x5f, 0x80, 0x7b,
];

/// HKDF salt (fixed, domain separation for this demo and version).
pub const SALT: &[u8] = b"dotbot-lake demo v1";

/// Length of the CCS built by [`Identity::ccs`].
pub const CCS_LEN: usize = 107;

/// A derived identity: private key and public key coordinates.
pub struct Identity {
    pub device_id: u64,
    pub private_key: [u8; 32],
    pub x: [u8; 32],
    pub y: [u8; 32],
}

/// The kid: the device id as 8 big-endian bytes.
pub fn kid(device_id: u64) -> [u8; 8] {
    device_id.to_be_bytes()
}

/// The private scalar, as 32 big-endian bytes (always in [1, n-1]).
pub fn derive_private_key(device_id: u64) -> [u8; 32] {
    derive_scalar(device_id).0
}

fn derive_scalar(device_id: u64) -> ([u8; 32], NonZeroScalar) {
    let hk = Hkdf::<Sha256>::new(Some(SALT), &DEMO_MASTER);
    let k = kid(device_id);
    for counter in 0u8..=255 {
        let mut info = [0u8; 9];
        info[..8].copy_from_slice(&k);
        info[8] = counter;
        let info = if counter == 0 { &info[..8] } else { &info[..] };
        let mut okm = [0u8; 32];
        hk.expand(info, &mut okm).expect("32 bytes is a valid HKDF-SHA256 length");
        let scalar = NonZeroScalar::from_repr(okm.into());
        if bool::from(scalar.is_some()) {
            return (okm, scalar.unwrap());
        }
    }
    unreachable!("256 consecutive HKDF outputs outside [1, n-1]")
}

/// Derive the identity of `device_id`. Costs one P-256 scalar multiplication
/// (on the order of 100 ms on the nRF5340 app core).
pub fn derive(device_id: u64) -> Identity {
    let (private_key, scalar) = derive_scalar(device_id);
    let point = (ProjectivePoint::GENERATOR * *scalar).to_affine();
    let encoded = point.to_encoded_point(false);
    let mut x = [0u8; 32];
    let mut y = [0u8; 32];
    x.copy_from_slice(encoded.x().expect("not the identity point"));
    y.copy_from_slice(encoded.y().expect("uncompressed"));
    Identity { device_id, private_key, x, y }
}

const HEX: &[u8; 16] = b"0123456789ABCDEF";

impl Identity {
    /// The CCS credential (same shape as the RFC 9529-style test CRED_I).
    pub fn ccs(&self) -> [u8; CCS_LEN] {
        let mut out = [0u8; CCS_LEN];
        let mut n = 0;
        let mut put = |bytes: &[u8]| {
            out[n..n + bytes.len()].copy_from_slice(bytes);
            n += bytes.len();
        };
        put(&[0xA2, 0x02, 0x70]); // map(2), sub: tstr(16)
        let id = self.device_id.to_be_bytes();
        for b in id {
            put(&[HEX[(b >> 4) as usize], HEX[(b & 0x0F) as usize]]);
        }
        put(&[0x08, 0xA1, 0x01, 0xA5]); // cnf: {COSE_Key: map(5)
        put(&[0x01, 0x02]); // kty: EC2
        put(&[0x02, 0x48]); // kid: bstr(8)
        put(&id);
        put(&[0x20, 0x01]); // crv: P-256
        put(&[0x21, 0x58, 0x20]); // x: bstr(32)
        put(&self.x);
        put(&[0x22, 0x58, 0x20]); // y: bstr(32)
        put(&self.y);
        debug_assert_eq!(n, CCS_LEN);
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use hexlit::hex;

    /// Known answers, also asserted by host/test_offline.py against
    /// host/identity.py: the two implementations must agree.
    const VECTORS: &[(u64, [u8; 32])] = &[
        (0x35DDE85B43ECA461, hex!("54f0604401fb5f267f7dfdc1d88d4ac6f24aea8af7928357eb364e199c35eb9a")),
        (0x0000000000000001, hex!("92917d1a01c863865bdc703e45f0f6f0ccf3876b48ddf9b4ddcc720eefc4e303")),
        (0xFFFFFFFFFFFFFFFF, hex!("24852f686d8c51d2b2aabae751601a2295cf021922ae01147587ecd4d0985ca5")),
    ];

    #[test]
    fn known_answers() {
        for (id, x) in VECTORS {
            assert_eq!(&derive(*id).x, x, "device id {:016X}", id);
        }
    }

    /// Full CRED_I of 35DDE85B43ECA461, as host/identity.py builds it.
    const CCS_35DD: [u8; CCS_LEN] = hex!("a202703335444445383542343345434134363108a101a50102024835dde85b43eca461200121582054f0604401fb5f267f7dfdc1d88d4ac6f24aea8af7928357eb364e199c35eb9a22582013a3f46c40f44a08e63897d1e16611a782297fda3ab2a0f01fbdf88259e1e878");

    #[test]
    fn known_ccs() {
        assert_eq!(derive(0x35DDE85B43ECA461).ccs(), CCS_35DD);
    }

    #[test]
    fn deterministic_and_distinct() {
        let a = derive(0x35DDE85B43ECA461);
        assert_eq!(a.x, derive(0x35DDE85B43ECA461).x);
        assert_ne!(a.x, derive(0x35DDE85B43ECA462).x);
    }

    #[test]
    fn ccs_layout() {
        let a = derive(0x35DDE85B43ECA461);
        let c = a.ccs();
        assert_eq!(&c[..3], &[0xA2, 0x02, 0x70]);
        assert_eq!(&c[3..19], b"35DDE85B43ECA461");
        assert_eq!(&c[25..35], &hex!("024835DDE85B43ECA461"));
        assert_eq!(&c[40..72], &a.x);
        assert_eq!(&c[75..], &a.y);
    }
}
