/*
 * nekoheap -- C-level hard reset for the MicroPython heap.
 *
 * The stock gc.collect() only sweeps: it never returns the extra split-heap
 * areas to the system and it never removes fragmentation, so on this board a
 * "collected" heap is still a heap that keeps running out of big blocks.
 *
 * This module does the other thing: when the live heap passes a threshold
 * (66% by default) a watchdog task raises a pending KeyboardInterrupt, the
 * script unwinds, and the soft-reset path calls gc_wipe() to hand every extra
 * area back to the IDF allocator and zero the primary area's allocation table.
 * That is a power-on state, not a defragmentation: total reset, nothing kept.
 */

#include <stdio.h>

#include "py/runtime.h"
#include "py/gc.h"
#include "py/mpstate.h"
#include "py/mphal.h"
#include "py/mpthread.h"

#include "neko_heap.h"

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#if MICROPY_GC_SPLIT_HEAP

#define NEKO_DEFAULT_LIMIT_PCT  (88)
#define NEKO_WATCHDOG_PERIOD_MS (200)

static volatile uint8_t s_limit_pct = NEKO_DEFAULT_LIMIT_PCT;
static volatile bool s_wipe_req = false;
// 自动看门狗默认【关闭】。v3 的黑屏根因就是它在开机时被高水位触发，
// 导致「_boot.py -> wipe -> soft_reset -> _boot.py」无限重启：屏幕来不及亮，
// USB 串口反复重枚举，用户连一条日志都读不到。现在只有用户显式 arm(True)
// 才自动判定；统计接口和手动 wipe 一直可用。
static volatile bool s_armed = false;
static volatile bool s_watchdog_running = false;
static volatile uint32_t s_wipe_count = 0;
// 一次上电最多允许一次硬清空，彻底杜绝任何形式的重启循环。
// 该标志只在掉电/硬件复位时清零，软复位（goto soft_reset）不会重置它。
static volatile bool s_wipe_done = false;
// 每次软复位都要重新计时，否则第二次启动后预热窗口早已过期。
static TickType_t s_arm_tick = 0;
#define NEKO_WARMUP_MS  (10000)

// Read the heap watermark.  gc_info_fast() takes the GC mutex when threading is
// enabled; when it is not, the numbers may be one allocation stale, which is
// exactly the accuracy a watermark needs.
static void neko_heap_read(size_t *used, size_t *total, size_t *free_bytes) {
    gc_info_t info;
    gc_info_fast(&info);
    *used = info.used;
    *total = info.total;
    *free_bytes = info.free;
}

static bool neko_heap_over(size_t *used_out, size_t *total_out) {
    size_t used, total, free_bytes;
    neko_heap_read(&used, &total, &free_bytes);
    if (used_out) {
        *used_out = used;
    }
    if (total_out) {
        *total_out = total;
    }
    if (total == 0) {
        return false;
    }
    return used * 100 >= total * (size_t)s_limit_pct;
}

static void neko_heap_watchdog_task(void *arg) {
    (void)arg;
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(NEKO_WATCHDOG_PERIOD_MS));
        if (!s_armed || s_wipe_req || s_wipe_done) {
            continue;
        }
        if ((TickType_t)(xTaskGetTickCount() - s_arm_tick) < pdMS_TO_TICKS(NEKO_WARMUP_MS)) {
            continue;
        }
        if (neko_heap_over(NULL, NULL)) {
            s_wipe_req = true;
            s_wipe_count++;
            // Unwind whatever bytecode is running; the soft-reset path picks
            // the request up and performs the actual wipe.
            mp_sched_keyboard_interrupt();
        }
    }
}

void neko_heap_start_watchdog(void) {
    // 每次软复位都重置预热计时；但【不】自动 arm，自动判定必须由用户显式开启。
    s_arm_tick = xTaskGetTickCount();
    if (s_watchdog_running) {
        return;
    }
    s_watchdog_running = true;
    xTaskCreatePinnedToCore(neko_heap_watchdog_task, "nekoheap", 3072 / sizeof(StackType_t),
        NULL, tskIDLE_PRIORITY + 1, NULL, 0);
}

void neko_heap_stop_watchdog(void) {
    s_armed = false;
}

bool neko_heap_wipe_requested(void) {
    return s_wipe_req && !s_wipe_done;
}

void neko_heap_clear_request(void) {
    s_wipe_req = false;
}

// gc_wipe() 真正执行完以后调用：本次上电不再允许第二次硬清空。
void neko_heap_mark_wiped(void) {
    s_wipe_done = true;
    s_wipe_req = false;
    s_armed = false;
}

// ---------------------------------------------------------------------------
// nekoheap module
// ---------------------------------------------------------------------------

static mp_obj_t nekoheap_total(void) {
    size_t used, total, free_bytes;
    neko_heap_read(&used, &total, &free_bytes);
    return mp_obj_new_int_from_uint(total);
}
static MP_DEFINE_CONST_FUN_OBJ_0(nekoheap_total_obj, nekoheap_total);

static mp_obj_t nekoheap_used(void) {
    size_t used, total, free_bytes;
    neko_heap_read(&used, &total, &free_bytes);
    return mp_obj_new_int_from_uint(used);
}
static MP_DEFINE_CONST_FUN_OBJ_0(nekoheap_used_obj, nekoheap_used);

static mp_obj_t nekoheap_free(void) {
    size_t used, total, free_bytes;
    neko_heap_read(&used, &total, &free_bytes);
    return mp_obj_new_int_from_uint(free_bytes);
}
static MP_DEFINE_CONST_FUN_OBJ_0(nekoheap_free_obj, nekoheap_free);

static mp_obj_t nekoheap_percent(void) {
    size_t used, total, free_bytes;
    neko_heap_read(&used, &total, &free_bytes);
    if (total == 0) {
        return MP_OBJ_NEW_SMALL_INT(0);
    }
    return MP_OBJ_NEW_SMALL_INT((mp_int_t)(used * 100 / total));
}
static MP_DEFINE_CONST_FUN_OBJ_0(nekoheap_percent_obj, nekoheap_percent);

static mp_obj_t nekoheap_limit(size_t n_args, const mp_obj_t *args) {
    if (n_args == 1) {
        mp_int_t pct = mp_obj_get_int(args[0]);
        if (pct < 10) {
            pct = 10;
        } else if (pct > 95) {
            pct = 95;
        }
        s_limit_pct = (uint8_t)pct;
    }
    return MP_OBJ_NEW_SMALL_INT((mp_int_t)s_limit_pct);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(nekoheap_limit_obj, 0, 1, nekoheap_limit);

// Returns True when the heap is already past the watermark.  Scripts call this
// from their idle loop; it also arms the wipe for the next soft reset, so the
// caller only has to unwind.
static mp_obj_t nekoheap_poll(void) {
    // 只读水位，不置请求位。自动置位曾被 _boot.py / 编辑器保存流程调用，
    // 造成开机即无限软复位。需要清空请显式调用 wipe()。
    if (s_wipe_done) {
        return mp_const_false;
    }
    return mp_obj_new_bool(neko_heap_over(NULL, NULL));
}
static MP_DEFINE_CONST_FUN_OBJ_0(nekoheap_poll_obj, nekoheap_poll);

static mp_obj_t nekoheap_pending(void) {
    return mp_obj_new_bool(s_wipe_req && !s_wipe_done);
}
static MP_DEFINE_CONST_FUN_OBJ_0(nekoheap_pending_obj, nekoheap_pending);

// Ask for a wipe regardless of the watermark (the "clean memory" button).
static mp_obj_t nekoheap_wipe(void) {
    // 手动请求：本次上电只允许一次，且必须由用户/命令面板主动发起。
    if (s_wipe_done) {
        return mp_const_false;
    }
    s_wipe_req = true;
    s_wipe_count++;
    return mp_const_true;
}
static MP_DEFINE_CONST_FUN_OBJ_0(nekoheap_wipe_obj, nekoheap_wipe);

static mp_obj_t nekoheap_clear(void) {
    s_wipe_req = false;
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_0(nekoheap_clear_obj, nekoheap_clear);

static mp_obj_t nekoheap_arm(size_t n_args, const mp_obj_t *args) {
    if (n_args == 1) {
        if (mp_obj_is_true(args[0]) && !s_wipe_done) {
            s_arm_tick = xTaskGetTickCount();
            s_armed = true;
        } else {
            s_armed = false;
        }
    }
    return mp_obj_new_bool(s_armed);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(nekoheap_arm_obj, 0, 1, nekoheap_arm);

static mp_obj_t nekoheap_wipes(void) {
    return mp_obj_new_int_from_uint(s_wipe_count);
}
static MP_DEFINE_CONST_FUN_OBJ_0(nekoheap_wipes_obj, nekoheap_wipes);

// (total, used, free, percent) in one call -- handy for a status line.
static mp_obj_t nekoheap_stats(void) {
    size_t used, total, free_bytes;
    neko_heap_read(&used, &total, &free_bytes);
    mp_obj_t t[4] = {
        mp_obj_new_int_from_uint(total),
        mp_obj_new_int_from_uint(used),
        mp_obj_new_int_from_uint(free_bytes),
        MP_OBJ_NEW_SMALL_INT(total ? (mp_int_t)(used * 100 / total) : 0),
    };
    return mp_obj_new_tuple(4, t);
}
static MP_DEFINE_CONST_FUN_OBJ_0(nekoheap_stats_obj, nekoheap_stats);

static const mp_rom_map_elem_t nekoheap_module_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_nekoheap) },
    { MP_ROM_QSTR(MP_QSTR_total), MP_ROM_PTR(&nekoheap_total_obj) },
    { MP_ROM_QSTR(MP_QSTR_used), MP_ROM_PTR(&nekoheap_used_obj) },
    { MP_ROM_QSTR(MP_QSTR_free), MP_ROM_PTR(&nekoheap_free_obj) },
    { MP_ROM_QSTR(MP_QSTR_percent), MP_ROM_PTR(&nekoheap_percent_obj) },
    { MP_ROM_QSTR(MP_QSTR_limit), MP_ROM_PTR(&nekoheap_limit_obj) },
    { MP_ROM_QSTR(MP_QSTR_poll), MP_ROM_PTR(&nekoheap_poll_obj) },
    { MP_ROM_QSTR(MP_QSTR_pending), MP_ROM_PTR(&nekoheap_pending_obj) },
    { MP_ROM_QSTR(MP_QSTR_wipe), MP_ROM_PTR(&nekoheap_wipe_obj) },
    { MP_ROM_QSTR(MP_QSTR_clear), MP_ROM_PTR(&nekoheap_clear_obj) },
    { MP_ROM_QSTR(MP_QSTR_arm), MP_ROM_PTR(&nekoheap_arm_obj) },
    { MP_ROM_QSTR(MP_QSTR_wipes), MP_ROM_PTR(&nekoheap_wipes_obj) },
    { MP_ROM_QSTR(MP_QSTR_stats), MP_ROM_PTR(&nekoheap_stats_obj) },
};
static MP_DEFINE_CONST_DICT(nekoheap_module_globals, nekoheap_module_globals_table);

const mp_obj_module_t nekoheap_module = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&nekoheap_module_globals,
};

MP_REGISTER_MODULE(MP_QSTR_nekoheap, nekoheap_module);

#else // !MICROPY_GC_SPLIT_HEAP

void neko_heap_start_watchdog(void) {}
void neko_heap_stop_watchdog(void) {}
bool neko_heap_wipe_requested(void) {
    return false;
}
void neko_heap_clear_request(void) {}
void neko_heap_mark_wiped(void) {}

#endif // MICROPY_GC_SPLIT_HEAP
