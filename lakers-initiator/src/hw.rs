//! The few non-secure peripherals this app drives directly: TIMER0 as a clock
//! and the DotBot v3 RGB LED. The bootloader leaves both to the non-secure
//! world (swarmit 0.12.0 `device/bootloader/Source/main.c`: TIMER0 via
//! `tz_configure_periph_non_secure`, and GPIO ports 0 and 1 with `PERM = 0`
//! except the LH2 and battery pins).

/// TIMER0, non-secure alias, free-running at 1 MHz (same as lakers-selftest).
pub mod timer0 {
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

    /// Microseconds since `start` (wraps after ~71 min; use `wrapping_sub`).
    /// Thread context only: it shares CC0 with nothing else, but is not reentrant.
    pub fn now_us() -> u32 {
        unsafe {
            TASKS_CAPTURE0.write_volatile(1);
            CC0.read_volatile()
        }
    }
}

/// The DotBot v3 RGB LED, driven as three plain GPIOs (active high), on the
/// pins DotBot-libs `bsp/conf/dotbot_v3_config.h` names for the PWM driver:
/// red P0.22, green P0.23, blue P1.05.
pub mod led {
    const P0: usize = 0x4084_2500; // NRF_P0_NS
    const P1: usize = 0x4084_2800; // NRF_P1_NS
    const OUTSET: usize = 0x008;
    const OUTCLR: usize = 0x00C;
    const DIRSET: usize = 0x018;

    const RED: (usize, u32) = (P0, 22);
    const GREEN: (usize, u32) = (P0, 23);
    const BLUE: (usize, u32) = (P1, 5);

    #[derive(Clone, Copy)]
    pub enum Color {
        Off,
        Blue,
        Yellow,
        Green,
        Red,
    }

    fn reg(port: usize, off: usize) -> *mut u32 {
        (port + off) as *mut u32
    }

    fn write(pin: (usize, u32), on: bool) {
        let off = if on { OUTSET } else { OUTCLR };
        unsafe { reg(pin.0, off).write_volatile(1 << pin.1) }
    }

    /// Configure the three pins as outputs, LED off.
    pub fn init() {
        for pin in [RED, GREEN, BLUE] {
            write(pin, false);
            unsafe { reg(pin.0, DIRSET).write_volatile(1 << pin.1) }
        }
    }

    pub fn set(color: Color) {
        let (r, g, b) = match color {
            Color::Off => (false, false, false),
            Color::Blue => (false, false, true),
            Color::Yellow => (true, true, false),
            Color::Green => (false, true, false),
            Color::Red => (true, false, false),
        };
        write(RED, r);
        write(GREEN, g);
        write(BLUE, b);
    }
}
