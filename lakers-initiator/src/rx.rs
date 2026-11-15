//! Downlink: the device interrupt table, the IPC handler, and a small queue
//! between the handler and the main loop.
//!
//! Path of a host-to-robot frame in swarmit 0.12.0: the network core's mari
//! callback stages any payload that is not a swarmit control type and is for
//! this node (or broadcast) while the app runs, copies it to the shared
//! `rx_pdu` and raises IPC channel 1 (RADIO_RX). The bootloader has retargeted
//! IPC_IRQn to the non-secure world, so the app's IPC handler runs and calls
//! the `swarmit_ipc_isr` veneer, which clears the event and hands `rx_pdu` to
//! our callback.

use core::cell::UnsafeCell;
use core::sync::atomic::{AtomicU32, AtomicUsize, Ordering};

use swarmit_nsc as sw;

use crate::frame;

/// nRF5340 application core: IPC is IRQ 42, the highest is CRYPTOCELL (68).
const IPC_IRQN: usize = 42;
const N_IRQ: usize = 69;

pub union Vector {
    handler: unsafe extern "C" fn(),
    _reserved: usize,
}

extern "C" {
    fn DefaultHandler();
}

/// The device part of the vector table (cortex-m-rt `device` feature): every
/// IRQ goes to cortex-m-rt's DefaultHandler except IPC.
#[link_section = ".vector_table.interrupts"]
#[no_mangle]
pub static __INTERRUPTS: [Vector; N_IRQ] = {
    let mut v = [const {
        Vector {
            handler: DefaultHandler,
        }
    }; N_IRQ];
    v[IPC_IRQN] = Vector { handler: IPC };
    v
};

/// IPC_IRQHandler. Only RADIO_RX is ours to clear; the veneer does it.
#[no_mangle]
pub unsafe extern "C" fn IPC() {
    sw::ipc_isr(on_downlink);
}

/// Enable IPC_IRQn in the (non-secure) NVIC. The bootloader already enabled it
/// from the secure side before retargeting; doing it again is harmless.
pub fn enable_irq() {
    const NVIC_ISER: *mut u32 = 0xE000_E100 as *mut u32;
    unsafe {
        NVIC_ISER
            .add(IPC_IRQN / 32)
            .write_volatile(1 << (IPC_IRQN % 32))
    };
}

const SLOTS: usize = 4;
pub const SLOT_LEN: usize = 255;

struct Ring {
    buf: UnsafeCell<[[u8; SLOT_LEN]; SLOTS]>,
    len: UnsafeCell<[usize; SLOTS]>,
}

// Single producer (the IPC handler) and single consumer (the main loop),
// synchronized by HEAD/TAIL below.
unsafe impl Sync for Ring {}

static RING: Ring = Ring {
    buf: UnsafeCell::new([[0; SLOT_LEN]; SLOTS]),
    len: UnsafeCell::new([0; SLOTS]),
};
static HEAD: AtomicUsize = AtomicUsize::new(0); // written by the handler
static TAIL: AtomicUsize = AtomicUsize::new(0); // written by the main loop
/// Frames of ours dropped because the queue was full.
pub static DROPPED: AtomicU32 = AtomicU32::new(0);
/// Downlink frames seen that were not ours (wrong magic).
pub static FOREIGN: AtomicU32 = AtomicU32::new(0);

fn slot_buf(slot: usize) -> *mut [u8; SLOT_LEN] {
    unsafe { (RING.buf.get() as *mut [u8; SLOT_LEN]).add(slot) }
}

fn slot_len(slot: usize) -> *mut usize {
    unsafe { (RING.len.get() as *mut usize).add(slot) }
}

/// Called by the secure side, in handler mode, with the staged mari payload.
/// Keeps only frames with our magic byte; never calls a veneer.
extern "C" fn on_downlink(data: *const u8, len: usize) {
    if data.is_null() || len == 0 || len > SLOT_LEN {
        return;
    }
    if unsafe { data.read_volatile() } != frame::MAGIC {
        FOREIGN.fetch_add(1, Ordering::Relaxed);
        return;
    }
    let head = HEAD.load(Ordering::Relaxed);
    let tail = TAIL.load(Ordering::Acquire);
    if head.wrapping_sub(tail) >= SLOTS {
        DROPPED.fetch_add(1, Ordering::Relaxed);
        return;
    }
    let slot = head % SLOTS;
    // Only this slot is borrowed: the main loop may be reading another one.
    unsafe {
        let dst = &mut *slot_buf(slot);
        for (i, b) in dst.iter_mut().take(len).enumerate() {
            *b = data.add(i).read_volatile();
        }
        *slot_len(slot) = len;
    }
    HEAD.store(head.wrapping_add(1), Ordering::Release);
}

/// Take the oldest queued frame into `out`; returns its length.
pub fn pop(out: &mut [u8; SLOT_LEN]) -> Option<usize> {
    let tail = TAIL.load(Ordering::Relaxed);
    let head = HEAD.load(Ordering::Acquire);
    if tail == head {
        return None;
    }
    let slot = tail % SLOTS;
    let len = unsafe {
        let len = *slot_len(slot);
        out[..len].copy_from_slice(&(&*slot_buf(slot))[..len]);
        len
    };
    TAIL.store(tail.wrapping_add(1), Ordering::Release);
    Some(len)
}
