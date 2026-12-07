// nekoedit —— 编辑器 / 输入法的热点绘制全部放在 C 里。
//
// 为什么：Python 侧原来每帧按 token 调 cjktext.draw()，一个 token 一次 C 调用，
// 每个汉字还要在 Python 里二分/切片，一屏文本就是几百次跨界调用，打字掉帧。
// 这里把「整块视图」压成一次 C 调用：行号、语法配色、选区、分类错误下划线、
// 光标、补全残影、滚动条一次画完；输入法候选条同理。
//
// 边界：只绘制，不持有文本模型。行文本、token、错误区间都由 Python 算好传进来，
// 所以编辑逻辑、IME、撤销等仍然是 Python，C 只负责像素。

#include "py/runtime.h"
#include "py/obj.h"
#include "py/objlist.h"
#include "py/objtuple.h"
#include "py/objstr.h"
#include "py/objmodule.h"
#include "fb.h"

#define SW(v) ((uint16_t)((((uint16_t)(v) >> 8) & 0x00FF) | (((uint16_t)(v) << 8) & 0xFF00)))

typedef struct {
    const uint8_t *agl;      // ASCII 字模
    const uint8_t *cidx;     // CJK 码表（大端 uint16，升序）
    const uint8_t *cgl;      // CJK 字模 32B/字
    uint16_t ccount;
    uint32_t agl_n, cgl_n;
    uint8_t aw, ah, cw, ch;
    int afirst, alast;
    bool ok;
} ft_t;

static ft_t FT;

// 安全取值：字体模块是普通 Python 模块，字段不一定齐全。
// cjkfont 只有 WIDTH/HEIGHT/COUNT/INDEX/FONT，没有 FIRST/LAST；
// 旧版这里直接 mp_obj_dict_get + mp_obj_get_int，拿到的 MP_OBJ_NULL
// 被当成对象解引用，直接 LoadProhibited panic → 重启循环 → 黑屏。
static bool dget(mp_obj_dict_t *d, qstr q, mp_obj_t *out) {
    mp_obj_t v = mp_obj_dict_get(d, MP_OBJ_NEW_QSTR(q));
    if (v == MP_OBJ_NULL) return false;
    *out = v;
    return true;
}

static bool dget_int(mp_obj_dict_t *d, qstr q, int *out) {
    mp_obj_t v;
    if (!dget(d, q, &v)) return false;
    if (!mp_obj_is_int(v)) return false;
    *out = mp_obj_get_int(v);
    return true;
}

static bool dget_buf(mp_obj_dict_t *d, qstr q, const uint8_t **buf, size_t *len) {
    mp_obj_t v;
    mp_buffer_info_t b;
    if (!dget(d, q, &v)) return false;
    if (!mp_get_buffer(v, &b, MP_BUFFER_READ)) return false;
    *buf = (const uint8_t *)b.buf;
    *len = b.len;
    return true;
}

static bool ft_load(mp_obj_t amod, mp_obj_t cmod) {
    const uint8_t *p = NULL;
    size_t plen = 0;
    int v = 0;

    FT.ok = false;
    if (!mp_obj_is_type(amod, &mp_type_module) ||
        !mp_obj_is_type(cmod, &mp_type_module))
        return false;
    mp_obj_dict_t *ad = ((mp_obj_module_t *)MP_OBJ_TO_PTR(amod))->globals;
    mp_obj_dict_t *cd = ((mp_obj_module_t *)MP_OBJ_TO_PTR(cmod))->globals;

    // ---- ASCII 字体 ----
    if (!dget_int(ad, MP_QSTR_WIDTH, &v) || v < 1 || v > 64) return false;
    FT.aw = (uint8_t)v;
    if (!dget_int(ad, MP_QSTR_HEIGHT, &v) || v < 1 || v > 64) return false;
    FT.ah = (uint8_t)v;
    if (!dget_buf(ad, MP_QSTR_FONT, &p, &plen) || plen == 0) return false;
    FT.agl = p;
    FT.agl_n = plen;
    // FIRST/LAST 缺省时按 0..127 处理（t5200c_8x16 有，但不再强依赖）
    if (!dget_int(ad, MP_QSTR_FIRST, &v)) v = 0;
    FT.afirst = v;
    if (!dget_int(ad, MP_QSTR_LAST, &v)) {
        int per = FT.ah * ((FT.aw + 7) / 8);
        v = per > 0 ? (int)(plen / per) - 1 : 127;
        if (v > 255) v = 255;
    }
    FT.alast = v;
    if (FT.alast < FT.afirst) return false;
    // 字模必须够到 LAST，否则 g_ascii 会读到缓冲区外
    if ((uint32_t)(FT.alast - FT.afirst + 1) * FT.ah *
        (uint32_t)((FT.aw + 7) / 8) > plen) {
        FT.alast = FT.afirst + (int)(plen / (FT.ah * ((FT.aw + 7) / 8))) - 1;
        if (FT.alast < FT.afirst) return false;
    }

    // ---- CJK 字体 ----
    if (!dget_int(cd, MP_QSTR_WIDTH, &v) || v < 1 || v > 64) return false;
    FT.cw = (uint8_t)v;
    if (!dget_int(cd, MP_QSTR_HEIGHT, &v) || v < 1 || v > 64) return false;
    FT.ch = (uint8_t)v;
    if (!dget_buf(cd, MP_QSTR_INDEX, &p, &plen) || plen < 2) return false;
    FT.cidx = p;
    FT.ccount = (uint16_t)(plen / 2);
    if (dget_int(cd, MP_QSTR_COUNT, &v) && v >= 0 && v < (int)FT.ccount)
        FT.ccount = (uint16_t)v;          // COUNT 与 INDEX 不一致时取小的
    if (!dget_buf(cd, MP_QSTR_FONT, &p, &plen) || plen == 0) return false;
    FT.cgl = p;
    FT.cgl_n = plen;
    // 字模必须够 ccount 个，否则查表会读到缓冲区外
    if (plen / (uint32_t)(FT.ch * ((FT.cw + 7) / 8)) < FT.ccount) return false;

    FT.ok = true;
    return true;
}

static bool seq_get(mp_obj_t o, size_t *n, mp_obj_t **items) {
    if (mp_obj_is_type(o, &mp_type_tuple)) { mp_obj_tuple_get(o, n, items); return true; }
    if (mp_obj_is_type(o, &mp_type_list)) { mp_obj_list_get(o, n, items); return true; }
    return false;
}

static inline void px(st7789_FB_obj_t *fb, int x, int y, uint16_t c) {
    if (x < (int)fb->wx0 || y < (int)fb->wy0 || x > (int)fb->wx1 || y > (int)fb->wy1)
        return;
    fb->buffer[(uint32_t)y * fb->width + x] = c;
}

static void frect(st7789_FB_obj_t *fb, int x, int y, int w, int h, uint16_t c) {
    int x0 = x < (int)fb->wx0 ? (int)fb->wx0 : x;
    int y0 = y < (int)fb->wy0 ? (int)fb->wy0 : y;
    int x1 = x + w - 1;
    int y1 = y + h - 1;
    if (x1 > (int)fb->wx1) x1 = (int)fb->wx1;
    if (y1 > (int)fb->wy1) y1 = (int)fb->wy1;
    if (x0 > x1 || y0 > y1) return;
    for (int yy = y0; yy <= y1; yy++) {
        uint16_t *row = fb->buffer + (uint32_t)yy * fb->width;
        for (int xx = x0; xx <= x1; xx++) row[xx] = c;
    }
}

static uint32_t u8next(const uint8_t **pp) {
    const uint8_t *p = *pp;
    uint32_t cp;
    uint8_t c = *p++;
    if (c < 0x80) {
        cp = c;
    } else if ((c & 0xE0) == 0xC0) {
        cp = ((uint32_t)(c & 0x1F) << 6) | (p[0] & 0x3F);
        p += 1;
    } else if ((c & 0xF0) == 0xE0) {
        cp = ((uint32_t)(c & 0x0F) << 12) | ((uint32_t)(p[0] & 0x3F) << 6) | (p[1] & 0x3F);
        p += 2;
    } else if ((c & 0xF8) == 0xF0) {
        cp = ((uint32_t)(c & 0x07) << 18) | ((uint32_t)(p[0] & 0x3F) << 12) |
             ((uint32_t)(p[1] & 0x3F) << 6) | (p[2] & 0x3F);
        p += 3;
    } else {
        cp = 0xFFFD;
    }
    *pp = p;
    return cp;
}

static const uint8_t *cjk_glyph(uint32_t cp) {
    size_t lo = 0, hi = FT.ccount;
    while (lo < hi) {
        size_t mid = (lo + hi) >> 1;
        uint32_t v = ((uint32_t)FT.cidx[mid * 2] << 8) | FT.cidx[mid * 2 + 1];
        if (v == cp) return FT.cgl + mid * (uint32_t)(FT.ch * ((FT.cw + 7) / 8));
        if (v < cp) lo = mid + 1;
        else hi = mid;
    }
    return NULL;
}

static void g_ascii(st7789_FB_obj_t *fb, int x, int y, uint8_t ch, uint16_t fg, int bg) {
    if (ch < FT.afirst || ch > FT.alast) ch = '?';
    const int stride = FT.aw / 8;
    const uint8_t *g = FT.agl + (uint32_t)(ch - FT.afirst) * FT.ah * stride;
    for (int r = 0; r < FT.ah; r++) {
        for (int wb = 0; wb < stride; wb++) {
            uint8_t bits = g[r * stride + wb];
            if (!bits) {
                if (bg >= 0) frect(fb, x + wb * 8, y + r, 8, 1, (uint16_t)bg);
                continue;
            }
            for (int bit = 0; bit < 8; bit++) {
                int xx = x + wb * 8 + bit;
                if (bits & (0x80 >> bit)) px(fb, xx, y + r, fg);
                else if (bg >= 0) px(fb, xx, y + r, (uint16_t)bg);
            }
        }
    }
}

static void g_cjk(st7789_FB_obj_t *fb, int x, int y, uint32_t cp, uint16_t fg, int bg) {
    const uint8_t *g = cjk_glyph(cp);
    if (g == NULL) {
        for (int i = 0; i < 16; i++) {
            px(fb, x + i, y, fg);
            px(fb, x + i, y + 15, fg);
            px(fb, x, y + i, fg);
            px(fb, x + 15, y + i, fg);
        }
        return;
    }
    for (int r = 0; r < 16; r++) {
        uint8_t a = g[r * 2], b = g[r * 2 + 1];
        if (!a && !b) {
            if (bg >= 0) frect(fb, x, y + r, 16, 1, (uint16_t)bg);
            continue;
        }
        for (int bit = 0; bit < 8; bit++) {
            if (a & (0x80 >> bit)) px(fb, x + bit, y + r, fg);
            else if (bg >= 0) px(fb, x + bit, y + r, (uint16_t)bg);
            if (b & (0x80 >> bit)) px(fb, x + 8 + bit, y + r, fg);
            else if (bg >= 0) px(fb, x + 8 + bit, y + r, (uint16_t)bg);
        }
    }
}

// 画一串 UTF-8（ASCII 8px / 中文 16px），返回结束 x
static int dstr(st7789_FB_obj_t *fb, const char *s, int x, int y, uint16_t fg, int bg) {
    const uint8_t *p = (const uint8_t *)s;
    const int x0c = (int)fb->wx0, x1c = (int)fb->wx1;
    while (*p) {
        uint32_t cp = u8next(&p);
        if (cp < 0x80) {
            if (x + FT.aw > x0c && x <= x1c) g_ascii(fb, x, y, (uint8_t)cp, fg, bg);
            x += FT.aw;
        } else {
            if (x + FT.cw > x0c && x <= x1c) g_cjk(fb, x, y, cp, fg, bg);
            x += FT.cw;
        }
    }
    return x;
}

static int pwidth(const char *s, int nbytes) {
    const uint8_t *p = (const uint8_t *)s;
    const uint8_t *end = p + nbytes;
    int w = 0;
    while (*p && p < end) {
        uint32_t cp = u8next(&p);
        w += (cp < 0x80) ? FT.aw : FT.cw;
    }
    return w;
}

static int swidth(const char *s) {
    const uint8_t *p = (const uint8_t *)s;
    int w = 0;
    while (*p) {
        uint32_t cp = u8next(&p);
        w += (cp < 0x80) ? FT.aw : FT.cw;
    }
    return w;
}

static mp_obj_t neko_set_fonts(mp_obj_t a, mp_obj_t c) {
    // 返回是否加载成功：Python 侧据此决定走 C 绘制还是退回纯 Python
    return mp_obj_new_bool(ft_load(a, c));
}
static MP_DEFINE_CONST_FUN_OBJ_2(neko_set_fonts_obj, neko_set_fonts);

static mp_obj_t neko_width(mp_obj_t s) {
    if (!FT.ok) return mp_obj_new_int(0);
    return mp_obj_new_int(swidth(mp_obj_str_get_str(s)));
}
static MP_DEFINE_CONST_FUN_OBJ_1(neko_width_obj, neko_width);

// draw(fb, s, x, y, fg, bg)  bg<0 表示不填底
static mp_obj_t neko_draw(size_t n, const mp_obj_t *args) {
    st7789_FB_obj_t *fb = MP_OBJ_TO_PTR(args[0]);
    const char *s = mp_obj_str_get_str(args[1]);
    int x = mp_obj_get_int(args[2]);
    int y = mp_obj_get_int(args[3]);
    uint16_t fg = SW(mp_obj_get_int(args[4]));
    int bg = (n > 5) ? (int)SW(mp_obj_get_int(args[5])) : -1;
    if (!FT.ok) return mp_const_none;
    dstr(fb, s, x, y, fg, bg);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(neko_draw_obj, 5, 6, neko_draw);

// view(fb, lines, toks, errs, x, y, w, h, sy, sx, gw, rh, fh, fw,
//      cur_l, cur_c, cx, sel_l1, sel_c1, sel_l2, sel_c2, ghost,
//      ry, c_bg, c_dim, c_fg, c_sel, c_ghost, errcols)
static mp_obj_t neko_view(size_t n_args, const mp_obj_t *args) {
    (void)n_args;
    st7789_FB_obj_t *fb = MP_OBJ_TO_PTR(args[0]);
    mp_obj_t lines_o = args[1], toks_o = args[2], errs_o = args[3];
    int x = mp_obj_get_int(args[4]);
    int y = mp_obj_get_int(args[5]);
    int w = mp_obj_get_int(args[6]);
    int h = mp_obj_get_int(args[7]);
    int sy = mp_obj_get_int(args[8]);
    int sx = mp_obj_get_int(args[9]);
    int gw = mp_obj_get_int(args[10]);
    int rh = mp_obj_get_int(args[11]);
    int fh = mp_obj_get_int(args[12]);
    int fw = mp_obj_get_int(args[13]);
    int cl = mp_obj_get_int(args[14]);
    int cx = mp_obj_get_int(args[15]);
    int sl1 = mp_obj_get_int(args[16]);
    int sc1 = mp_obj_get_int(args[17]);
    int sl2 = mp_obj_get_int(args[18]);
    int sc2 = mp_obj_get_int(args[19]);
    const char *ghost = mp_obj_str_get_str(args[20]);
    int ry = mp_obj_get_int(args[21]);
    uint16_t c_bg = SW(mp_obj_get_int(args[22]));
    uint16_t c_dim = SW(mp_obj_get_int(args[23]));
    uint16_t c_fg = SW(mp_obj_get_int(args[24]));
    uint16_t c_sel = SW(mp_obj_get_int(args[25]));
    uint16_t c_ghost = SW(mp_obj_get_int(args[26]));
    uint16_t ecol[8];
    size_t en = 0;
    mp_obj_t *eitems = NULL;
    seq_get(args[27], &en, &eitems);
    for (size_t i = 0; i < en && i < 8; i++) ecol[i] = SW(mp_obj_get_int(eitems[i]));

    if (!FT.ok) return mp_const_none;

    size_t ln = 0;
    mp_obj_t *lt = NULL;
    if (!seq_get(lines_o, &ln, &lt)) return mp_const_none;
    size_t tn = 0, en2 = 0;
    mp_obj_t *tt = NULL, *et = NULL;
    if (!seq_get(toks_o, &tn, &tt)) tn = 0;
    if (!seq_get(errs_o, &en2, &et)) en2 = 0;

    frect(fb, x, y, w, h, c_bg);
    if (gw > 0) frect(fb, x, y, gw, h, c_dim);

    int first = sy / rh;
    int last = (sy + h) / rh;
    if (first < 0) first = 0;
    if (last > (int)ln - 1) last = (int)ln - 1;

    for (int i = first; i <= last; i++) {
        int py = y - sy + i * rh;
        if (py + fh < y || py > y + h - 1) continue;
        const char *ls = mp_obj_str_get_str(lt[i]);

        char nb[8];
        int v = i + 1, nd = 0;
        do { nb[nd++] = (char)('0' + v % 10); v /= 10; } while (v && nd < 7);
        for (int k = 0; k < nd / 2; k++) {
            char t = nb[k]; nb[k] = nb[nd - 1 - k]; nb[nd - 1 - k] = t;
        }
        nb[nd] = 0;
        dstr(fb, nb, x + gw - nd * fw, py, c_fg, -1);

        int basex = x + gw - sx;

        if (sl1 >= 0 && i >= sl1 && i <= sl2) {
            int s = (i == sl1) ? sc1 : 0;
            int e = (i == sl2) ? sc2 : 999999;
            int bx = basex + pwidth(ls, s);
            int bw = pwidth(ls + s, e - s);
            if (bw > 0) frect(fb, bx, py, bw, fh, c_sel);
        }

        if (i < (int)tn && tt != NULL && tt[i] != mp_const_none) {
            size_t nn = 0;
            mp_obj_t *items = NULL;
            if (!seq_get(tt[i], &nn, &items)) nn = 0;
            int tx = basex;
            for (size_t k = 0; k < nn; k++) {
                mp_obj_t *pair = NULL;
                size_t pn = 0;
                if (!seq_get(items[k], &pn, &pair) || pn < 2) continue;
                tx = dstr(fb, mp_obj_str_get_str(pair[0]), tx, py,
                          SW(mp_obj_get_int(pair[1])), -1);
            }
        } else {
            dstr(fb, ls, basex, py, c_fg, -1);
        }

        if (i < (int)en2 && et != NULL && et[i] != mp_const_none) {
            size_t nn = 0;
            mp_obj_t *items = NULL;
            if (!seq_get(et[i], &nn, &items)) nn = 0;
            for (size_t k = 0; k < nn; k++) {
                mp_obj_t *t3 = NULL;
                size_t pn = 0;
                if (!seq_get(items[k], &pn, &t3) || pn < 3) continue;
                int s = mp_obj_get_int(t3[0]);
                int e = mp_obj_get_int(t3[1]);
                int kind = mp_obj_get_int(t3[2]);
                int bw = pwidth(ls + s, e - s);
                if (bw <= 0) bw = fw;
                frect(fb, basex + pwidth(ls, s), py + fh - 2, bw, 2, ecol[kind & 7]);
            }
        }
    }

    if (ry > 0) {
        frect(fb, x + w - 1, y, 1, h, c_bg);
        int sbh = h * h / (ry + h);
        if (sbh < 1) sbh = 1;
        int sbo = sy * (h - sbh) / ry;
        frect(fb, x + w - 1, y + sbo, 1, sbh, c_fg);
    }

    if (cl >= 0 && cl >= first && cl <= last) {
        int cy = y - sy + cl * rh;
        frect(fb, x + gw + cx - sx, cy, 1, fh, c_fg);
        if (ghost[0]) dstr(fb, ghost, x + gw + cx - sx, cy, c_ghost, -1);
    }
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(neko_view_obj, 28, 28, neko_view);

// imebar(fb, x, y, w, h, buf, bx, by, cands, sel, c_bg, c_fg)
// y..y+h-1 是编辑器可视区；候选条贴底部 16px，拼音串跟着光标 (bx,by)
static mp_obj_t neko_imebar(size_t n_args, const mp_obj_t *args) {
    (void)n_args;
    st7789_FB_obj_t *fb = MP_OBJ_TO_PTR(args[0]);
    int x = mp_obj_get_int(args[1]);
    int y = mp_obj_get_int(args[2]);
    int w = mp_obj_get_int(args[3]);
    int h = mp_obj_get_int(args[4]);
    const char *buf = mp_obj_str_get_str(args[5]);
    int bx = mp_obj_get_int(args[6]);
    int by = mp_obj_get_int(args[7]);
    mp_obj_t cands = args[8];
    int sel = mp_obj_get_int(args[9]);
    uint16_t c_bg = SW(mp_obj_get_int(args[10]));
    uint16_t c_fg = SW(mp_obj_get_int(args[11]));
    if (!FT.ok) return mp_const_none;

    if (buf[0]) {
        int bw = swidth(buf);
        frect(fb, bx, by, bw, FT.ah, c_bg);
        dstr(fb, buf, bx, by, c_fg, c_bg);
    }

    size_t n = 0;
    mp_obj_t *items = NULL;
    if (!seq_get(cands, &n, &items)) n = 0;
    if (n > 0) {
        int yy = y + h - 16;
        frect(fb, x, yy, w, 16, c_bg);
        int pages = ((int)n + 4) / 5;
        int page = sel / 5;
        int i0 = page * 5;
        int limit = (pages <= 1) ? (x + w - 2) : (x + w - 28);
        int tx = x + 1;
        for (int i = i0; i < (int)n && i < i0 + 5; i++) {
            const char *lb = mp_obj_str_get_str(items[i]);
            int cw = swidth(lb) + 4;
            if (tx + cw > limit) break;
            if (i == sel) {
                frect(fb, tx - 1, yy, cw, 16, c_fg);
                dstr(fb, lb, tx, yy, c_bg, c_fg);
            } else {
                dstr(fb, lb, tx, yy, c_fg, -1);
            }
            tx += cw;
        }
        if (pages > 1) {
            char pb[16];
            int p1 = page + 1, p2 = pages, i = 0, j;
            char t1[4], t2[4];
            int n1 = 0, n2 = 0;
            do { t1[n1++] = (char)('0' + p1 % 10); p1 /= 10; } while (p1 && n1 < 3);
            do { t2[n2++] = (char)('0' + p2 % 10); p2 /= 10; } while (p2 && n2 < 3);
            for (j = n1 - 1; j >= 0; j--) pb[i++] = t1[j];
            pb[i++] = '/';
            for (j = n2 - 1; j >= 0; j--) pb[i++] = t2[j];
            pb[i] = 0;
            dstr(fb, pb, x + w - i * 8 - 1, yy, c_fg, -1);
        }
    }
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(neko_imebar_obj, 12, 12, neko_imebar);

static const mp_rom_map_elem_t nekoedit_globals_table[] = {
    {MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_nekoedit)},
    {MP_ROM_QSTR(MP_QSTR_set_fonts), MP_ROM_PTR(&neko_set_fonts_obj)},
    {MP_ROM_QSTR(MP_QSTR_width), MP_ROM_PTR(&neko_width_obj)},
    {MP_ROM_QSTR(MP_QSTR_draw), MP_ROM_PTR(&neko_draw_obj)},
    {MP_ROM_QSTR(MP_QSTR_view), MP_ROM_PTR(&neko_view_obj)},
    {MP_ROM_QSTR(MP_QSTR_imebar), MP_ROM_PTR(&neko_imebar_obj)},
};
static MP_DEFINE_CONST_DICT(nekoedit_globals, nekoedit_globals_table);

const mp_obj_module_t nekoedit_module = {
    .base = {&mp_type_module},
    .globals = (mp_obj_dict_t *)&nekoedit_globals,
};

MP_REGISTER_MODULE(MP_QSTR_nekoedit, nekoedit_module);
