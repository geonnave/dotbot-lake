//! Bindings to the swarmit TrustZone non-secure-callable (NSC) veneers.
//!
//! A sandboxed (non-secure) application reaches the secure world only through
//! these entry points. They are resolved by linking `cmse_veneers.o` (see
//! `build.rs`), the import library from swarmit 0.12.0 (`sample/cmse_implib.a`).
//! The addresses are fixed by the bootloader build, so this object must match
//! the bootloader running on the robot. See the README for how to re-check it.
//!
//! swarmit 0.12.0 exports 16 veneers (`device/bootloader/Source/cmse_implib.h`).
//! The 11 with scalar or byte-buffer arguments are bound here; the 5 Lighthouse
//! (LH2) localization veneers take C structs and are left out until needed.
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

/// Uplink a raw mari frame (max 255 bytes).
#[inline]
pub fn send_raw(data: &[u8]) {
    unsafe { swarmit_send_raw_data(data.as_ptr(), data.len() as u8) }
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
