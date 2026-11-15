//! lakers-initiator: the EDHOC Initiator (RFC 9528) in the swarmit TrustZone
//! sandbox on a DotBot, with the Responder on a host computer
//! (`host/responder.py`, lakers-python). EDHOC messages travel over mari:
//!
//! - uplink with the `swarmit_send_raw_data` veneer (the frame is the whole
//!   mari payload, sent with `next_proto = DOTBOT_APP`);
//! - downlink through IPC_IRQHandler and the `swarmit_ipc_isr` veneer (see
//!   `rx.rs`).
//!
//! The robot runs a handshake only when the host asks: after joining it waits
//! idle (LED blue) for a trigger frame `[0xED, 0x10, nonce]` (the host sends it
//! when someone presses "Run handshake" on the live page). A trigger with the
//! same nonce as the last one, or one that arrives during a handshake, is
//! ignored.
//!
//! Each handshake: message_1, wait for message_2 (resend message_1 on timeout),
//! message_3, wait for message_4 (resend message_3 on timeout). message_4 is
//! kept: it is the host's key confirmation and the only acknowledgement of
//! message_3, so without it the robot could not tell a lost message_3 from a
//! completed handshake. The result goes out over `swarmit_log_data`, and the
//! RGB LED shows it: purple while running, then green on success or red on
//! failure, held until the next trigger. Off while not joined.
//!
//! Charging zone (milestone 1, robots carried by hand; `lake-zone`): with an
//! LH2 fix, the robot also runs a handshake on its own when it is carried to
//! the line of the charging zone (zones.toml, baked in at build time), with
//! the zone id in the first frame ([`frame::KIND_ZONE_M1`]). LED green: the
//! charger accepted and opened a charging session billed to this robot; red:
//! refused (or no answer). Carried back out, it tells the charger
//! ([`frame::KIND_ZONE_EXIT`]) and turns blue. Without a fix (robot not
//! calibrated, no Lighthouse in view) the zone logic stays off and only Run
//! triggers start a handshake. Run triggers are ignored while the robot is in
//! the zone (green or red).
//!
//! The LH2 position comes from the secure side (`swarmit_localization_get_fix`);
//! the solve runs inside `swarmit_keep_alive`, on sweeps the SPIM4 handler in
//! `rx.rs` forwards. Once a second, while fixes keep coming, the robot logs
//! `pos x=.. y=.. seq=.. (lh2)` (mm, site frame).
//!
//! Simulated position (a demo without Lighthouse): the host can send
//! `[0xED, 0x13, x i32 LE, y i32 LE]` ([`frame::KIND_SETPOS`], the live page's
//! map mode). The robot treats it like a fix, with its own sequence, through
//! the same zone state machine and debounce (`lake_zone::Fuse`): a real LH2 fix
//! younger than 2 s always wins, and a simulated position expires 30 s after
//! its last update. The robot logs `pos x=.. y=.. (sim)` when it changes.
//!
//! Credentials: CRED_I is this robot's own identity, derived at boot from its
//! device id (`device-identity`, demo grade: the master secret is public), with
//! kid = the 8-byte device id, sent by reference. The host recomputes it from
//! the kid and checks that the kid equals the radio source address. CRED_R is
//! the RFC 9529-style test credential, as in lakers-selftest.

#![no_std]
#![no_main]

mod frame;
mod hw;
mod rx;

use core::fmt::Write;

use cortex_m_rt::entry;
use hexlit::hex;
use panic_halt as _;
use rand_chacha::rand_core::{RngCore, SeedableRng};
use rand_chacha::ChaCha20Rng;
use swarmit_nsc as sw;

use lakers::*;
use lakers_crypto_rustcrypto::Crypto;

use hw::led::{self, Color};
use hw::timer0;
use lake_zone::{Event as ZoneEvent, Fuse, SimSet, Source, State as ZoneState, ZoneFsm};

// The host's credential: the RFC 9528 test CRED_R (by reference / KID).
const CRED_R: &[u8] = &hex!("A2026008A101A5010202410A2001215820BBC34960526EA4D32E940CAD2A234148DDC21791A12AFBCBAC93622046DD44F02258204519E257236B2A0CE2023F0931F1F386CA7AFDA64FCDE0108C224C51EABF6072");

/// How long to wait for each reply before resending, and how many sends.
const REPLY_TIMEOUT_US: u32 = 3_000_000;
const SENDS: u32 = 4;
/// WDT0 is 1 s; feed it at least this often while waiting.
const KEEP_ALIVE_US: u32 = 100_000;
/// Floor on the gap between two uplinks when the joined schedule reports none.
const MIN_UPLINK_GAP_US: u32 = 20_000;
/// Slotframes between a log line and the uplink before it.
const LOG_SLOTS: u32 = 2;
/// How often the idle loop reads the LH2 fix (the solve runs at keep_alive).
const FIX_POLL_US: u32 = 100_000;
/// At most one `pos` log line this often, and only for a new fix.
const POS_LOG_US: u32 = 1_000_000;

type RcCrypto = Crypto<ChaCha20Rng>;

/// One log line, truncated to what `swarmit_log_data` accepts.
struct Line {
    buf: [u8; sw::LOG_MAX],
    len: usize,
}

impl Line {
    fn new() -> Self {
        Line {
            buf: [0; sw::LOG_MAX],
            len: 0,
        }
    }
}

impl Write for Line {
    fn write_str(&mut self, s: &str) -> core::fmt::Result {
        let n = s.len().min(self.buf.len() - self.len);
        self.buf[self.len..self.len + n].copy_from_slice(&s.as_bytes()[..n]);
        self.len += n;
        Ok(())
    }
}

macro_rules! log {
    ($app:expr, $($arg:tt)*) => {{
        let mut line = Line::new();
        let _ = write!(line, $($arg)*);
        $app.log(&line);
    }};
}

/// Why a handshake did not complete.
enum Failure {
    /// No reply of this kind after all sends.
    NoReply(u8),
    /// lakers rejected an incoming message or failed to build one.
    Edhoc(&'static str, EDHOCError),
    /// The host sent an error frame (code).
    Host(u8),
}

/// What ends the idle wait.
enum Work {
    /// A Run trigger with this nonce: a plain handshake.
    Run(u8),
    /// The robot reached the charging zone at (x, y): a zone request.
    Zone(u32, u32),
}

enum Rx {
    Frame(usize),
    HostError(u8),
    Timeout,
}

struct Stats {
    m1: usize,
    m2: usize,
    m3: usize,
    m4: usize,
    sends_m1: u32,
    sends_m3: u32,
    total_us: u32,
    cpu_us: u32,
    key_id: [u8; 4],
}

struct App {
    master: ChaCha20Rng,
    /// This robot's CRED_I (CCS) and private key, derived at boot.
    cred_i: [u8; device_identity::CCS_LEN],
    i: [u8; 32],
    last_keep_alive: u32,
    last_uplink: u32,
    /// Real LH2 fix and simulated position, merged for the zone logic.
    fuse: Fuse,
    /// A setpos arrived while a real fix was recent (logged once, then cleared).
    sim_shadowed: bool,
}

impl App {
    /// Feed the watchdog if it is due.
    fn tick(&mut self) {
        let now = timer0::now_us();
        if now.wrapping_sub(self.last_keep_alive) >= KEEP_ALIVE_US {
            sw::keep_alive();
            self.last_keep_alive = now;
        }
    }

    /// Feed the watchdog now (around the long lakers steps).
    fn keep_alive(&mut self) {
        sw::keep_alive();
        self.last_keep_alive = timer0::now_us();
    }

    /// Wait until the node may uplink again: `slots` slotframes after the
    /// last uplink, so log lines and EDHOC frames do not pile up in the TX
    /// queue.
    fn pace_uplink(&mut self, slots: u32) {
        let gap = sw::min_tx_interval_us().max(MIN_UPLINK_GAP_US) * slots;
        while timer0::now_us().wrapping_sub(self.last_uplink) < gap {
            self.tick();
        }
        self.last_uplink = timer0::now_us();
    }

    /// One log line. Two slotframes apart: the network core holds a single
    /// log buffer, and two lines one slotframe apart were seen to lose the
    /// first one (15 Nov 2026, the "zone .. left" line before a "pos" line).
    fn log(&mut self, line: &Line) {
        self.pace_uplink(LOG_SLOTS);
        sw::log_data(&line.buf[..line.len]);
    }

    fn send(&mut self, frame: &[u8]) {
        self.pace_uplink(1);
        sw::send_raw(frame);
    }

    /// A fresh DRBG derived from the master one (no veneer call).
    fn crypto(&mut self) -> RcCrypto {
        let mut seed = [0u8; 32];
        self.master.fill_bytes(&mut seed);
        Crypto::new(ChaCha20Rng::from_seed(seed))
    }

    /// Take a setpos frame (any time, also during a handshake); true if it was one.
    fn take_setpos(&mut self, f: &[u8]) -> bool {
        match frame::setpos(f) {
            Some((x, y)) => {
                if self.fuse.set_sim(x, y, timer0::now_us()) == SimSet::Shadowed {
                    self.sim_shadowed = true;
                }
                true
            }
            None => false,
        }
    }

    /// Wait for a frame of `kind` in `session`, or a host error in `session`.
    /// Frames of other kinds or sessions (late duplicates) are dropped.
    fn wait_for(&mut self, kind: u8, session: u8, out: &mut [u8; rx::SLOT_LEN]) -> Rx {
        let t0 = timer0::now_us();
        loop {
            self.tick();
            if let Some(n) = rx::pop(out) {
                if self.take_setpos(&out[..n]) {
                    continue;
                }
                if n >= frame::HEADER_LEN && out[2] == session {
                    if out[1] == kind {
                        return Rx::Frame(n);
                    }
                    if out[1] == frame::KIND_ERROR {
                        let code = if n > frame::HEADER_LEN { out[3] } else { 0 };
                        return Rx::HostError(code);
                    }
                }
            }
            if timer0::now_us().wrapping_sub(t0) >= REPLY_TIMEOUT_US {
                return Rx::Timeout;
            }
        }
    }

    /// Send `request` up to SENDS times until a `reply` frame arrives.
    fn exchange(
        &mut self,
        run: u32,
        session: u8,
        request: &[u8],
        reply: u8,
        out: &mut [u8; rx::SLOT_LEN],
        sends: &mut u32,
    ) -> Result<usize, Failure> {
        for attempt in 1..=SENDS {
            if attempt > 1 {
                let sent = if request[1] == frame::KIND_ZONE_M1 { frame::KIND_M1 } else { request[1] };
                log!(self, "hs {} s={:02X}: no m{}, resend m{} ({}/{})", run, session, reply, sent, attempt, SENDS);
            }
            self.send(request);
            *sends = attempt;
            match self.wait_for(reply, session, out) {
                Rx::Frame(n) => return Ok(n),
                Rx::HostError(code) => return Err(Failure::Host(code)),
                Rx::Timeout => {}
            }
        }
        Err(Failure::NoReply(reply))
    }

    /// Tell the host the robot gave up on this session (best effort).
    fn send_error(&mut self, session: u8, code: u8) {
        let mut f = [0u8; frame::MAX_FRAME];
        let n = frame::encode(&mut f, frame::KIND_ERROR, session, &[code]);
        self.send(&f[..n]);
    }

    /// One handshake. With `zone`, message_1 goes out as a zone request
    /// (`[0xED, KIND_ZONE_M1, session, zone id, message_1]`).
    fn handshake(&mut self, run: u32, session: u8, zone: Option<u8>) -> Result<Stats, Failure> {
        let cred_i = Credential::parse_ccs(&self.cred_i).map_err(|e| Failure::Edhoc("cred_i", e))?;
        let cred_r = Credential::parse_ccs(CRED_R).unwrap();
        let crypto = self.crypto();
        let mut rxbuf = [0u8; rx::SLOT_LEN];
        let mut txbuf = [0u8; frame::MAX_FRAME];
        let mut cpu_us: u32 = 0;
        let mut sends_m1 = 0;
        let mut sends_m3 = 0;

        let t_start = timer0::now_us();

        // message_1
        self.keep_alive();
        let mut c = timer0::now_us();
        let mut initiator = EdhocInitiator::new(crypto, EDHOCMethod::StatStat, EDHOCSuite::CipherSuite2);
        initiator
            .set_identity(InitiatorIdentity::StatStat { i: self.i }, cred_i)
            .map_err(|e| Failure::Edhoc("id", e))?;
        let (initiator, message_1) = initiator
            .prepare_message_1(None, &EadItems::new())
            .map_err(|e| Failure::Edhoc("m1", e))?;
        cpu_us += timer0::now_us().wrapping_sub(c);
        self.keep_alive();

        let n = match zone {
            None => frame::encode(&mut txbuf, frame::KIND_M1, session, message_1.as_slice()),
            Some(id) => {
                let mut p = [0u8; frame::MAX_FRAME];
                let m1 = message_1.as_slice();
                let len = (1 + m1.len()).min(p.len());
                p[0] = id;
                p[1..len].copy_from_slice(&m1[..len - 1]);
                frame::encode(&mut txbuf, frame::KIND_ZONE_M1, session, &p[..len])
            }
        };
        let m1_frame = txbuf;
        let len = self.exchange(run, session, &m1_frame[..n], frame::KIND_M2, &mut rxbuf, &mut sends_m1)?;
        let message_2 = EdhocMessageBuffer::new_from_slice(&rxbuf[frame::HEADER_LEN..len])
            .map_err(|_| Failure::Edhoc("m2 len", EDHOCError::ParsingError))?;

        // message_2 -> message_3
        self.keep_alive();
        c = timer0::now_us();
        let (initiator, _c_r, _ead_2) = match initiator.parse_message_2(&message_2) {
            Ok(v) => v,
            Err(e) => {
                self.send_error(session, frame::ERR_MESSAGE_2);
                return Err(Failure::Edhoc("m2", e));
            }
        };
        self.keep_alive();
        let initiator = match initiator.verify_message_2(Some(cred_r)) {
            Ok(v) => v,
            Err(e) => {
                self.send_error(session, frame::ERR_MESSAGE_2);
                return Err(Failure::Edhoc("m2 verify", e));
            }
        };
        self.keep_alive();
        let (initiator, message_3, _prk_out) = initiator
            .prepare_message_3(CredentialTransfer::ByReference, &EadItems::new())
            .map_err(|e| Failure::Edhoc("m3", e))?;
        cpu_us += timer0::now_us().wrapping_sub(c);
        self.keep_alive();

        let n = frame::encode(&mut txbuf, frame::KIND_M3, session, message_3.as_slice());
        let m3_frame = txbuf;
        let len = self.exchange(run, session, &m3_frame[..n], frame::KIND_M4, &mut rxbuf, &mut sends_m3)?;
        let message_4 = EdhocMessageBuffer::new_from_slice(&rxbuf[frame::HEADER_LEN..len])
            .map_err(|_| Failure::Edhoc("m4 len", EDHOCError::ParsingError))?;

        // message_4 -> done
        self.keep_alive();
        c = timer0::now_us();
        let (mut initiator, _ead_4) = match initiator.process_message_4(&message_4) {
            Ok(v) => v,
            Err(e) => {
                self.send_error(session, frame::ERR_MESSAGE_4);
                return Err(Failure::Edhoc("m4", e));
            }
        };
        let total_us = timer0::now_us().wrapping_sub(t_start);

        // OSCORE Master Secret (label 0) and Salt (label 1). Only a hash of
        // them is reported; the host prints the same hash.
        let mut secret_salt = [0u8; 24];
        initiator.edhoc_exporter(0, &[], &mut secret_salt[..16]);
        initiator.edhoc_exporter(1, &[], &mut secret_salt[16..]);
        let digest = self.crypto().sha256_digest(&secret_salt);
        cpu_us += timer0::now_us().wrapping_sub(c);
        self.keep_alive();

        Ok(Stats {
            m1: message_1.len(),
            m2: message_2.len(),
            m3: message_3.len(),
            m4: message_4.len(),
            sends_m1,
            sends_m3,
            total_us,
            cpu_us,
            key_id: [digest[0], digest[1], digest[2], digest[3]],
        })
    }
}

#[entry]
fn main() -> ! {
    sw::keep_alive();
    timer0::start();
    led::init();
    rx::enable_irq();
    sw::init_rng();

    // Seed the master DRBG once (the RNG veneer can stall under load).
    let mut seed = [0u8; 32];
    sw::fill_random(&mut seed);

    // Derive this robot's identity from its device id: HKDF + one P-256 scalar
    // multiplication (on the order of 100 ms), so feed WDT0 (1 s) around it.
    let device_id = sw::device_id();
    sw::keep_alive();
    let t0 = timer0::now_us();
    let identity = device_identity::derive(device_id);
    let derive_us = timer0::now_us().wrapping_sub(t0);
    sw::keep_alive();

    let mut app = App {
        master: ChaCha20Rng::from_seed(seed),
        cred_i: identity.ccs(),
        i: identity.private_key,
        last_keep_alive: timer0::now_us(),
        last_uplink: timer0::now_us().wrapping_sub(u32::MAX / 2),
        fuse: Fuse::new(),
        sim_shadowed: false,
    };
    let mut session = app.master.next_u32() as u8;

    let mut run: u32 = 0;
    let mut announced = false;
    let mut last_nonce: Option<u8> = None;
    // LED while idle and joined: blue until the first result, then that result.
    let mut idle_color = Color::Blue;
    let mut rxbuf = [0u8; rx::SLOT_LEN];

    let mut zone = ZoneFsm::new(lake_zone::CHARGER);
    // The session byte of the handshake that opened the current zone session.
    let mut zone_session: Option<u8> = None;
    let mut last_fix_poll = timer0::now_us();
    let mut last_pos_log = timer0::now_us().wrapping_sub(POS_LOG_US);
    let mut logged_seq: u32 = 0;
    let mut logged_sim: Option<(u32, u32)> = None;
    let mut unhandled_seen: u32 = 0;
    loop {
        // Uplinks are dropped until the node has joined a gateway.
        if sw::min_tx_interval_us() == 0 {
            led::set(Color::Off);
            while sw::min_tx_interval_us() == 0 {
                app.tick();
            }
        }
        led::set(idle_color);

        if !announced {
            log!(app, "lakers-initiator: EDHOC initiator, host responder over mari, id={:016X}", device_id);
            log!(
                app,
                "identity: kid={:016X} pk={:02x}{:02x}{:02x}{:02x} derived in {}ms",
                device_id, identity.x[0], identity.x[1], identity.x[2], identity.x[3], derive_us / 1000
            );
            let z = zone.zone();
            log!(
                app,
                "zone {}: id={} rect=({}, {}) {}x{} margin={} mm, logic off until the first LH2 fix",
                z.name, z.id, z.rect.x, z.rect.y, z.rect.w, z.rect.h, z.margin_mm
            );
            announced = true;
        }

        // Idle until a Run trigger with a new nonce arrives, the robot reaches
        // the charging zone, or the node leaves.
        let mut work = None;
        while work.is_none() && sw::min_tx_interval_us() != 0 {
            app.tick();
            if let Some(n) = rx::pop(&mut rxbuf) {
                if app.take_setpos(&rxbuf[..n]) {
                    // handled below, at the next fix poll
                } else if n >= frame::HEADER_LEN && rxbuf[1] == frame::KIND_TRIGGER && last_nonce != Some(rxbuf[2]) {
                    let nonce = rxbuf[2];
                    if matches!(zone.state(), ZoneState::Authorized | ZoneState::Refused) {
                        last_nonce = Some(nonce);
                        log!(app, "trigger {:02X} ignored: in zone {}", nonce, zone.zone().name);
                    } else {
                        work = Some(Work::Run(nonce));
                    }
                }
            }

            let now = timer0::now_us();
            if work.is_none() && now.wrapping_sub(last_fix_poll) >= FIX_POLL_US {
                last_fix_poll = now;
                let (lh2_seq, fix) = sw::get_fix();
                let (sample, expired) = app.fuse.poll(lh2_seq, fix.x, fix.y, now);
                if expired {
                    logged_sim = None;
                    log!(app, "pos: sim position expired (no update for 30 s)");
                }
                if app.sim_shadowed {
                    app.sim_shadowed = false;
                    log!(app, "pos: sim position ignored, the LH2 fix is recent");
                }
                if let Some(p) = sample {
                    let name = zone.zone().name;
                    match zone.on_fix(p.seq, p.x, p.y) {
                        ZoneEvent::FirstFix => log!(app, "zone {}: first fix at ({}, {}), logic on", name, p.x, p.y),
                        ZoneEvent::Request => work = Some(Work::Zone(p.x, p.y)),
                        ZoneEvent::Left { was_open } => {
                            match zone_session.take() {
                                Some(s) if was_open => {
                                    let mut f = [0u8; frame::MAX_FRAME];
                                    let n = frame::encode(&mut f, frame::KIND_ZONE_EXIT, s, &[zone.zone().id]);
                                    app.send(&f[..n]);
                                    log!(app, "zone {}: left at ({}, {}), session closed s={:02X}", name, p.x, p.y, s);
                                }
                                _ => log!(app, "zone {}: left at ({}, {})", name, p.x, p.y),
                            }
                            idle_color = Color::Blue;
                            led::set(idle_color);
                        }
                        _ => {}
                    }
                    if now.wrapping_sub(last_pos_log) >= POS_LOG_US {
                        match p.src {
                            Source::Lh2 if lh2_seq != logged_seq => {
                                logged_seq = lh2_seq;
                                last_pos_log = now;
                                logged_sim = None;
                                log!(app, "pos x={} y={} seq={} (lh2)", p.x, p.y, lh2_seq);
                            }
                            Source::Sim if logged_sim != Some((p.x, p.y)) => {
                                logged_sim = Some((p.x, p.y));
                                last_pos_log = now;
                                log!(app, "pos x={} y={} (sim)", p.x, p.y);
                            }
                            _ => {}
                        }
                    }
                }
            }

            let unhandled = rx::UNHANDLED.load(core::sync::atomic::Ordering::Relaxed);
            if unhandled != unhandled_seen {
                unhandled_seen = unhandled;
                log!(app, "irq: unexpected IRQ {} disabled", unhandled.wrapping_sub(1));
            }
        }
        let Some(work) = work else { continue };

        run += 1;
        session = session.wrapping_add(1);
        led::set(Color::Purple);
        let zone_id = match work {
            Work::Run(nonce) => {
                last_nonce = Some(nonce);
                log!(app, "hs {} s={:02X}: trigger {:02X}", run, session, nonce);
                None
            }
            Work::Zone(x, y) => {
                log!(app, "hs {} s={:02X}: zone {} request at ({}, {})", run, session, zone.zone().name, x, y);
                Some(zone.zone().id)
            }
        };

        let result = app.handshake(run, session, zone_id);
        let accepted = result.is_ok();
        match result {
            Ok(s) => {
                idle_color = Color::Green;
                log!(
                    app,
                    "hs {} s={:02X}: OK m1={} m2={} m3={} m4={} tx={}/{} t={}ms cpu={}ms key={:02x}{:02x}{:02x}{:02x}",
                    run, session, s.m1, s.m2, s.m3, s.m4, s.sends_m1, s.sends_m3,
                    s.total_us / 1000, s.cpu_us / 1000,
                    s.key_id[0], s.key_id[1], s.key_id[2], s.key_id[3]
                );
            }
            Err(f) => {
                idle_color = Color::Red;
                match f {
                    Failure::NoReply(k) => log!(app, "hs {} s={:02X}: FAIL no m{} after {} sends", run, session, k, SENDS),
                    Failure::Edhoc(step, e) => log!(app, "hs {} s={:02X}: FAIL {}: {:?}", run, session, step, e),
                    Failure::Host(code) => log!(app, "hs {} s={:02X}: FAIL host error {}", run, session, code),
                }
            }
        }
        if zone_id.is_some() {
            let name = zone.zone().name;
            match zone.on_result(accepted) {
                ZoneEvent::Opened => {
                    zone_session = Some(session);
                    log!(app, "zone {}: session open s={:02X}", name, session);
                }
                _ => log!(app, "zone {}: refused s={:02X}", name, session),
            }
        }
        led::set(idle_color);
        // Triggers that arrived during the handshake are ignored, not queued;
        // setpos frames are kept.
        while let Some(n) = rx::pop(&mut rxbuf) {
            app.take_setpos(&rxbuf[..n]);
        }
        let dropped = rx::DROPPED.load(core::sync::atomic::Ordering::Relaxed);
        if dropped != 0 {
            log!(app, "rx: {} frames dropped (queue full)", dropped);
        }
    }
}
