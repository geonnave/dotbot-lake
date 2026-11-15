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
//! - `kind` is the EDHOC message number (1 to 4), [`KIND_ERROR`],
//!   [`KIND_TRIGGER`] (host to robot: run one handshake now), or one of the
//!   two charging-zone kinds (robot to host):
//!   [`KIND_ZONE_M1`] is message_1 of a zone request, `[0xED, 0x11, session,
//!   zone id, message_1]`; the rest of that handshake uses kinds 2 to 4 as
//!   usual. [`KIND_ZONE_EXIT`], `[0xED, 0x12, session, zone id]`, says the
//!   robot left the zone, so the charger closes the session it opened in
//!   `session`.
//! - [`KIND_SETPOS`] (host to robot) has no session byte:
//!   `[0xED, 0x13, x i32 LE, y i32 LE]`, a simulated position in mm (site
//!   frame) for robots without Lighthouse; see `main.rs`.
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

/// Robot to host, `[MAGIC, KIND_ZONE_M1, session, zone_id, message_1..]`:
/// a LAKE handshake that asks the charger for access to zone `zone_id`.
pub const KIND_ZONE_M1: u8 = 0x11;
/// Robot to host, `[MAGIC, KIND_ZONE_EXIT, session, zone_id]`: left the zone.
pub const KIND_ZONE_EXIT: u8 = 0x12;

/// Host to robot, `[MAGIC, KIND_SETPOS, x (i32 LE), y (i32 LE)]`: a
/// simulated position in mm. A real LH2 fix always wins over it.
pub const KIND_SETPOS: u8 = 0x13;
pub const SETPOS_LEN: usize = 10;

/// The (x, y) of a setpos frame, or None.
pub fn setpos(f: &[u8]) -> Option<(i32, i32)> {
    if f.len() < SETPOS_LEN || f[0] != MAGIC || f[1] != KIND_SETPOS {
        return None;
    }
    let x = i32::from_le_bytes([f[2], f[3], f[4], f[5]]);
    let y = i32::from_le_bytes([f[6], f[7], f[8], f[9]]);
    Some((x, y))
}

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
