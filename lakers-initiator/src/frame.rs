//! Framing of EDHOC messages on the mari payload, both directions:
//!
//! ```text
//! +-------+------+---------+------------------------------+
//! | 0xED  | kind | session | EDHOC message (or error)     |
//! +-------+------+---------+------------------------------+
//!   1 B     1 B     1 B       up to 231 B
//! ```
//!
//! - `0xED` marks the frame as ours. It is outside every first byte the
//!   swarmit 0.12.0 network core claims for itself (0x80-0x8F, 0xA3) and the
//!   mari metrics types (0x90-0x9C), so the network core passes it to the app.
//! - `kind` is the EDHOC message number (1 to 4), [`KIND_ERROR`], or
//!   [`KIND_TRIGGER`] (host to robot: run one handshake now).
//! - `session` is chosen by the robot for each handshake attempt and echoed by
//!   the host, so either side drops replies that belong to an older handshake.
//!   In a trigger frame the same byte is a nonce chosen by the host: the robot
//!   ignores a trigger whose nonce equals the last one it acted on.
//!
//! An error frame carries one code byte and optional ASCII text. Keep this in
//! sync with `host/edhoc_frame.py`.

pub const MAGIC: u8 = 0xED;
pub const HEADER_LEN: usize = 3;

pub const KIND_M1: u8 = 1;
pub const KIND_M2: u8 = 2;
pub const KIND_M3: u8 = 3;
pub const KIND_M4: u8 = 4;
pub const KIND_ERROR: u8 = 0x0F;
/// Host to robot, `[MAGIC, KIND_TRIGGER, nonce]`: start one handshake.
pub const KIND_TRIGGER: u8 = 0x10;

/// Error codes carried in a [`KIND_ERROR`] frame.
pub const ERR_MESSAGE_2: u8 = 2; // robot could not process message_2
pub const ERR_MESSAGE_4: u8 = 4; // robot could not process message_4

/// Max frame: 255-byte radio frame minus the 21-byte mari header.
pub const MAX_FRAME: usize = 234;

/// Write `[MAGIC, kind, session, payload..]` into `out`; returns its length.
pub fn encode(out: &mut [u8; MAX_FRAME], kind: u8, session: u8, payload: &[u8]) -> usize {
    let n = payload.len().min(MAX_FRAME - HEADER_LEN);
    out[0] = MAGIC;
    out[1] = kind;
    out[2] = session;
    out[HEADER_LEN..HEADER_LEN + n].copy_from_slice(&payload[..n]);
    HEADER_LEN + n
}
