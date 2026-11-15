//! The robot side of the charging zone (milestone 1: robots carried by hand).
//!
//! One state machine, driven by the robot's own LH2 fix (swarmit
//! `get_fix`: a solve sequence number and a position in mm, site frame):
//!
//! ```text
//!   NO_FIX --first fresh fix--> FREE --3 fresh fixes inside rect + margin--> REQUESTING
//!   REQUESTING --LAKE handshake OK--> AUTHORIZED      (session open, billed to this robot)
//!   REQUESTING --refused or no answer--> REFUSED
//!   AUTHORIZED / REFUSED --3 fresh fixes outside rect + margin + hysteresis--> FREE
//! ```
//!
//! - Without a fix (no calibration, no Lighthouse in view, sequence 0, or the
//!   (0, 0) that swarmit's shared RAM holds before the first solve), the
//!   machine stays in NO_FIX and never asks for anything: the app behaves as
//!   it did before zones (Run triggers only).
//! - Only a fresh fix counts (its sequence differs from the last one seen), so
//!   a stale position read twice cannot push the machine forward. Three in a
//!   row are needed on the way in and on the way out (jitter at the line).
//! - The exit boundary is wider than the entry one by `hysteresis_mm`, so a
//!   robot held at the line does not flap between asking and leaving.
//! - Losing the fix inside the zone keeps the state: a session stays open
//!   until the robot is seen outside. The charger also closes it from the
//!   secure-side STATUS position (host/zones.py).
//! - REFUSED is left only by leaving; asking again needs a new approach.
//!
//! `no_std`, no allocation, no hardware: tested on the host with
//! `cargo test -p lake-zone --target <host triple>`.

#![no_std]

/// An axis-aligned rectangle, mm, site frame: `[x, x + w) x [y, y + h)`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

impl Rect {
    /// The rectangle grown by `d` mm on every side.
    pub const fn grow(&self, d: i32) -> Rect {
        Rect {
            x: self.x - d,
            y: self.y - d,
            w: self.w + 2 * d,
            h: self.h + 2 * d,
        }
    }

    pub fn contains(&self, x: i64, y: i64) -> bool {
        let (x0, y0) = (self.x as i64, self.y as i64);
        x >= x0 && x < x0 + self.w as i64 && y >= y0 && y < y0 + self.h as i64
    }
}

/// One zone, as zones.toml describes it (the robot only needs the geometry).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Zone {
    /// Carried in the zone request frame, so the charger knows which zone.
    pub id: u8,
    pub name: &'static str,
    pub rect: Rect,
    /// Ask for access once inside `rect` grown by this much.
    pub margin_mm: i32,
    /// Count as gone once outside `rect` grown by `margin_mm + hysteresis_mm`.
    pub hysteresis_mm: i32,
}

impl Zone {
    pub const fn entry_area(&self) -> Rect {
        self.rect.grow(self.margin_mm)
    }

    pub const fn exit_area(&self) -> Rect {
        self.rect.grow(self.margin_mm + self.hysteresis_mm)
    }
}

include!(concat!(env!("OUT_DIR"), "/zones.rs"));

/// Fresh fixes in a row needed to enter or to leave.
pub const DEBOUNCE: u8 = 3;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum State {
    /// No fix since start: zone logic off.
    NoFix,
    /// Outside the zone, no session.
    Free,
    /// At the line, the LAKE handshake is running.
    Requesting,
    /// The charger accepted: charging session open.
    Authorized,
    /// The charger refused, or did not answer.
    Refused,
}

/// What the caller has to do after a step.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Event {
    None,
    /// The first fresh fix: zone logic is now on.
    FirstFix,
    /// Run the LAKE handshake for this zone now, then call [`ZoneFsm::on_result`].
    Request,
    /// Handshake accepted: session open.
    Opened,
    /// Handshake refused or failed.
    Refused,
    /// The robot left the zone; `was_open`: a session was open and is now closed.
    Left { was_open: bool },
}

pub struct ZoneFsm {
    zone: Zone,
    state: State,
    last_seq: u32,
    count: u8,
}

impl ZoneFsm {
    pub const fn new(zone: Zone) -> Self {
        ZoneFsm {
            zone,
            state: State::NoFix,
            last_seq: 0,
            count: 0,
        }
    }

    pub fn state(&self) -> State {
        self.state
    }

    pub fn zone(&self) -> &Zone {
        &self.zone
    }

    /// Whether `(seq, x, y)` from `get_fix` is a usable, new measurement.
    pub fn is_fresh(&self, seq: u32, x: u32, y: u32) -> bool {
        seq != 0 && seq != self.last_seq && !(x == 0 && y == 0)
    }

    /// Feed one `get_fix` reading. Call it as often as convenient: stale or
    /// empty readings are ignored.
    pub fn on_fix(&mut self, seq: u32, x: u32, y: u32) -> Event {
        if !self.is_fresh(seq, x, y) {
            return Event::None;
        }
        self.last_seq = seq;
        let (x, y) = (x as i64, y as i64);
        match self.state {
            State::NoFix => {
                self.state = State::Free;
                self.count = 0;
                match self.free_step(x, y) {
                    Event::None => Event::FirstFix,
                    e => e,
                }
            }
            State::Free => self.free_step(x, y),
            State::Requesting => Event::None,
            State::Authorized | State::Refused => {
                if self.zone.exit_area().contains(x, y) {
                    self.count = 0;
                    return Event::None;
                }
                self.count += 1;
                if self.count < DEBOUNCE {
                    return Event::None;
                }
                let was_open = self.state == State::Authorized;
                self.state = State::Free;
                self.count = 0;
                Event::Left { was_open }
            }
        }
    }

    fn free_step(&mut self, x: i64, y: i64) -> Event {
        if !self.zone.entry_area().contains(x, y) {
            self.count = 0;
            return Event::None;
        }
        self.count += 1;
        if self.count < DEBOUNCE {
            return Event::None;
        }
        self.state = State::Requesting;
        self.count = 0;
        Event::Request
    }

    /// The outcome of the handshake started on [`Event::Request`].
    pub fn on_result(&mut self, accepted: bool) -> Event {
        if self.state != State::Requesting {
            return Event::None;
        }
        self.count = 0;
        if accepted {
            self.state = State::Authorized;
            Event::Opened
        } else {
            self.state = State::Refused;
            Event::Refused
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const Z: Zone = Zone {
        id: 7,
        name: "test",
        rect: Rect { x: 1100, y: 900, w: 800, h: 1000 },
        margin_mm: 100,
        hysteresis_mm: 50,
    };

    /// Feeds positions with an increasing sequence; returns every non-None event.
    struct Feed {
        fsm: ZoneFsm,
        seq: u32,
    }

    impl Feed {
        fn new() -> Self {
            Feed { fsm: ZoneFsm::new(Z), seq: 0 }
        }
        fn fix(&mut self, x: u32, y: u32) -> Event {
            self.seq += 1;
            self.fsm.on_fix(self.seq, x, y)
        }
        fn n(&mut self, n: usize, x: u32, y: u32) -> Event {
            let mut last = Event::None;
            for _ in 0..n {
                let e = self.fix(x, y);
                if e != Event::None {
                    last = e;
                }
            }
            last
        }
    }

    #[test]
    fn charger_zone_is_baked_from_zones_toml() {
        assert_eq!(CHARGER.name, "charger");
        assert_eq!(CHARGER.id, 1);
        assert_eq!(CHARGER.rect, Rect { x: 1100, y: 900, w: 800, h: 1000 });
        assert_eq!((CHARGER.margin_mm, CHARGER.hysteresis_mm), (100, 50));
    }

    #[test]
    fn rect_edges() {
        assert!(Z.rect.contains(1100, 900));
        assert!(!Z.rect.contains(1900, 900)); // right edge excluded
        assert!(Z.entry_area().contains(1000, 800));
        assert!(!Z.entry_area().contains(999, 800));
        assert!(Z.exit_area().contains(950, 750));
        assert!(!Z.exit_area().contains(949, 750));
    }

    #[test]
    fn no_fix_means_no_zone_logic() {
        let mut f = Feed::new();
        // sequence 0 (no solve yet), even with a position inside the zone
        for _ in 0..10 {
            assert_eq!(f.fsm.on_fix(0, 1500, 1400), Event::None);
        }
        // (0, 0) with a moving sequence: the pre-solve shared RAM value
        assert_eq!(f.n(10, 0, 0), Event::None);
        assert_eq!(f.fsm.state(), State::NoFix);
    }

    #[test]
    fn stale_fix_does_not_count() {
        let mut f = Feed::new();
        assert_eq!(f.fix(500, 500), Event::FirstFix);
        assert_eq!(f.fsm.state(), State::Free);
        // the same solve read ten times: one fresh fix, not ten
        f.seq += 1;
        let s = f.seq;
        for _ in 0..10 {
            assert_eq!(f.fsm.on_fix(s, 1500, 1400), Event::None);
        }
        assert_eq!(f.fsm.state(), State::Free);
        assert_eq!(f.fix(1500, 1400), Event::None);
        assert_eq!(f.fix(1500, 1400), Event::Request);
    }

    #[test]
    fn carried_in_and_out_with_a_session() {
        let mut f = Feed::new();
        assert_eq!(f.n(5, 600, 1400), Event::FirstFix);
        assert_eq!(f.fsm.state(), State::Free);
        // into the margin band (inside rect + 100, outside rect)
        assert_eq!(f.fix(1050, 1400), Event::None);
        assert_eq!(f.fix(1050, 1400), Event::None);
        assert_eq!(f.fix(1050, 1400), Event::Request);
        assert_eq!(f.fsm.state(), State::Requesting);
        // fixes while the handshake runs change nothing
        assert_eq!(f.n(5, 600, 1400), Event::None);
        assert_eq!(f.fsm.on_result(true), Event::Opened);
        assert_eq!(f.fsm.state(), State::Authorized);
        // deeper in, then back to the line: still inside the exit area
        assert_eq!(f.n(10, 1500, 1400), Event::None);
        assert_eq!(f.n(10, 960, 1400), Event::None);
        // out past rect + margin + hysteresis
        assert_eq!(f.fix(900, 1400), Event::None);
        assert_eq!(f.fix(900, 1400), Event::None);
        assert_eq!(f.fix(900, 1400), Event::Left { was_open: true });
        assert_eq!(f.fsm.state(), State::Free);
    }

    #[test]
    fn refused_stays_refused_until_it_leaves() {
        let mut f = Feed::new();
        f.n(1, 600, 1400);
        assert_eq!(f.n(3, 1500, 1400), Event::Request);
        assert_eq!(f.fsm.on_result(false), Event::Refused);
        // inside: no new request
        assert_eq!(f.n(20, 1500, 1400), Event::None);
        assert_eq!(f.fsm.state(), State::Refused);
        assert_eq!(f.n(3, 100, 100), Event::Left { was_open: false });
        // a new approach asks again
        assert_eq!(f.n(3, 1500, 1400), Event::Request);
    }

    #[test]
    fn jitter_at_the_line_needs_three_in_a_row() {
        let mut f = Feed::new();
        f.n(1, 600, 1400);
        for _ in 0..10 {
            assert_eq!(f.fix(1050, 1400), Event::None); // in the margin
            assert_eq!(f.fix(990, 1400), Event::None); // just outside it
        }
        assert_eq!(f.fsm.state(), State::Free);
        assert_eq!(f.n(3, 1050, 1400), Event::Request);
        f.fsm.on_result(true);
        for _ in 0..10 {
            assert_eq!(f.fix(940, 1400), Event::None); // outside the exit area
            assert_eq!(f.fix(960, 1400), Event::None); // back inside it
        }
        assert_eq!(f.fsm.state(), State::Authorized);
    }

    #[test]
    fn losing_the_fix_keeps_the_session() {
        let mut f = Feed::new();
        f.n(1, 600, 1400);
        f.n(3, 1500, 1400);
        f.fsm.on_result(true);
        let s = f.seq;
        for _ in 0..100 {
            assert_eq!(f.fsm.on_fix(s, 1500, 1400), Event::None);
        }
        assert_eq!(f.fsm.state(), State::Authorized);
    }

    #[test]
    fn result_outside_requesting_is_ignored() {
        let mut f = Feed::new();
        assert_eq!(f.fsm.on_result(true), Event::None);
        assert_eq!(f.fsm.state(), State::NoFix);
        f.n(1, 600, 1400);
        assert_eq!(f.fsm.on_result(false), Event::None);
        assert_eq!(f.fsm.state(), State::Free);
    }
}
