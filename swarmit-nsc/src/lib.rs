//! Bindings to the swarmit TrustZone non-secure-callable (NSC) veneers.
//!
//! A sandboxed (non-secure) application reaches the secure world only through
//! these entry points. They are resolved by linking `cmse_veneers.o` (see
//! `build.rs`), the import library from swarmit 0.12.0 (`sample/cmse_implib.a`).
//! The addresses are fixed by the bootloader build, so this object must match
//! the bootloader running on the robot. See the README for how to re-check it.
//!
//! swarmit 0.12.0 exports 16 veneers (`device/bootloader/Source/cmse_implib.h`).
//! 14 are bound here: the 11 with scalar or byte-buffer arguments and 3 of the
//! 5 Lighthouse (LH2) localization veneers (position, fix, SPIM4 handler). The
//! other two (`get_raw_counts`, `get_lines`) are left out: raw counts start LH2
//! even without a calibration and consume the sweeps the solver needs.
//!
//! The secure side validates every pointer against non-secure memory and
//! silently does nothing on a bad one. Veneers that touch the shared log or
//! position take a mutex: call them from thread context, never from an ISR.
//!
//! The single hard requirement of a running app: call [`keep_alive`] at least
//! once per second, or WDT0 resets the sandbox.

#![no_std]

/// Callback handed to [`swarmit_ipc_isr`]: `(payload_ptr, payload_len)`.
pub type IpcCallback = extern "C" fn(*const u8, usize);

/// `position_2d_t` (swarmit 0.12.0 `localization.h:28-31`): x and y in mm in the
/// site frame of the calibration. The C struct is packed, but two `uint32_t`
/// have no padding either way, and the veneers require 4-byte alignment
/// (`POSITION_2D_ALIGN`), which `repr(C)` gives.
#[repr(C)]
#[derive(Clone, Copy, Default, Debug, PartialEq, Eq)]
pub struct Position2d {
    pub x: u32,
    pub y: u32,
}

extern "C" {
    /// Feed WDT0 (1 s) and refresh battery + position in shared RAM.
    pub fn swarmit_keep_alive();
    /// Uplink `length` bytes to the host as a swarmit data packet (max 253).
    pub fn swarmit_send_data_packet(packet: *const u8, length: u8);
    /// Uplink `length` bytes as a raw mari frame.
    pub fn swarmit_send_raw_data(packet: *const u8, length: u8);
    /// Emit a host-visible log event (`length` above 127 is dropped, not truncated).
    pub fn swarmit_log_data(data: *const u8, length: usize);
    /// Read one random byte, served by the network core.
    pub fn swarmit_read_rng(value: *mut u8);
    /// Initialise the network-core RNG.
    pub fn swarmit_init_rng();
    /// Stable 64-bit device id.
    pub fn swarmit_read_device_id() -> u64;
    /// Register `cb`, called from the app's `IPC_IRQHandler` on downlink RX.
    pub fn swarmit_ipc_isr(cb: IpcCallback);
    /// Battery level, as last sampled by `swarmit_keep_alive`.
    pub fn swarmit_get_battery_level(battery: *mut u16);
    /// Minimum time between this node's uplinks, in microseconds (the
    /// slotframe duration of the joined schedule); 0 when not joined.
    pub fn swarmit_get_min_tx_interval_us() -> u32;
    /// One SAADC sample on `channel`.
    pub fn swarmit_saadc_read(channel: u8, value: *mut u16);
    /// The last published LH2 position (thread context: takes the mutex).
    pub fn swarmit_localization_get_position(position: *mut Position2d);
    /// The last published LH2 position and the sequence number of the solve it
    /// came from (0 = no solve yet). Thread context: takes the mutex.
    pub fn swarmit_localization_get_fix(position: *mut Position2d) -> u32;
    /// Handle a SPIM4 END event (one LH2 sweep capture). Call it from the app's
    /// SPIM4 handler (IRQ 10), which the bootloader retargets to the app.
    pub fn swarmit_localization_handle_isr();
}

/// Feed the watchdog. Call at least once per second.
#[inline]
pub fn keep_alive() {
    unsafe { swarmit_keep_alive() }
}

/// Uplink a data packet (max 253 bytes; longer is dropped by the secure side).
#[inline]
pub fn send_data(data: &[u8]) {
    unsafe { swarmit_send_data_packet(data.as_ptr(), data.len() as u8) }
}

/// Uplink `data` as the whole mari payload, with no swarmit header. While the
/// app runs, the network core sends it with `next_proto = DOTBOT_APP` (0x11).
/// Keep it within 234 bytes (a 255-byte radio frame minus the 21-byte mari
/// header). Dropped silently when the node has not joined a gateway.
#[inline]
pub fn send_raw(data: &[u8]) {
    unsafe { swarmit_send_raw_data(data.as_ptr(), data.len() as u8) }
}

/// Deliver a pending downlink frame, if any, to `cb`.
///
/// Call this from the app's `IPC_IRQHandler` (IRQ 42 on the nRF5340 app core),
/// which the bootloader retargets to the non-secure world before it starts the
/// app. The secure side checks and clears the RADIO_RX IPC event, then calls
/// `cb(ptr, len)` on the mari payload the network core staged in shared RAM
/// (frames addressed to this node or broadcast, whose first byte is not a
/// swarmit control type). `cb` runs in handler mode: copy the bytes out and
/// return; do not call the log or position veneers from it (they take a mutex).
#[inline]
pub fn ipc_isr(cb: IpcCallback) {
    unsafe { swarmit_ipc_isr(cb) }
}

/// Max length the secure side accepts in [`log_data`] (`INT8_MAX`).
pub const LOG_MAX: usize = 127;

/// Emit a host-visible log line. Truncated here to [`LOG_MAX`] bytes, since the
/// secure side drops longer lines entirely.
#[inline]
pub fn log_data(data: &[u8]) {
    let n = data.len().min(LOG_MAX);
    unsafe { swarmit_log_data(data.as_ptr(), n) }
}

/// Read the stable 64-bit device id.
#[inline]
pub fn device_id() -> u64 {
    unsafe { swarmit_read_device_id() }
}

/// Battery level as last sampled by the secure side.
#[inline]
pub fn battery_level() -> u16 {
    let mut v: u16 = 0;
    unsafe { swarmit_get_battery_level(&mut v) };
    v
}

/// Minimum uplink interval in microseconds; 0 when not joined.
#[inline]
pub fn min_tx_interval_us() -> u32 {
    unsafe { swarmit_get_min_tx_interval_us() }
}

/// The last LH2 fix: `(sequence, position)`.
///
/// The solve does not run here: it runs inside [`keep_alive`], on sweeps the
/// SPIM4 handler ([`localization_handle_isr`]) captured (swarmit 0.12.0
/// `cmse_implib.c:41-57`, `:155-161`). Both are needed for the sequence to move.
/// `sequence` starts at 0 and advances by one per published solve, so 0 means
/// no fix since the app started (no calibration, no Lighthouse in view, or the
/// SPIM4 handler missing), and an unchanged value means the same measurement
/// read twice. Positions are mm in the site frame of the calibration.
#[inline]
pub fn get_fix() -> (u32, Position2d) {
    let mut p = Position2d::default();
    let seq = unsafe { swarmit_localization_get_fix(&mut p) };
    (seq, p)
}

/// The last published LH2 position, without the sequence (see [`get_fix`]).
#[inline]
pub fn get_position() -> Position2d {
    let mut p = Position2d::default();
    unsafe { swarmit_localization_get_position(&mut p) };
    p
}

/// Forward a SPIM4 interrupt to the secure LH2 driver. Handler mode only, from
/// the SPIM4 vector; it clears EVENTS_END itself and takes no mutex.
#[inline]
pub fn localization_handle_isr() {
    unsafe { swarmit_localization_handle_isr() }
}

/// Initialise the network-core RNG. Call once before [`fill_random`].
#[inline]
pub fn init_rng() {
    unsafe { swarmit_init_rng() }
}

/// Fill `buf` with random bytes, one byte per veneer call (the CryptoCell is
/// secure-only, so a non-secure app draws entropy through the network core).
/// Slow and can stall under netcore load: use it to seed a DRBG once, not in
/// a hot loop.
#[inline]
pub fn fill_random(buf: &mut [u8]) {
    for b in buf.iter_mut() {
        unsafe { swarmit_read_rng(b as *mut u8) }
    }
}
