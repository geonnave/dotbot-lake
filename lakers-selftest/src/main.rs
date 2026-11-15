//! lakers-selftest: a full lakers EDHOC (RFC 9528) handshake running INSIDE the
//! swarmit TrustZone sandbox (non-secure world) on the DotBot nRF5340 app core.
//!
//! Initiator and responder live in the same image and hand messages to each
//! other in RAM (a local loopback, no radio peer). Each run checks that both
//! sides derive the same PRK_out and the same OSCORE master secret + salt, and
//! reports the result and the handshake time over the swarmit log channel.
//!
//! Sandbox rules this follows:
//! - Runtime is plain cortex-m-rt: a non-secure app must not touch secure-world
//!   peripherals (no embassy_nrf::init).
//! - Entropy comes through the secure world: the CryptoCell is secure-only. The
//!   `swarmit_read_rng` veneer (one byte, served by the network core) can stall
//!   under netcore load, so it is called ONCE at startup to seed a master DRBG;
//!   each handshake's per-role DRBGs are derived from that in software.
//! - WDT0 (1 s) is fed only by `swarmit_keep_alive`, so it brackets every step.
//!
//! Output lines (text in `dotbot swarm monitor`), each tagged with the run number.

#![no_std]
#![no_main]

use cortex_m_rt::entry;
use hexlit::hex;
use panic_halt as _;
use rand_chacha::rand_core::{RngCore, SeedableRng};
use rand_chacha::ChaCha20Rng;
use swarmit_nsc as sw;

use lakers::*;
use lakers_crypto_rustcrypto::Crypto;

// RFC 9528 test credentials (keys by reference / KID, so messages stay small),
// reused from lakers/examples/lakers-nrf52840.
const CRED_I: &[u8] = &hex!("A2027734322D35302D33312D46462D45462D33372D33322D333908A101A5010202412B2001215820AC75E9ECE3E50BFC8ED60399889522405C47BF16DF96660A41298CB4307F7EB62258206E5DE611388A4B8A8211334AC7D37ECB52A387D257E6DB3C2A93DF21FF3AFFC8");
const I: &[u8] = &hex!("fb13adeb6518cee5f88417660841142e830a81fe334380a953406a1305e8706b");
const R: &[u8] = &hex!("72cc4761dbd4c78f758931aa589d348d1ef874a7e303ede2f140dcf3e6aa4aac");
const CRED_R: &[u8] = &hex!("A2026008A101A5010202410A2001215820BBC34960526EA4D32E940CAD2A234148DDC21791A12AFBCBAC93622046DD44F02258204519E257236B2A0CE2023F0931F1F386CA7AFDA64FCDE0108C224C51EABF6072");

type RcCrypto = Crypto<ChaCha20Rng>;

/// TIMER0, non-secure alias. The bootloader hands TIMER0 to the non-secure
/// world (as the swarmit C sample uses it); run it free at 1 MHz as a clock.
mod timer0 {
    const BASE: usize = 0x4000_F000;
    const TASKS_START: *mut u32 = BASE as *mut u32;
    const TASKS_CLEAR: *mut u32 = (BASE + 0x00C) as *mut u32;
    const TASKS_CAPTURE0: *mut u32 = (BASE + 0x040) as *mut u32;
    const MODE: *mut u32 = (BASE + 0x504) as *mut u32;
    const BITMODE: *mut u32 = (BASE + 0x508) as *mut u32;
    const PRESCALER: *mut u32 = (BASE + 0x510) as *mut u32;
    const CC0: *mut u32 = (BASE + 0x540) as *mut u32;

    /// Start a free-running 32-bit, 1 MHz counter (16 MHz / 2^4).
    pub fn start() {
        unsafe {
            MODE.write_volatile(0); // Timer
            BITMODE.write_volatile(3); // 32 bit
            PRESCALER.write_volatile(4);
            TASKS_CLEAR.write_volatile(1);
            TASKS_START.write_volatile(1);
        }
    }

    /// Microseconds since `start` (wraps after ~71 min).
    pub fn now_us() -> u32 {
        unsafe {
            TASKS_CAPTURE0.write_volatile(1);
            CC0.read_volatile()
        }
    }
}

/// Derive a fresh per-role DRBG from the master DRBG (no veneer call).
fn derive_crypto(master: &mut ChaCha20Rng) -> RcCrypto {
    let mut seed = [0u8; 32];
    master.fill_bytes(&mut seed);
    Crypto::new(ChaCha20Rng::from_seed(seed))
}

/// Append the decimal form of `n` into `buf` starting at `at`; return the new end.
fn write_u32(buf: &mut [u8], at: usize, n: u32) -> usize {
    let mut digits = [0u8; 10];
    let mut i = digits.len();
    let mut v = n;
    loop {
        i -= 1;
        digits[i] = b'0' + (v % 10) as u8;
        v /= 10;
        if v == 0 {
            break;
        }
    }
    let mut end = at;
    while i < digits.len() {
        buf[end] = digits[i];
        end += 1;
        i += 1;
    }
    end
}

/// Append the bytes of `s` into `buf` starting at `at`; return the new end.
fn write_bytes(buf: &mut [u8], at: usize, s: &[u8]) -> usize {
    buf[at..at + s.len()].copy_from_slice(s);
    at + s.len()
}

/// Log `run N: <tag>` over the veneer.
fn trace(run: u32, tag: &[u8]) {
    let mut m = [0u8; 48];
    let mut e = write_bytes(&mut m, 0, b"run ");
    e = write_u32(&mut m, e, run);
    e = write_bytes(&mut m, e, b": ");
    e = write_bytes(&mut m, e, tag);
    sw::log_data(&m[..e]);
}

#[entry]
fn main() -> ! {
    sw::keep_alive();
    timer0::start();
    sw::init_rng();
    sw::log_data(b"lakers-selftest: EDHOC initiator+responder loopback");

    // Seed a master DRBG ONCE from the RNG veneer; per-handshake, per-role DRBGs
    // are derived from it, so the netcore-served veneer is never called in the
    // hot loop (where it was observed to stall between iterations).
    let mut master_seed = [0u8; 32];
    sw::fill_random(&mut master_seed);
    let mut master = ChaCha20Rng::from_seed(master_seed);

    let mut run: u32 = 0;
    loop {
        run += 1;

        // Fresh, independent entropy for each role, from the master DRBG.
        let crypto_i = derive_crypto(&mut master);
        let crypto_r = derive_crypto(&mut master);

        let cred_i = Credential::parse_ccs(CRED_I).unwrap();
        let cred_r = Credential::parse_ccs(CRED_R).unwrap();
        trace(run, b"start");
        let t0 = timer0::now_us();

        // --- Initiator: build state + message_1 ---
        sw::keep_alive();
        let mut initiator =
            EdhocInitiator::new(crypto_i, EDHOCMethod::StatStat, EDHOCSuite::CipherSuite2);
        initiator
            .set_identity(
                InitiatorIdentity::StatStat {
                    i: I.try_into().unwrap(),
                },
                cred_i.clone(),
            )
            .unwrap();
        let (initiator, message_1) = initiator.prepare_message_1(None, &EadItems::new()).unwrap();
        sw::keep_alive();
        trace(run, b"msg1 built");

        // --- Responder: process message_1, build message_2 ---
        sw::keep_alive();
        let responder = EdhocResponder::new(
            crypto_r,
            ResponderIdentity::StatStat {
                r: R.try_into().unwrap(),
            },
            cred_r.clone(),
        );
        let (responder, _c_i, _ead_1) = responder.process_message_1(&message_1).unwrap();
        sw::keep_alive();
        let (responder, message_2) = responder
            .prepare_message_2(CredentialTransfer::ByReference, None, &EadItems::new())
            .unwrap();
        sw::keep_alive();
        trace(run, b"msg2 built");

        // --- Initiator: process message_2, build message_3 ---
        sw::keep_alive();
        let (initiator, _c_r, _ead_2) = initiator.parse_message_2(&message_2).unwrap();
        sw::keep_alive();
        let initiator = initiator.verify_message_2(Some(cred_r)).unwrap();
        sw::keep_alive();
        trace(run, b"msg2 verified");
        let (initiator, message_3, i_prk_out) = initiator
            .prepare_message_3(CredentialTransfer::ByReference, &EadItems::new())
            .unwrap();
        sw::keep_alive();
        trace(run, b"msg3 built");

        // --- Responder: process message_3, build message_4 ---
        sw::keep_alive();
        let (responder, id_cred_i, _ead_3) = responder.parse_message_3(&message_3).unwrap();
        let valid_cred_i = credential_check_or_fetch(Some(cred_i), id_cred_i).unwrap();
        let (responder, r_prk_out) = responder.verify_message_3(valid_cred_i).unwrap();
        sw::keep_alive();
        trace(run, b"msg3 verified");
        let (mut responder, message_4) = responder.prepare_message_4(&EadItems::new()).unwrap();
        sw::keep_alive();
        trace(run, b"msg4 built");

        // --- Initiator: process message_4 -> Done ---
        let (mut initiator, _ead_4) = initiator.process_message_4(&message_4).unwrap();
        sw::keep_alive();
        trace(run, b"msg4 processed");

        // Both sides derive the OSCORE Master Secret (label 0) and Salt (label 1).
        let mut i_secret = [0u8; 16];
        let mut i_salt = [0u8; 8];
        initiator.edhoc_exporter(0, &[], &mut i_secret);
        initiator.edhoc_exporter(1, &[], &mut i_salt);
        let mut r_secret = [0u8; 16];
        let mut r_salt = [0u8; 8];
        responder.edhoc_exporter(0, &[], &mut r_secret);
        responder.edhoc_exporter(1, &[], &mut r_salt);

        let elapsed_ms = timer0::now_us().wrapping_sub(t0) / 1000;

        let prk_ok = i_prk_out == r_prk_out;
        let secret_ok = i_secret == r_secret;
        let salt_ok = i_salt == r_salt;

        // Report over the veneer (text in `dotbot swarm monitor`).
        let mut msg = [0u8; 96];
        let mut end = write_bytes(&mut msg, 0, b"edhoc ");
        end = write_u32(&mut msg, end, run);
        if prk_ok && secret_ok && salt_ok {
            end = write_bytes(&mut msg, end, b": OK m1=");
            end = write_u32(&mut msg, end, message_1.len() as u32);
            end = write_bytes(&mut msg, end, b" m2=");
            end = write_u32(&mut msg, end, message_2.len() as u32);
            end = write_bytes(&mut msg, end, b" m3=");
            end = write_u32(&mut msg, end, message_3.len() as u32);
            end = write_bytes(&mut msg, end, b" m4=");
            end = write_u32(&mut msg, end, message_4.len() as u32);
            end = write_bytes(&mut msg, end, b" t=");
            end = write_u32(&mut msg, end, elapsed_ms);
            end = write_bytes(&mut msg, end, b"ms");
        } else {
            end = write_bytes(&mut msg, end, b": FAIL prk=");
            end = write_u32(&mut msg, end, prk_ok as u32);
            end = write_bytes(&mut msg, end, b" secret=");
            end = write_u32(&mut msg, end, secret_ok as u32);
            end = write_bytes(&mut msg, end, b" salt=");
            end = write_u32(&mut msg, end, salt_ok as u32);
        }
        sw::log_data(&msg[..end]);

        // ~500 ms between handshakes, with keep_alive at start and midpoint.
        sw::keep_alive();
        cortex_m::asm::delay(16_000_000); // ~250 ms @ 64 MHz
        sw::keep_alive();
        cortex_m::asm::delay(16_000_000); // ~250 ms
    }
}
