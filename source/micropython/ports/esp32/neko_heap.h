#pragma once

#include <stdbool.h>

// Create the watermark watchdog task, but leave it DISARMED by default.
// Automatic wiping during boot caused an endless soft-reset loop (black screen,
// no console output), so auto-arming is now opt-in via nekoheap.arm(True).
void neko_heap_start_watchdog(void);
void neko_heap_stop_watchdog(void);

// True once the watchdog (or a script) asked for a hard heap wipe.
// Always false after a wipe has been performed in this power cycle.
bool neko_heap_wipe_requested(void);
void neko_heap_clear_request(void);

// Call right after gc_wipe(): at most one hard wipe per power cycle.
void neko_heap_mark_wiped(void);
