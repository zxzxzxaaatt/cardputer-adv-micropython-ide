// MP3 解码 + I2S 输出模块（Cardputer ADV / ES8311）
// 数据流：Python 从 SD 卡读 MP3 字节 -> feed() 写入环形缓冲
//         -> core0 上的 FreeRTOS 任务用 minimp3 解码 -> 重采样到 48kHz -> I2S 输出
// 这样音频输出不依赖 Python 主循环的时序，UI 刷新不会卡音。
#include "py/runtime.h"
#include "py/obj.h"
#include "py/mphal.h"

#include "driver/i2s_std.h"
#include "esp_err.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/idf_additions.h"

#include <string.h>
#include <math.h>

#define MINIMP3_IMPLEMENTATION
#define MINIMP3_ONLY_MP3
#include "minimp3.h"
#include "testmp3.h"

// 输出固定 44.1kHz：与社区实测可用的 CardPuter_Mp3_Adv / Mini-Mp3Player_Cardputer-Adv
// 保持一致（ES8311 由 BCLK 取时钟，0x01=0xB5 配的是 44.1/48k 通用单声道扬声器路径，
// 44.1k 是最稳的一档；48k 源由下面的线性插值重采样上来，音质损失可忽略）。
#define OUT_HZ      44100
#define OUT_FRAMES  512
// 内存瘦身：原 24KB 环形缓冲 + 8KB 输入缓冲在正常 128kbps 下也属于过量配置。
// 12KB 环形缓冲 @128kbps(16KB/s) 仍有 ~0.75s 抖动余量，足够 SD 卡流式喂数据。
// 静态 .bss 合计从 ~51KB 降到 ~27KB，是本次「打开即重启」的主要贡献项。
#define RING_SZ     12288
#define INBUF_SZ    4096

static i2s_chan_handle_t s_tx = NULL;
static i2s_chan_handle_t s_rx = NULL;   // 麦克风（与喇叭共享 BCLK/WS 的全双工 RX）
static TaskHandle_t      s_task = NULL;
static volatile int      s_exited = 0;  // 解码任务已自己退出（协作式关闭）

static mp3dec_t s_dec;
static volatile int      s_run = 0;
static volatile int      s_state = 0;      // 0=停止 1=播放 2=暂停
static volatile int      s_eof_in = 0;     // Python 已把文件读完
static volatile int      s_finished = 0;   // 解码器已把缓冲放完
static volatile int      s_vol = 80;       // 0..100
static volatile uint32_t s_samples = 0;    // 已解码的源采样帧数
static volatile uint32_t s_hz = 0;
static volatile uint32_t s_ch = 0;
static volatile uint32_t s_kbps = 0;
static volatile uint32_t s_underrun = 0;
static volatile uint32_t s_peak = 0;      // 最近一次输出的最大绝对值（诊断用）
static volatile int      s_idle = 0;     // 解码任务处于空闲（非播放）状态

static uint8_t  s_ring[RING_SZ];
static volatile uint32_t s_rw = 0;
static volatile uint32_t s_rr = 0;

static int32_t s_pos = 0;     // 重采样相位（16.16 定点）
static int16_t s_prev = 0;    // 上一帧最后一个样点

static int16_t s_mono[MINIMP3_MAX_SAMPLES_PER_FRAME];
static int16_t s_out[OUT_FRAMES * 2];

// ---------------- 环形缓冲（单生产者 / 单消费者） ----------------
static uint32_t ring_write(const uint8_t *src, uint32_t n) {
    uint32_t used = s_rw - s_rr;
    if (used >= RING_SZ) {
        return 0;
    }
    uint32_t space = RING_SZ - used;
    if (n > space) {
        n = space;
    }
    uint32_t w = s_rw % RING_SZ;
    uint32_t first = RING_SZ - w;
    if (first > n) {
        first = n;
    }
    memcpy(s_ring + w, src, first);
    if (n > first) {
        memcpy(s_ring, src + first, n - first);
    }
    __sync_synchronize();
    s_rw += n;
    return n;
}

static uint32_t ring_read(uint8_t *dst, uint32_t n) {
    uint32_t used = s_rw - s_rr;
    if (n > used) {
        n = used;
    }
    uint32_t r = s_rr % RING_SZ;
    uint32_t first = RING_SZ - r;
    if (first > n) {
        first = n;
    }
    memcpy(dst, s_ring + r, first);
    if (n > first) {
        memcpy(dst + first, s_ring, n - first);
    }
    __sync_synchronize();
    s_rr += n;
    return n;
}

// ---------------- I2S ----------------
static void write_pcm(const int16_t *buf, size_t frames) {
    size_t bw = 0;
    if (s_tx == NULL) {
        return;
    }
    // 有限超时（200ms）：I2S 时钟未就绪时绝不无限阻塞解码任务，
    // 否则任务永久挂起 -> 再点播放不断建任务 -> 内存耗尽拖垮整机。
    esp_err_t r = i2s_channel_write(s_tx, buf, frames * 4, &bw, pdMS_TO_TICKS(200));
    if (r != ESP_OK || bw != frames * 4) {
        s_underrun++;
        if (r == ESP_ERR_TIMEOUT) {
            static uint32_t s_to_cnt = 0;
            if ((++s_to_cnt % 200) == 1) {
                printf("MP3 write: I2S timeout (clock not running?)\n");
            }
        }
    }
}

// i2s_start 改为返回 esp_err_t：任何一步失败都逐层回滚已创建的资源并返回错误，
// 绝不使用 ESP_ERROR_CHECK —— 后者在失败时直接 abort()/panic，是「一打开就重启」
// 的硬触发点（I2S 内存/DMA 分配失败、通道被占用都会走到这里）。
static esp_err_t i2s_start(void) {
    esp_err_t err;
    i2s_chan_config_t cc = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_1, I2S_ROLE_MASTER);
    cc.auto_clear = true;
    // DMA 描述符 6->4、frame 256->128：动态 DMA 内存从 ~6KB 降到 ~2KB。
    cc.dma_desc_num = 4;
    cc.dma_frame_num = 128;
    err = i2s_new_channel(&cc, &s_tx, NULL);
    if (err != ESP_OK) {
        s_tx = NULL;
        return err;
    }

    // I2S 时钟/槽位参数与 M5Unified 的 Cardputer ADV Speaker 一致：
    // 默认宏已经是 256fs + Philips(bit_shift/left_align/ws_width=16)，逐字段等价。
    // 引脚 BCLK41/WS43/DOUT42，MCLK 不接（ES8311 由 0x01=0xB5 从 BCLK 取时钟）。
    i2s_std_config_t sc = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(OUT_HZ),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO),
        .gpio_cfg = {
            .mclk = I2S_GPIO_UNUSED,
            .bclk = GPIO_NUM_41,
            .ws   = GPIO_NUM_43,
            .dout = GPIO_NUM_42,
            .din  = I2S_GPIO_UNUSED,
        },
    };
    err = i2s_channel_init_std_mode(s_tx, &sc);
    if (err != ESP_OK) {
        goto fail;
    }

    err = i2s_channel_enable(s_tx);
    if (err != ESP_OK) {
        goto fail;
    }
    return ESP_OK;

fail:
    if (s_rx) {
        i2s_del_channel(s_rx);
        s_rx = NULL;
    }
    if (s_tx) {
        i2s_del_channel(s_tx);
        s_tx = NULL;
    }
    return err;
}

// ---------------- 解码任务 ----------------
static void process_frame(const int16_t *pcm, int frames, int ch, int hz) {
    if (frames <= 0) {
        return;
    }
    if (frames > MINIMP3_MAX_SAMPLES_PER_FRAME / 2) {
        frames = MINIMP3_MAX_SAMPLES_PER_FRAME / 2;
    }
    if (ch == 2) {
        for (int i = 0; i < frames; i++) {
            s_mono[i] = (int16_t)(((int)pcm[2 * i] + (int)pcm[2 * i + 1]) >> 1);
        }
    } else {
        for (int i = 0; i < frames; i++) {
            s_mono[i] = pcm[i];
        }
    }

    uint32_t step = ((uint32_t)hz << 16) / OUT_HZ;
    if (step < 1) {
        step = 1;
    }

    int32_t pos = s_pos;
    int outn = 0;
    int vol = s_vol;

    for (;;) {
        int32_t ip = pos >> 16;
        if (ip >= frames - 1) {
            break;
        }
        int32_t fr = pos & 0xFFFF;
        int32_t a = (ip < 0) ? s_prev : s_mono[ip];
        int32_t b = s_mono[ip + 1];
        int32_t v = a + (((b - a) * fr) >> 16);
        v = v * vol / 100;
        if (v > 32767) {
            v = 32767;
        } else if (v < -32768) {
            v = -32768;
        }
        s_out[outn * 2] = (int16_t)v;
        s_out[outn * 2 + 1] = (int16_t)v;
        {
            int32_t av = v < 0 ? -v : v;
            if (av > (int32_t)s_peak) {
                s_peak = (uint32_t)av;
            }
        }
        outn++;
        if (outn == OUT_FRAMES) {
            write_pcm(s_out, outn);
            outn = 0;
        }
        pos += step;
    }

    s_pos = pos - ((int32_t)frames << 16);
    s_prev = s_mono[frames - 1];
    if (outn > 0) {
        write_pcm(s_out, outn);
    }
}

static void mp3_task(void *arg) {
    (void)arg;
    static uint8_t inbuf[INBUF_SZ];
    static int16_t pcm[MINIMP3_MAX_SAMPLES_PER_FRAME];
    size_t inlen = 0;

    for (;;) {
        // 协作式关闭：Python 侧把 s_run 清 0 后，任务自己收尾退出，
        // deinit() 只负责等 s_exited。绝不在其它上下文去 vTaskDelete 一个
        // 正卡在 i2s_channel_write 里的任务——那会把 I2S 驱动的内部锁一起
        // 带走，下一次打开播放器就永久卡死（"点开卡住、必须重启"）。
        if (!s_run) {
            s_exited = 1;
            vTaskDelete(NULL);
        }

        if (s_state != 1) {
            // 暂停/停止：不再 disable/enable I2S 通道（auto_clear 会在 DMA
            // 欠载时自动补零），只安静等待，避免和 Python 侧的 deinit 抢通道。
            s_idle = 1;
            vTaskDelay(pdMS_TO_TICKS(20));
            continue;
        }
        s_idle = 0;

        // 补充输入数据
        if (inlen < 4096 && !(s_eof_in && (s_rw - s_rr) == 0)) {
            uint32_t n = ring_read(inbuf + inlen, INBUF_SZ - inlen);
            inlen += n;
            if (n == 0) {
                vTaskDelay(pdMS_TO_TICKS(8));
                continue;
            }
        }

        mp3dec_frame_info_t info;
        int samples = mp3dec_decode_frame(&s_dec, inbuf, (int)inlen, pcm, &info);

        if (info.frame_bytes <= 0) {
            if (s_eof_in && (s_rw - s_rr) == 0) {
                // 数据放完，缓冲里也没有完整帧了
                if (inlen < 4 || inlen < 1500) {
                    s_finished = 1;
                    s_state = 0;
                    memset(s_out, 0, sizeof(s_out));
                    write_pcm(s_out, OUT_FRAMES);
                    continue;
                }
            }
            if (inlen == INBUF_SZ) {
                // 缓冲塞满还找不到帧头，丢掉一半重新找同步
                memmove(inbuf, inbuf + INBUF_SZ / 2, INBUF_SZ / 2);
                inlen = INBUF_SZ / 2;
            } else {
                vTaskDelay(pdMS_TO_TICKS(5));
            }
            continue;
        }

        if (info.frame_bytes > 0 && (size_t)info.frame_bytes <= inlen) {
            memmove(inbuf, inbuf + info.frame_bytes, inlen - info.frame_bytes);
            inlen -= info.frame_bytes;
        } else {
            inlen = 0;
        }

        if (samples > 0) {
            s_hz = info.hz;
            s_ch = info.channels;
            s_kbps = info.bitrate_kbps;
            process_frame(pcm, samples, info.channels, info.hz);
            s_samples += (uint32_t)samples;
        }
    }
}

// ---------------- Python 接口 ----------------
static mp_obj_t mod_init(void) {
    if (s_task != NULL) {
        return mp_const_true;   // 已初始化，幂等
    }
    // 先起 I2S；失败就直接返回 False，绝不 abort、也不创建任务。
    // 这样 Python 侧能显示「音频初始化失败」并干净退出，而不是整机重启。
    esp_err_t err = i2s_start();
    if (err != ESP_OK) {
        // 诊断：把 I2S 失败原因打到串口，便于区分「通道被占用」(-107/-259 等)
        // 与「内存不足」(ESP_ERR_NO_MEM=257)。-1 表示通用失败。
        printf("MP3 init: i2s_start failed, err=%d (NO_MEM=257, INVALID_STATE=267)\n", (int)err);
        return mp_const_false;
    }
    mp3dec_init(&s_dec);
    // 清干净上一轮残留（切歌/重开都从这里开始）
    s_rw = 0;
    s_rr = 0;
    s_state = 0;
    s_eof_in = 0;
    s_finished = 0;
    s_samples = 0;
    s_pos = 0;
    s_prev = 0;
    s_underrun = 0;
    s_exited = 0;
    s_run = 1;
    // 栈 6144->4096：解码用 minimp3 的静态 pcm/状态都在 .bss，任务栈只需
    // 容纳局部变量与调用帧，4KB 足够并少占 2KB 动态内存。
    BaseType_t ok = xTaskCreatePinnedToCore(mp3_task, "mp3dec", 4096, NULL, 4, &s_task, 0);
    if (ok != pdPASS) {
        s_task = NULL;
        s_run = 0;
        if (s_rx) { i2s_channel_disable(s_rx); i2s_del_channel(s_rx); s_rx = NULL; }
        if (s_tx) { i2s_channel_disable(s_tx); i2s_del_channel(s_tx); s_tx = NULL; }
        return mp_const_false;
    }
    return mp_const_true;
}

static mp_obj_t mod_reset(void) {
    // 切歌/重开时必须在解码任务真的停下来之后再清环形缓冲，
    // 否则它会一边 memcpy 一边被清零（偶发杂音/卡顿）。用 s_idle 握一次手。
    s_state = 0;
    s_idle = 0;
    for (int i = 0; i < 30 && s_idle == 0; i++) {
        vTaskDelay(pdMS_TO_TICKS(10));
    }
    vTaskDelay(pdMS_TO_TICKS(20));
    s_rw = 0;
    s_rr = 0;
    mp3dec_init(&s_dec);
    s_samples = 0;
    s_eof_in = 0;
    s_finished = 0;
    s_pos = 0;
    s_prev = 0;
    s_underrun = 0;
    s_peak = 0;
    s_hz = 0;
    s_ch = 0;
    s_kbps = 0;
    return mp_const_none;
}

static mp_obj_t mod_feed(mp_obj_t buf) {
    mp_buffer_info_t bi;
    mp_get_buffer_raise(buf, &bi, MP_BUFFER_READ);
    uint32_t n = ring_write((const uint8_t *)bi.buf, bi.len);
    return mp_obj_new_int_from_uint(n);
}

static mp_obj_t mod_endfeed(void) {
    s_eof_in = 1;
    return mp_const_none;
}

static mp_obj_t mod_play(void) {
    if (s_finished == 0) {
        s_state = 1;
    }
    return mp_const_none;
}

static mp_obj_t mod_pause(void) {
    if (s_state == 1) {
        s_state = 2;
    }
    return mp_const_none;
}

static mp_obj_t mod_resume(void) {
    if (s_state == 2) {
        s_state = 1;
    }
    return mp_const_none;
}

static mp_obj_t mod_stop(void) {
    s_state = 0;
    return mp_const_none;
}

static mp_obj_t mod_volume(mp_obj_t v) {
    int n = mp_obj_get_int(v);
    if (n < 0) n = 0;
    if (n > 100) n = 100;
    s_vol = n;
    return mp_const_none;
}

// 轻量查询接口：只返回一个 small int（MicroPython 里是立即数，不分配堆对象）。
// Python 侧每 20ms 的 Tick 只调这几个，不再调 state() 去拼 9 元组——
// 旧版每帧在堆上新建 9 个整数 + 1 个元组，堆水位一高就会 MemoryError，
// 异常冒到 shell.main() 后 IDE 主循环直接退出、屏幕冻住（"卡住必须重启"）。
static mp_obj_t mod_ring_free(void) {
    uint32_t used = s_rw - s_rr;
    if (used > RING_SZ) {
        used = RING_SZ;
    }
    return mp_obj_new_int_from_uint(RING_SZ - used);
}
static MP_DEFINE_CONST_FUN_OBJ_0(mod_ring_free_obj, mod_ring_free);

static mp_obj_t mod_finished(void) {
    return mp_obj_new_bool(s_finished != 0);
}
static MP_DEFINE_CONST_FUN_OBJ_0(mod_finished_obj, mod_finished);

static mp_obj_t mod_kbps(void) {
    return mp_obj_new_int_from_uint(s_kbps);
}
static MP_DEFINE_CONST_FUN_OBJ_0(mod_kbps_obj, mod_kbps);

static mp_obj_t mod_position_ms(void) {
    uint32_t hz = s_hz;
    uint32_t ms = 0;
    if (hz > 0) {
        ms = (uint32_t)((uint64_t)s_samples * 1000ULL / hz);
    }
    return mp_obj_new_int_from_uint(ms);
}
static MP_DEFINE_CONST_FUN_OBJ_0(mod_position_ms_obj, mod_position_ms);

// 诊断用：返回 (已解码帧数, 环形缓冲占用, I2S 写超时次数, 最近输出峰值, 采样率, 状态)
// 只在按 T / 播放中低频查询，不进 20ms 热路径。
static mp_obj_t mod_stats(void) {
    mp_obj_t items[6] = {
        mp_obj_new_int_from_uint(s_samples),
        mp_obj_new_int_from_uint(s_rw - s_rr),
        mp_obj_new_int_from_uint(s_underrun),
        mp_obj_new_int_from_uint(s_peak),
        mp_obj_new_int_from_uint(s_hz),
        mp_obj_new_int(s_state),
    };
    return mp_obj_new_tuple(6, items);
}
static MP_DEFINE_CONST_FUN_OBJ_0(mod_stats_obj, mod_stats);

// 内置 MP3 自检：把烧进固件的一小段标准 MP3 直接灌进环形缓冲，
// 走和解码文件完全相同的路径（ring -> 解码任务 -> 重采样 -> I2S）。
// 不依赖 SD 卡、不依赖 Python 喂数据，用来判断"是解码器/写入不通，还是文件本身不行"。
static mp_obj_t mod_mpselftest(void) {
    if (s_tx == NULL || s_run == 0) {
        return mp_const_false;
    }
    s_state = 0;
    vTaskDelay(pdMS_TO_TICKS(60));      // 让任务回到空闲，避免边写边清
    s_rw = 0;
    s_rr = 0;
    mp3dec_init(&s_dec);
    s_samples = 0;
    s_peak = 0;
    s_underrun = 0;
    s_eof_in = 0;
    s_finished = 0;
    s_pos = 0;
    s_prev = 0;
    s_hz = 0;
    s_ch = 0;
    uint32_t w = ring_write(s_test_mp3, TEST_MP3_LEN);
    if (w == 0) {
        return mp_const_false;
    }
    s_eof_in = 1;
    s_state = 1;
    return mp_obj_new_int_from_uint(w);
}
static MP_DEFINE_CONST_FUN_OBJ_0(mod_mpselftest_obj, mod_mpselftest);


static mp_obj_t mod_state(void) {
    uint32_t hz = s_hz;
    uint32_t ms = 0;
    if (hz > 0) {
        ms = (uint32_t)((uint64_t)s_samples * 1000ULL / hz);
    }
    mp_obj_t items[9] = {
        mp_obj_new_int(s_state),
        mp_obj_new_int(s_finished),
        mp_obj_new_int_from_uint(ms),
        mp_obj_new_int_from_uint(hz),
        mp_obj_new_int_from_uint(s_ch),
        mp_obj_new_int_from_uint(s_kbps),
        mp_obj_new_int_from_uint(s_rw - s_rr),
        mp_obj_new_int_from_uint(s_underrun),
        mp_obj_new_int(s_vol),
    };
    return mp_obj_new_tuple(9, items);
}

// ---------------- 硬件自检音 ----------------
// 直接往已启用的 I2S 通道写 440Hz 正弦波，完全绕开 MP3 解码器与解码任务。
// 用途：打开播放器时先"滴"一声，用来一次性判定静音出在哪一层：
//   有"滴"声 -> I2S/ES8311/功放硬件通路正常，问题在解码/数据流；
//   没"滴"声 -> 问题在 I2S 时钟 / ES8311 初始化 / GPIO46 功放硬件层。
// 复刻 M5Unified 的 playTestTone（LXShell 能出声的同一套通路）。
#define SELFTEST_FRAMES 256                    // 每块 256 立体声帧
static mp_obj_t mod_selftest(void) {
    if (s_tx == NULL) {
        printf("MP3 selftest: I2S not initialized\n");
        return mp_const_false;
    }
    const uint32_t rate = OUT_HZ;
    const size_t frames = SELFTEST_FRAMES;
    const uint32_t total_ms = 1200;            // 约 1.2 秒
    static int16_t buf[SELFTEST_FRAMES * 2];
    const double phase_inc = 2.0 * 3.141592653589793 * 440.0 / (double)rate;
    double phase = 0.0;
    uint32_t elapsed = 0;
    const uint32_t chunk_ms = (uint32_t)((1000.0 * frames) / (double)rate); // ~5.3ms
    printf("MP3 selftest: playing 440Hz tone on I2S1, mclk=256fs\n");
    while (elapsed < total_ms) {
        for (size_t i = 0; i < frames; ++i) {
            int16_t s = (int16_t)(sin(phase) * 12000.0);
            phase += phase_inc;
            if (phase > 2.0 * 3.141592653589793) phase -= 2.0 * 3.141592653589793;
            buf[2 * i] = buf[2 * i + 1] = s;
        }
        size_t bw = 0;
        // 有限超时：时钟没跑起来时立刻失败返回，绝不把主线程卡死。
        esp_err_t r = i2s_channel_write(s_tx, buf, sizeof(buf), &bw, pdMS_TO_TICKS(200));
        if (r != ESP_OK) {
            printf("MP3 selftest: i2s write err=%d (timeout=esp_err 259)\n", (int)r);
            return mp_const_false;
        }
        elapsed += chunk_ms;
    }
    printf("MP3 selftest: done\n");
    return mp_const_true;
}
static MP_DEFINE_CONST_FUN_OBJ_0(mod_selftest_obj, mod_selftest);


// ---------------- 麦克风（48k 立体声 -> 16k 单声道抽取） ----------------
#define MIC_MAX 1024
static int16_t s_mic_out[MIC_MAX];
static int16_t s_mic_raw[MIC_MAX * 3 * 2];
static int s_mic_on = 0;

static mp_obj_t mod_mic_start(void) {
    if (!s_rx) {
        mp_raise_msg(&mp_type_OSError, MP_ERROR_TEXT("no mic"));
    }
    if (!s_mic_on) {
        i2s_channel_enable(s_rx);
        s_mic_on = 1;
        // 丢掉开机后 DMA 里的陈旧数据
        size_t br = 0;
        i2s_channel_read(s_rx, s_mic_raw, 512, &br, pdMS_TO_TICKS(50));
    }
    return mp_const_none;
}

static mp_obj_t mod_mic_read(mp_obj_t n_obj) {
    int n = mp_obj_get_int(n_obj);
    if (n <= 0) {
        return mp_obj_new_bytes((const byte *)s_mic_out, 0);
    }
    if (n > MIC_MAX) {
        n = MIC_MAX;
    }
    if (!s_rx || !s_mic_on) {
        return mp_obj_new_bytes((const byte *)s_mic_out, 0);
    }
    int frames = n * 3;                 // 48k -> 16k
    size_t want = (size_t)frames * 4;   // 16bit 立体声
    size_t br = 0;
    if (want > sizeof(s_mic_raw)) {
        want = sizeof(s_mic_raw);
    }
    esp_err_t r = i2s_channel_read(s_rx, s_mic_raw, want, &br, pdMS_TO_TICKS(300));
    if (r != ESP_OK) {
        return mp_obj_new_bytes((const byte *)s_mic_out, 0);
    }
    int got = br / 4;
    for (int i = 0; i < n; i++) {
        int idx = i * 3;
        s_mic_out[i] = (idx < got) ? s_mic_raw[idx * 2] : 0;
    }
    return mp_obj_new_bytes((const byte *)s_mic_out, n * 2);
}

static mp_obj_t mod_mic_stop(void) {
    if (s_rx && s_mic_on) {
        i2s_channel_disable(s_rx);
        s_mic_on = 0;
    }
    return mp_const_none;
}

static mp_obj_t mod_mic_ready(void) {
    return mp_obj_new_bool(s_rx != NULL);
}

static MP_DEFINE_CONST_FUN_OBJ_0(mod_mic_start_obj, mod_mic_start);
static MP_DEFINE_CONST_FUN_OBJ_1(mod_mic_read_obj, mod_mic_read);
static MP_DEFINE_CONST_FUN_OBJ_0(mod_mic_stop_obj, mod_mic_stop);
static MP_DEFINE_CONST_FUN_OBJ_0(mod_mic_ready_obj, mod_mic_ready);

static const mp_rom_map_elem_t mic_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_mic) },
    { MP_ROM_QSTR(MP_QSTR_start), MP_ROM_PTR(&mod_mic_start_obj) },
    { MP_ROM_QSTR(MP_QSTR_read), MP_ROM_PTR(&mod_mic_read_obj) },
    { MP_ROM_QSTR(MP_QSTR_stop), MP_ROM_PTR(&mod_mic_stop_obj) },
    { MP_ROM_QSTR(MP_QSTR_ready), MP_ROM_PTR(&mod_mic_ready_obj) },
};
static MP_DEFINE_CONST_DICT(mic_globals, mic_globals_table);

const mp_obj_module_t mic_module = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&mic_globals,
};

MP_REGISTER_MODULE(MP_QSTR_mic, mic_module);

static mp_obj_t mod_deinit(void) {
    // 先把任务请走（协作式），再动 I2S 通道：顺序反了就会在驱动层留下锁。
    s_state = 0;
    s_run = 0;
    if (s_task) {
        // 任务可能正卡在一次 i2s_channel_write(200ms 超时) 里，等它自己退出；
        // 最多等 ~600ms，仍不退出才强制删（正常情况下不会走到这里）。
        for (int i = 0; i < 60 && s_exited == 0; i++) {
            vTaskDelay(pdMS_TO_TICKS(10));
        }
        if (s_exited == 0) {
            printf("MP3 deinit: task did not exit in time, force delete\n");
            vTaskDelete(s_task);
        }
        s_task = NULL;
    }
    if (s_rx) {
        i2s_channel_disable(s_rx);
        i2s_del_channel(s_rx);
        s_rx = NULL;
    }
    if (s_tx) {
        i2s_channel_disable(s_tx);
        i2s_del_channel(s_tx);
        s_tx = NULL;
    }
    s_rw = 0;
    s_rr = 0;
    s_run = 0;
    s_state = 0;
    s_eof_in = 0;
    s_finished = 0;
    return mp_const_none;
}

static MP_DEFINE_CONST_FUN_OBJ_0(mod_init_obj, mod_init);
static MP_DEFINE_CONST_FUN_OBJ_0(mod_reset_obj, mod_reset);
static MP_DEFINE_CONST_FUN_OBJ_1(mod_feed_obj, mod_feed);
static MP_DEFINE_CONST_FUN_OBJ_0(mod_endfeed_obj, mod_endfeed);
static MP_DEFINE_CONST_FUN_OBJ_0(mod_play_obj, mod_play);
static MP_DEFINE_CONST_FUN_OBJ_0(mod_pause_obj, mod_pause);
static MP_DEFINE_CONST_FUN_OBJ_0(mod_resume_obj, mod_resume);
static MP_DEFINE_CONST_FUN_OBJ_0(mod_stop_obj, mod_stop);
static MP_DEFINE_CONST_FUN_OBJ_1(mod_volume_obj, mod_volume);
static MP_DEFINE_CONST_FUN_OBJ_0(mod_state_obj, mod_state);
static MP_DEFINE_CONST_FUN_OBJ_0(mod_deinit_obj, mod_deinit);

static const mp_rom_map_elem_t mod_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_mp3dec) },
    { MP_ROM_QSTR(MP_QSTR_init), MP_ROM_PTR(&mod_init_obj) },
    { MP_ROM_QSTR(MP_QSTR_deinit), MP_ROM_PTR(&mod_deinit_obj) },
    { MP_ROM_QSTR(MP_QSTR_reset), MP_ROM_PTR(&mod_reset_obj) },
    { MP_ROM_QSTR(MP_QSTR_feed), MP_ROM_PTR(&mod_feed_obj) },
    { MP_ROM_QSTR(MP_QSTR_endfeed), MP_ROM_PTR(&mod_endfeed_obj) },
    { MP_ROM_QSTR(MP_QSTR_play), MP_ROM_PTR(&mod_play_obj) },
    { MP_ROM_QSTR(MP_QSTR_pause), MP_ROM_PTR(&mod_pause_obj) },
    { MP_ROM_QSTR(MP_QSTR_resume), MP_ROM_PTR(&mod_resume_obj) },
    { MP_ROM_QSTR(MP_QSTR_stop), MP_ROM_PTR(&mod_stop_obj) },
    { MP_ROM_QSTR(MP_QSTR_volume), MP_ROM_PTR(&mod_volume_obj) },
    { MP_ROM_QSTR(MP_QSTR_state), MP_ROM_PTR(&mod_state_obj) },
    { MP_ROM_QSTR(MP_QSTR_ring_free), MP_ROM_PTR(&mod_ring_free_obj) },
    { MP_ROM_QSTR(MP_QSTR_finished), MP_ROM_PTR(&mod_finished_obj) },
    { MP_ROM_QSTR(MP_QSTR_kbps), MP_ROM_PTR(&mod_kbps_obj) },
    { MP_ROM_QSTR(MP_QSTR_position_ms), MP_ROM_PTR(&mod_position_ms_obj) },
    { MP_ROM_QSTR(MP_QSTR_stats), MP_ROM_PTR(&mod_stats_obj) },
    { MP_ROM_QSTR(MP_QSTR_mpselftest), MP_ROM_PTR(&mod_mpselftest_obj) },
    { MP_ROM_QSTR(MP_QSTR_selftest), MP_ROM_PTR(&mod_selftest_obj) },
};
static MP_DEFINE_CONST_DICT(mod_globals, mod_globals_table);

const mp_obj_module_t mp3dec_module = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&mod_globals,
};

MP_REGISTER_MODULE(MP_QSTR_mp3dec, mp3dec_module);
