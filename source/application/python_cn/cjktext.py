# UTF-8 mixed-width text helper: ASCII 8x16 + CJK 16x16
# 注意：MicroPython 的 str 是 UTF-8 字节串——len()/s[i]/切片都按「字节」，
# 只有 for ch in s 迭代按「字符」。本模块必须全程按字符迭代并自己数字符数，
# 一旦用 len(s) 当字符数，一个汉字会被算成 3 个（48px），
# 后续内容全被推到右边，看上去就是"字跑到前面/倒序、布局乱"。
import t5200c_8x16
import cjkfont

ASCII = t5200c_8x16
CJK = cjkfont

def init(a, c):
    global ASCII, CJK
    ASCII = a
    CJK = c

def wide(ch):
    return ord(ch) >= 0x80

def cw(ch):
    return 16 if ord(ch) >= 0x80 else 8

def width(s):
    w = 0
    for ch in s:
        w += 16 if ord(ch) >= 0x80 else 8
    return w

def _blit(fb, seg, x, y, fg, bg, wide):
    if wide:
        if hasattr(fb, "Cjk"):
            if bg is None:
                fb.Cjk(CJK, seg, x, y, fg)
            else:
                fb.Cjk(CJK, seg, x, y, fg, bg)
        else:
            if bg is None:
                fb.cjk(CJK, seg, x, y, fg)
            else:
                fb.cjk(CJK, seg, x, y, fg, bg)
    else:
        if hasattr(fb, "Text"):
            fb.Text(ASCII, seg, x, y, fg)
        else:
            fb.text(ASCII, seg, x, y, fg)

def draw(fb, s, x, y, fg, bg=None):
    seg = ""
    wide = False
    cnt = 0
    for ch in s:
        w = ord(ch) >= 0x80
        if seg and w != wide:
            _blit(fb, seg, x, y, fg, bg, wide)
            x += (16 if wide else 8) * cnt
            seg = ""
            cnt = 0
        seg += ch
        wide = w
        cnt += 1
    if seg:
        _blit(fb, seg, x, y, fg, bg, wide)

def width_str(s):
    return width(s)
