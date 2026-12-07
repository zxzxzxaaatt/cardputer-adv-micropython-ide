# Copyright (C) 2025 Hongyi Chen (BeanPieChen)
# Licensed under the MIT License
#
# VS Code 风格布局：
#
#   +--------------------------------------------------+
#   | 文件名 *                                  L12:34  |  <- 顶栏 16px
#   +--------+-----------------------------------------+
#   | 文件   |  编辑器                                  |
#   | 资源   |                                          |
#   | 管理   |                                          |
#   |        +-----------------------------------------+
#   |        |  TERMINAL                        Ctrl+`  |  <- 终端面板（可收起）
#   |        |  >>> 输出...                             |
#   +--------+-----------------------------------------+
#
# 内存与流畅度上的取舍：
#   - 三个面板各自只画自己的矩形，脏区由 UIFB 汇总后局部 blit；
#   - 布局变化（开关侧栏/终端、切主题）才整屏重画，平时靠控件自身的行级差分；
#   - 文件树只保存名字列表，不建控件对象；命令面板纯手绘，不分配控件；
#   - 每帧不做字符串拼接以外的分配，绘制全部走 cjktext（ASCII 8px / 中文 16px）。

import dev
import os
import gc
import sys
import cjktext
from Text import TEdit
from UI import _ResetPaint
from Editor import SHEdit, EK_N, EK_COLOR, EK_LABEL
import Terminal
import adv_store

W = dev.DP_WIDTH
H = dev.DP_HEIGHT
BARH = 16          # 顶栏 / 面板标题栏高度（字体 16px，不能再矮）
SIDEW = 60         # 左侧文件树宽度（7 个 ASCII 字符）
TERMH = 50         # 终端面板总高（标题 16 + 2 行文本 34）
ERRH = 32          # 问题面板高（标题 16 + 一行详情 16，约屏幕 1/5）
ROW = 17           # 列表行高


def _clip(s, mw):
    # 按像素宽度截断（中文 16px / ASCII 8px），MicroPython 的 str 按字节索引，
    # 这里必须按字符迭代，不能切片
    w = 0
    o = ""
    for ch in s:
        cw = 16 if ord(ch) >= 0x80 else 8
        if w + cw > mw:
            break
        w += cw
        o += ch
    return o


def _t(fb, s, x, y, fg, bg=None):
    cjktext.draw(fb, s, x, y, fg, bg)


class FileTree:
    """左侧文件资源管理器。只画不建控件，省 RAM。"""

    def __init__(self, cs, f, cb):
        self.cs = cs
        self.f = f
        self.cb = cb            # 打开文件的回调
        self.x = 0
        self.y = BARH
        self.w = SIDEW
        self.h = H - BARH
        self.path = "/"
        self.names = []
        self.nd = 0             # 前 nd 项是目录
        self.sel = 0
        self.top = 0
        self.focus = False
        self.reload()

    def _p(self, n):
        if self.path.endswith("/"):
            return self.path + n
        return self.path + "/" + n

    def reload(self):
        lst = []
        try:
            lst = os.listdir(self.path)
        except Exception:
            lst = []
        ds = []
        fl = []
        for n in lst:
            try:
                if os.stat(self._p(n))[0] & 0x4000:
                    ds.append(n)
                else:
                    fl.append(n)
            except Exception:
                fl.append(n)
        ds.sort()
        fl.sort()
        self.names = ds + fl
        self.nd = len(ds)
        if self.sel >= len(self.names):
            self.sel = len(self.names) - 1
        if self.sel < 0:
            self.sel = 0
        self._fix()

    def rows(self):
        r = (self.h - BARH) // ROW
        if r < 1:
            r = 1
        return r

    def _fix(self):
        r = self.rows()
        if self.sel < self.top:
            self.top = self.sel
        elif self.sel >= self.top + r:
            self.top = self.sel - r + 1
        if self.top < 0:
            self.top = 0

    def _title(self):
        p = self.path
        if p == "/":
            return "/"
        if p.endswith("/"):
            p = p[:-1]
        i = p.rfind("/")
        if i >= 0:
            p = p[i + 1:]
        return p

    def Draw(self, fb, win):
        cs = self.cs
        if win.I(self.x, self.y, self.x + self.w - 1, self.y + self.h - 1) is None:
            return
        fb.Window(self.x, self.y, self.x + self.w - 1, self.y + self.h - 1)
        fb.FRect(self.x, self.y, self.w, self.h, cs.bg_en)
        # 标题
        fb.FRect(self.x, self.y, self.w, BARH, cs.bg_dim)
        _t(fb, _clip(self._title(), self.w - 6), self.x + 3, self.y, cs.fg_en)
        y = self.y + BARH
        r = self.rows()
        i = self.top
        n = len(self.names)
        nd = self.nd
        while i < n and i < self.top + r:
            nm = self.names[i]
            if i < nd:
                lbl = _clip(nm + "/", self.w - 5)
            else:
                lbl = _clip(nm, self.w - 5)
            if i == self.sel and self.focus:
                fb.FRect(self.x, y, self.w - 1, 16, cs.fg_en)
                _t(fb, lbl, self.x + 3, y, cs.bg_en, cs.fg_en)
            else:
                # fg_hl 是"反色文字"色（黑），画在深色底上完全看不见，
                # 这就是未选中项一片空白的根因；正常文字一律用 fg_en
                _t(fb, lbl, self.x + 3, y, cs.fg_en)
            y += ROW
            i += 1
        # 滚动提示
        if n > r:
            fb.VLine(self.x + self.w - 1, self.y + BARH, self.h - BARH, cs.bg_en)
            sb = max(round((self.h - BARH) * r / n), 4)
            so = round((self.h - BARH - sb) * self.top / (n - r))
            fb.VLine(self.x + self.w - 1, self.y + BARH + so, sb, cs.fg_dis)

    def OnKBE(self, e, d0, d1):
        if e != dev.KBE_DOWN:
            return False
        if d1 == dev.KV_UP or d0 == dev.KSC_SEMI:
            if self.sel > 0:
                self.sel -= 1
                self._fix()
            return True
        if d1 == dev.KV_DOWN or d0 == dev.KSC_FS:
            if self.sel < len(self.names) - 1:
                self.sel += 1
                self._fix()
            return True
        if d1 == dev.KV_LEFT or d0 == dev.KSC_COMMA:
            self._up()
            return True
        if d0 == dev.KSC_ENTER:
            self._act()
            return True
        return False

    def _act(self):
        n = len(self.names)
        if n == 0:
            return
        i = self.sel
        if i < 0 or i >= n:
            return
        p = self._p(self.names[i])
        if i < self.nd:
            self.path = p
            self.sel = 0
            self.top = 0
            self.reload()
        else:
            self.cb(p)

    def _up(self):
        p = self.path
        if p == "/" or p == "":
            return
        if p.endswith("/"):
            p = p[:-1]
        i = p.rfind("/")
        if i <= 0:
            p = "/"
        else:
            p = p[:i]
        self.path = p
        self.sel = 0
        self.top = 0
        self.reload()


PAL = (
    ("新建文件", "new"),
    ("保存", "save"),
    ("另存为", "saveas"),
    ("运行当前文件", "run"),
    ("资源管理器", "files"),
    ("终端面板 半屏/全屏/关", "term"),
    ("终端全屏", "termfull"),
    ("问题面板 拉出/收起", "errpanel"),
    ("跳到下一个问题", "errnext"),
    ("文件侧栏 开/关", "side"),
    ("切换主题", "theme"),
    ("亮度 +1", "bri+"),
    ("亮度 -1", "bri-"),
    ("挂载 REPL", "repl"),
    ("WLAN 设置", "wlan"),
    ("英语单词", "word"),
    ("休眠", "sleep"),
    ("深度休眠", "dsleep"),
    ("清理内存缓存", "clean"),
)


class Palette:
    """命令面板：纯手绘列表，不创建控件对象。"""

    def __init__(self, cs, f, items):
        self.cs = cs
        self.f = f
        self.items = items
        self.sel = 0
        self.top = 0
        self.done = False
        self.key = None
        self.x = 8
        self.y = 12
        self.w = W - 16
        self.h = H - 24

    def rows(self):
        r = (self.h - BARH) // ROW
        if r < 1:
            r = 1
        return r

    def _fix(self):
        r = self.rows()
        if self.sel < self.top:
            self.top = self.sel
        elif self.sel >= self.top + r:
            self.top = self.sel - r + 1

    def Draw(self, fb, win):
        cs = self.cs
        fb.Window(0, 0, W - 1, H - 1)
        fb.FRect(self.x, self.y, self.w, self.h, cs.bg_en)
        fb.Rect(self.x, self.y, self.w, self.h, cs.fg_en)
        fb.FRect(self.x + 1, self.y + 1, self.w - 2, BARH - 1, cs.fg_en)
        _t(fb, "命令", self.x + 4, self.y, cs.bg_en)
        s = "%d/%d" % (self.sel + 1, len(self.items))
        _t(fb, s, self.x + self.w - cjktext.width(s) - 4, self.y, cs.bg_en)
        y = self.y + BARH + 1
        i = self.top
        r = self.rows()
        while i < len(self.items) and i < self.top + r:
            lab = self.items[i][0]
            if i == self.sel:
                fb.FRect(self.x + 1, y, self.w - 2, 16, cs.fg_en)
                _t(fb, _clip(lab, self.w - 10), self.x + 4, y, cs.bg_en, cs.fg_en)
            else:
                _t(fb, _clip(lab, self.w - 10), self.x + 4, y, cs.fg_en)
            y += ROW
            i += 1

    def OnKBE(self, e, d0, d1):
        if e != dev.KBE_DOWN:
            return True
        if d1 == dev.KV_UP or d0 == dev.KSC_SEMI:
            if self.sel > 0:
                self.sel -= 1
                self._fix()
            return True
        if d1 == dev.KV_DOWN or d0 == dev.KSC_FS:
            if self.sel < len(self.items) - 1:
                self.sel += 1
                self._fix()
            return True
        if d0 == dev.KSC_ENTER or d1 == dev.KSC_ENTER:
            self.key = self.items[self.sel][1]
            self.done = True
            return True
        if d1 == dev.KV_ESC:
            self.key = None
            self.done = True
            return True
        return True


class Prompt:
    """单行输入框（另存为 / 文件名）。"""

    def __init__(self, cs, f, title, text, cb):
        self.cs = cs
        self.f = f
        self.title = title
        self.cb = cb
        self.done = False
        self.x = 8
        self.y = 34
        self.w = W - 16
        self.h = 62
        self.te = TEdit(self.x + 5, self.y + 20, self.w - 10, 18, cs, f, True, True)
        self.te.cursor = True
        if text:
            self.te.Insert(text)

    def SetCS(self, cs):
        self.cs = cs
        self.te.SetCS(cs)

    def Draw(self, fb, win):
        cs = self.cs
        fb.Window(0, 0, W - 1, H - 1)
        fb.FRect(self.x, self.y, self.w, self.h, cs.bg_en)
        fb.Rect(self.x, self.y, self.w, self.h, cs.fg_en)
        _t(fb, self.title, self.x + 5, self.y + 2, cs.fg_hl)
        fb.Rect(self.x + 4, self.y + 18, self.w - 8, 20, cs.fg_dis)
        # 弹窗每帧都会刷一遍底色，TEdit 的差分缓存若还在就会跳过输入行，
        # 结果是"打一个字亮一下又空了"。画之前必须让缓存失效
        self.te._dst = None
        try:
            self.te._dsig.clear()
            self.te._hsig.clear()
        except Exception:
            pass
        self.te.Draw(fb, win)
        # te.Draw 会把硬件裁剪窗口留在输入行范围内不恢复，
        # 下面这行提示 y 在窗口外会被整个裁掉（这就是提示一直不显示的原因）
        fb.Window(0, 0, W - 1, H - 1)
        # fg_dis 与黑底几乎同色（深色主题下不可见），提示文字用亮色
        _t(fb, "回车 确定    Esc 取消", self.x + 5, self.y + self.h - 16, cs.fg_en)

    def OnKBE(self, e, d0, d1):
        if e == dev.KBE_DOWN:
            if d1 == dev.KV_ESC:
                self.done = True
                return True
            if d1 == dev.KSC_ENTER or d0 == dev.KSC_ENTER:
                p = self.te.GetText(0, 0)
                self.done = True
                self.cb(p)
                return True
        r = self.te.OnKBE(e, d0, d1)
        return True if r else True


class ErrPanel:
    """编辑器与终端之间的问题面板（VSCode Problems 风格）。

    头部实时显示「各类错误数量 + 总数」，颜色和编辑器下划线一一对应；
    下面一行是当前选中问题的位置和类型，Ctrl+方向键滚动、回车跳过去。
    收起时整块隐藏，编辑器/终端拿回全部高度。
    """

    def __init__(self, cs, f):
        self.cs = cs
        self.f = f
        self.x = 0
        self.y = 0
        self.w = 0
        self.h = ERRH
        self.sel = 0
        self.focus = False

    def SetBox(self, x, y, w, h):
        self.x = x
        self.y = y
        self.w = w
        self.h = h

    def Draw(self, fb, data):
        ilist, cnt, total = data
        cs = self.cs
        x = self.x
        y = self.y
        w = self.w
        fb.Window(x, y, x + w - 1, y + self.h - 1)
        fb.FRect(x, y, w, self.h, cs.bg_dim)
        # ---- 头部：问题 + 各类计数 ----
        _t(fb, "问题", x + 3, y, cs.fg_en)
        s = str(total)
        _t(fb, s, x + 36, y, 0xFFE0 if total else 0x07E0)
        cx = x + 36 + cjktext.width(s) + 4
        for k in range(EK_N):
            if not cnt[k]:
                continue
            fb.FRect(cx, y + 5, 6, 6, EK_COLOR[k])
            s = str(cnt[k])
            _t(fb, s, cx + 8, y, cs.fg_en)
            cx += 8 + cjktext.width(s) + 4
            if cx > x + w - 30:
                break
        if ilist:
            s = "%d/%d" % (self.sel + 1, len(ilist))
            _t(fb, s, x + w - cjktext.width(s) - 3, y, cs.fg_dis)
        # ---- 一行问题详情 ----
        ry = y + 16
        fb.FRect(x, ry, w, self.h - 16, cs.bg_en if not self.focus else cs.bg_dim)
        fb.FRect(x, ry, w, 1, cs.bg_dim)
        if not ilist:
            _t(fb, "没有语法问题", x + 5, ry, 0x07E0)
            fb.Window(0, 0, W - 1, H - 1)
            return
        if self.sel >= len(ilist):
            self.sel = len(ilist) - 1
        ln, kind = ilist[self.sel]
        c = EK_COLOR[kind]
        fb.FRect(x + 1, ry + 1, 3, 14, c)
        s = "L%d" % (ln + 1)
        _t(fb, s, x + 7, ry, c)
        _t(fb, EK_LABEL[kind], x + 7 + cjktext.width(s) + 3, ry, cs.fg_en)
        fb.Window(0, 0, W - 1, H - 1)


class IDE:
    def __init__(self, host, cs, f):
        self.host = host
        self.cs = cs
        self.f = f
        self.p = None
        self.focus = "edit"
        self.side = True
        self.term_mode = 1   # 0=关闭 1=半屏 2=全屏
        self.path = None
        self._full = True
        self.ctrl = False
        self.alt = False
        self.shift = False
        self._opt = False
        self._opt_used = False
        self.msg = ""
        self.alert = None
        self.pal = None
        self.prompt = None
        self._pend_run = False
        self.tree = FileTree(cs, f, self.open_file)
        self.te = SHEdit(0, 0, 10, 10, cs, f, True, True)
        self.te.SetHL(True)
        self.term = Terminal.Terminal(0, 0, 10, 10, cs, f, True)
        self.term.p = self
        self.err_mode = False      # 问题面板是否拉出
        self.errp = ErrPanel(cs, f)
        self._errc = None
        self._errv = None
        self._layout()

    # ---------- 布局 ----------
    def _layout(self):
        sw = SIDEW if self.side else 0
        self.tree.x = 0
        self.tree.y = BARH
        self.tree.w = SIDEW
        self.tree.h = H - BARH
        ew = W - sw
        m = self.term_mode
        # 终端全屏时不显示问题面板（不占用终端高度，全屏就应该是全屏）
        eh = ERRH if (self.err_mode and m != 2) else 0
        if m == 2:
            # 全屏：编辑器挪到屏幕外，终端占满整个主体区
            self.te.SetBox(sw, H, ew, 1)
            self.term.SetBox(sw, BARH, ew, H - BARH)
            self.errp.SetBox(sw, H, ew, 1)
        elif m == 1:
            self.te.SetBox(sw, BARH, ew, H - BARH - TERMH - eh)
            self.errp.SetBox(sw, H - TERMH - eh, ew, eh)
            self.term.SetBox(sw, H - TERMH + BARH, ew, TERMH - BARH)
        else:
            self.te.SetBox(sw, BARH, ew, H - BARH - eh)
            self.errp.SetBox(sw, H - eh, ew, eh)
            self.term.SetBox(sw, H, ew, 1)
        self.te.cursor = (self.focus == "edit")
        self.term.t.cursor = (self.focus == "term")
        self.tree.focus = (self.focus == "side")

    def SetBox(self, x, y, w, h):
        self._layout()

    def SetCS(self, cs):
        self.cs = cs
        self.te.SetCS(cs)
        self.term.SetCS(cs)
        self.tree.cs = cs
        self.errp.cs = cs
        if self.prompt is not None:
            self.prompt.SetCS(cs)
        self._full = True
        _ResetPaint(self.te)
        _ResetPaint(self.term)

    def OnCChange(self):
        if self.p is not None:
            self.p.OnCChange()

    # ---------- 绘制 ----------
    def _name(self):
        p = self.path
        if p:
            i = p.rfind("/")
            nm = p[i + 1:] if i >= 0 else p
        else:
            nm = "未命名"
        if self.te.change:
            nm += "*"
        return nm

    def _col(self):
        try:
            line = self.te.te.ls[self.te.l]
            c = self.te.c
            i = 0
            n = 0
            for ch in line:
                if i >= c:
                    break
                o = ord(ch)
                if o < 0x80:
                    i += 1
                elif o < 0x800:
                    i += 2
                else:
                    i += 3
                n += 1
            return n + 1
        except Exception:
            return 1

    def _info(self):
        if self.msg:
            return self.msg
        if self.pal is not None:
            return "命令"
        if self.focus == "term":
            return "终端"
        if self.focus == "side":
            return "文件"
        if self.focus == "err":
            return "问题"
        return "%d:%d" % (self.te.l + 1, self._col())

    def _bar(self, fb):
        cs = self.cs
        fb.Window(0, 0, W - 1, BARH - 1)
        fb.FRect(0, 0, W, BARH, cs.bg_dim)
        fb.FRect(0, 0, 4, BARH, cs.fg_hl)
        s = self._info()
        sw2 = cjktext.width(s)
        _t(fb, _clip(self._name(), W - sw2 - 14), 7, 0, cs.fg_en)
        # 注意配色表：fg_dis 与顶栏底色 bg_dim 同为深色，用它必然看不见
        _t(fb, s, W - sw2 - 3, 0, cs.fg_en)
        fb.Window(0, 0, W - 1, H - 1)

    def _thead(self, fb, sw):
        cs = self.cs
        # 必须跟着终端面板的真实位置走：全屏时它在顶栏下面，
        # 原来写死 H-TERMH，全屏时会在屏幕中间留一条"TERMINAL"框线擦不掉
        y = self.term.t.y
        fb.Window(sw, y, W - 1, y + BARH - 1)
        fb.FRect(sw, y, W - sw, BARH, cs.bg_dim)
        _t(fb, "终端", sw + 4, y, cs.fg_en)
        _t(fb, "Ctrl+`", W - 46, y, cs.fg_en)

    def Draw(self, fb, win):
        cs = self.cs
        if self._full:
            fb.Window(0, 0, W - 1, H - 1)
            fb.FRect(0, 0, W, H, cs.bg_dim)
            self._full = False
            _ResetPaint(self.te)
            _ResetPaint(self.term)
        self._bar(fb)
        sw = SIDEW if self.side else 0
        if self.side:
            self.tree.Draw(fb, win)
        if self.term_mode:
            self._thead(fb, sw)
            self.term.Draw(fb, win)
        self.te.Draw(fb, win)
        if self.term_mode != 2:
            if self.err_mode:
                self.errp.Draw(fb, self._errdata())
            else:
                self._errbadge(fb)
        if self.pal is not None:
            self.pal.Draw(fb, win)
        if self.prompt is not None:
            self.prompt.Draw(fb, win)
        if self.alert is not None:
            self._alert(fb)

    def _errdata(self):
        # (问题列表, 各类计数, 总数)；te._ver 变了才重算，避免每帧遍历
        te = self.te
        key = (te._ver, te._err_n)
        if self._errc is not None and self._errv == key:
            return self._errc
        ilist = te.ErrList()
        cnt, total = te.ErrStats()
        self._errc = (ilist, cnt, total)
        self._errv = key
        if ilist:
            i = self.errp.sel
            if i >= len(ilist):
                i = len(ilist) - 1
            if i < 0:
                i = 0
            self.errp.sel = i
        return self._errc

    def toggle_err(self):
        self.err_mode = not self.err_mode
        if self.err_mode:
            # 打开时整篇过一遍，面板里的数字是全文的，不只是屏幕上看得见的
            self.te.CheckAll()
            self._errc = None
            self._errv = None
        else:
            if self.focus == "err":
                self.focus = "edit"
        self._layout()
        self._full = True
        _ResetPaint(self.te)
        _ResetPaint(self.term)
        self.save_pos()

    def save_pos(self):
        # 光标位置与面板状态：退出/切面板时写盘，下次开机原样回来
        try:
            adv_store.set_state("pos", "%d,%d" % (self.te.l, self.te.c))
            adv_store.set_state("err", "1" if self.err_mode else "0")
        except Exception:
            pass

    def jump_err(self, d=0):
        if not self.err_mode:
            self.toggle_err()
        data = self._errdata()
        ilist = data[0]
        if not ilist:
            self.msg = "没有语法问题"
            return
        n = len(ilist)
        if d == 0:
            # 跳到光标之后的第一个错误
            cur = self.te.l
            i = 0
            for k in range(n):
                if ilist[k][0] > cur:
                    i = k
                    break
            self.errp.sel = i
        else:
            self.errp.sel = (self.errp.sel + d) % n
        self.set_focus("edit")
        self.te.GotoLine(ilist[self.errp.sel][0])
        self._errc = None
        self._errv = None
        self._full = True

    def _errbadge(self, fb):
        # 编辑器左下角常驻报错统计（只算语法检查出来的错误）
        try:
            n = self.te.ErrCount()
        except Exception:
            n = 0
        if n <= 0:
            return
        cs = self.cs
        s = "问题 %d" % n
        w = cjktext.width(s) + 8
        x = self.te.x + 2
        y = self.te.y + self.te.h - 16
        fb.Window(0, 0, W - 1, H - 1)
        fb.FRect(x, y, w, 16, cs.bg_dis)
        fb.Rect(x, y, w, 16, 0xFD20)
        _t(fb, s, x + 4, y, 0xFD20)

    def _alert(self, fb):
        cs = self.cs
        w = 208
        h = 78
        x = (W - w) // 2
        y = (H - h) // 2
        fb.Window(0, 0, W - 1, H - 1)
        fb.FRect(x, y, w, h, cs.bg_en)
        fb.Rect(x, y, w, h, cs.fg_hl)
        y2 = y + 6
        for ln in self.alert.split("\n"):
            _t(fb, _clip(ln, w - 10), x + 5, y2, cs.fg_en)
            y2 += 16
        _t(fb, "任意键关闭", x + 5, y + h - 16, cs.fg_dis)

    # ---------- 焦点 / 面板 ----------
    def set_focus(self, f):
        self.focus = f
        self.te.cursor = (f == "edit")
        self.term.t.cursor = (f == "term")
        self.tree.focus = (f == "side")
        self.errp.focus = (f == "err")
        if f == "term":
            # 只有真正把焦点给终端时才接管 REPL（开机不自启）
            self.host.on_repl(True)

    def _cyc_focus(self):
        order = ["edit"]
        if self.term_mode:
            order.append("term")
        if self.side:
            order.append("side")
        if self.err_mode and self.term_mode != 2:
            order.append("err")
        try:
            i = order.index(self.focus)
        except ValueError:
            i = -1
        self.set_focus(order[(i + 1) % len(order)])

    def set_side(self, on):
        if on == self.side:
            return
        self.side = on
        try:
            adv_store.set_state("side", 1 if on else 0)
            adv_store.set_state("layout", "full" if on else "zen")
            adv_store.log("layout", "side=%d term=%d" % (1 if on else 0, self.term_mode))
        except Exception:
            pass
        if not on and self.focus == "side":
            self.focus = "edit"
        self._layout()
        self._full = True
        _ResetPaint(self.te)
        _ResetPaint(self.term)

    def set_term(self, on):
        self._set_term_mode(1 if on else 0)

    def _set_term_mode(self, m):
        if m == self.term_mode:
            return
        self.term_mode = m
        try:
            adv_store.set_state("term", m)
            adv_store.log("layout", "term=%d side=%d" % (m, 1 if self.side else 0))
        except Exception:
            pass
        if not m and self.focus == "term":
            self.focus = "edit"
        if m:
            self.host.on_repl(True)
        self._layout()
        self._full = True
        _ResetPaint(self.te)
        _ResetPaint(self.term)
        self.OnCChange()

    def cycle_term(self):
        # 关闭 -> 半屏 -> 全屏 -> 关闭
        self._set_term_mode((self.term_mode + 1) % 3)

    # ---------- 文件操作 ----------
    def _defpath(self):
        try:
            if os.stat("/sd")[0] & 0x4000:
                return "/sd/"
        except OSError:
            pass
        try:
            return os.getcwd() + "/"
        except Exception:
            return "/"

    def restore_state(self):
        """开机恢复：上次的布局（禅模式/全分隔）+ 上次打开的文件。"""
        st = {}
        try:
            st = adv_store.load_state()
        except Exception:
            return
        try:
            if "side" in st:
                self.side = bool(int(st["side"]))
            if "term" in st:
                self.term_mode = int(st["term"])
            if self.side and self.term_mode == 0:
                self.side = True
            self._layout()
            self._full = True
            _ResetPaint(self.te)
            _ResetPaint(self.term)
        except Exception:
            pass
        f = st.get("file")
        if f:
            try:
                os.stat(f)
                adv_store.log("restore", f)
                self.open_file(f)
            except Exception:
                pass
        # 光标回到离开时的位置，面板状态也一起还原（不看用户有没有按键）
        p = st.get("pos")
        if p:
            try:
                a, b = p.split(",")
                self.te.SetCursor(int(a), int(b))
            except Exception:
                pass
        try:
            if int(st.get("err", "0")):
                self.toggle_err()
        except Exception:
            pass
        try:
            self.te.CheckAll()
        except Exception:
            pass

    def new_file(self):
        self.te.Clear()
        self.te.PreScan(self.te.te.ls)
        self.te.sel_a = None
        self.te._ghost = ""
        self.te.change = False
        self.path = None
        self.msg = ""
        self.set_focus("edit")
        self._full = True
        _ResetPaint(self.te)
        dev.clean()

    def open_file(self, path):
        try:
            fp = open(path, "r")
            data = fp.read()
            fp.close()
        except Exception as e:
            self.alert = "打开失败：\n" + str(e)
            return
        if len(data) > 60000:
            self.alert = "文件过大\n超过 60KB 不能打开"
            return
        lines = data.split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        if not lines:
            lines.append("")
        self.te.te.ls[:] = lines
        self.te.PreScan(lines)
        self.te.ToBegin()
        self.te.sel_a = None
        self.te._ghost = ""
        self.te._tks = None
        self.te._hst = None
        self.te._df = 0
        self.te.change = False
        self.path = path
        try:
            adv_store.set_state("file", path)
            adv_store.log("open", path)
        except Exception:
            pass
        self.te.SetHL(path.lower().endswith(".py"))
        self.msg = ""
        self.set_focus("edit")
        self._full = True
        _ResetPaint(self.te)
        dev.clean()
        # 打开即算一次完整检查，左下角“问题 N”立刻有数，不必等敲键
        try:
            self.te.CheckAll()
        except Exception:
            pass
        self.save_pos()

    def save(self, path=None):
        p = path if path else self.path
        if not p:
            self.ask_path(False)
            return False
        try:
            fp = open(p, "w")
            for line in self.te.te.ls:
                fp.write(line)
                fp.write("\n")
            fp.close()
            self.te.change = False
            self.path = p
            try:
                adv_store.set_state("file", p)
                adv_store.log("save", p)
            except Exception:
                pass
            self.msg = "已保存"
            dev.clean()
            self.save_pos()
            return True
        except Exception as e:
            self.alert = "保存失败：\n" + str(e)
            return False

    def ask_path(self, run_after):
        self._pend_run = run_after
        self.prompt = Prompt(self.cs, self.f, "另存为", self._defpath(), self._do_save)

    def _do_save(self, path):
        if not path:
            return
        if self.save(path) and self._pend_run:
            self._pend_run = False
            self.run()

    # ---------- 内存 ----------
    def _mem(self):
        # 返回 (空闲KB, 已用KB)，数据来自 C 层 nekoheap（含 split heap 各区域）
        m = dev.mem()
        if not m:
            return -1, -1
        _a, _t, _p = m
        return _t - _a, _a

    def mem_clean(self, quiet=False):
        # 一键清空运行内存。
        # 这里不再 gc.collect()：它只是把死块标记成空闲，按需扩出来的 split
        # heap 区域不会还回系统、碎片也不会消失，所以"回收"完可用内存几乎不变。
        # dev.wipe() 是 C 层请求：下一次安全点把整块 Python 堆归还系统并清零，
        # 等于重新初始化，之后外壳按软复位重建界面（约 1 秒）。
        _ResetPaint(self)
        f, a = self._mem()
        self._full = True
        self.msg = "重置运行内存…"
        dev.wipe()
        if not quiet:
            self.alert = "正在重置运行内存\n已用 %dK，随后重新载入" % a
        return f, a

    # ---------- 运行 ----------
    def run(self):
        p = self.path
        if not p:
            self.ask_path(True)
            return
        if self.te.change:
            if not self.save(p):
                return
        self.set_term(True)
        self.set_focus("term")
        # 这里不再强制清空内存（那会把解释器重启）。
        # 交给 C 层按水位判断：真的超过 2/3 才整块重置。
        dev.clean()
        # 关键：绝不能在这里内联 exec()——那会占死主循环，键盘事件虽然
        # 还能收到，但 Ctrl+C 写进队列后没有任何人读（REPL 没在轮询），
        # 程序一进 while True 整个界面就永久卡死。
        # 正确做法：把命令当作"用户输入"喂给 REPL（dupterm）。REPL 执行
        # 期间收到 0x03 会真正抛 KeyboardInterrupt，随时可以中断。
        try:
            self.term.write(b"\r\n")
            q = self.term.q
            cmd = 'exec(open("%s").read())' % p.replace('"', '\\"')
            for b in cmd.encode():
                q.append(b)
            q.append(13)  # \r 执行
            self.term._Notify()
            self.msg = "运行中"
        except Exception as e:
            self.alert = "运行失败：\n" + str(e)

    # ---------- 命令面板 ----------
    def open_pal(self):
        if self.prompt is not None:
            return
        self.pal = Palette(self.cs, self.f, PAL)

    def _act(self, k):
        if k == "new":
            self.new_file()
        elif k == "save":
            self.save()
        elif k == "saveas":
            self.ask_path(False)
        elif k == "run":
            self.run()
        elif k == "files":
            self.set_side(True)
            self.set_focus("side")
        elif k == "term":
            self.cycle_term()
        elif k == "termfull":
            self._set_term_mode(2)
        elif k == "errpanel":
            self.toggle_err()
        elif k == "errnext":
            self.jump_err(1)
        elif k == "side":
            self.set_side(not self.side)
        elif k == "theme":
            self.host.on_theme()
        elif k == "bri+":
            self.host.on_bright(1)
        elif k == "bri-":
            self.host.on_bright(-1)
        elif k == "repl":
            self.host.on_repl(True)
        elif k == "wlan":
            self.host.on_wlan()
        elif k == "word":
            self.host.on_word()
        elif k == "sleep":
            self.host.on_sleep()
        elif k == "clean":
            self.mem_clean()
        elif k == "dsleep":
            self.host.on_dsleep()

    # ---------- 按键 ----------
    def _gkey(self, k):
        if k == dev.KSC_B:
            self.set_side(not self.side)
            return True
        if k == dev.KSC_GRAVE or k == dev.KSC_J:
            self.cycle_term()
            return True
        if k == dev.KSC_R:
            self.run()
            return True
        if k == dev.KSC_S:
            self.save()
            return True
        if k == dev.KSC_N:
            self.new_file()
            return True
        if k == dev.KSC_P:
            self.open_pal()
            return True
        if k == dev.KSC_E:
            # 终端里的 Ctrl+E 是"移到行尾"，别抢
            if self.focus != "term":
                self.toggle_err()
                return True
            return False
        if k == dev.KSC_K:
            if self.focus != "term":
                self.jump_err(1)
                return True
            return False
        if k == dev.KSC_TAB:
            self._cyc_focus()
            return True
        if k == dev.KSC_Q:
            # 退出 IDE 回引导页（Ctrl+Q）：先把光标/布局落盘再走
            self.save_pos()
            try:
                self.host._Quit()
            except Exception:
                # host 可能不是 Shell 实例，退回模块级函数
                try:
                    import sys
                    sys.modules["shell"]._Quit()
                except Exception:
                    pass
            return True
        return False

    def _akey(self, k, d1):
        if k == dev.KSC_RSB or d1 == dev.KV_UP:
            self.host.on_bright(1)
            return True
        if k == dev.KSC_LSB or d1 == dev.KV_DOWN:
            self.host.on_bright(-1)
            return True
        return False

    def OnKBE(self, e, d0, d1):
        if self.alert is not None:
            if e != dev.KBE_UP:
                self.alert = None
                return True
            return False
        # 修饰键状态必须在 IDE 层统一维护并同步到子控件：
        # 弹层（面板/弹窗）打开时按键不会路由到子控件，Ctrl down 传给了
        # 编辑器、Ctrl up 却被弹层吞掉，te.ctrl 就永久卡在按下状态——
        # 之后所有字母都被当成"Ctrl 组合键"吞掉，中文输入法也打不了字
        if d0 == dev.KSC_CTRL:
            if e == dev.KBE_DOWN:
                self.ctrl = True
                self.te.ctrl = True
                self.term.t.ctrl = True
            elif e == dev.KBE_UP:
                self.ctrl = False
                self.te.ctrl = False
                self.term.t.ctrl = False
        elif d0 == dev.KSC_ALT:
            if e == dev.KBE_DOWN:
                self.alt = True
            elif e == dev.KBE_UP:
                self.alt = False
        elif d0 == dev.KSC_SHIFT:
            if e == dev.KBE_DOWN:
                self.shift = True
            elif e == dev.KBE_UP:
                self.shift = False
        if self.prompt is not None:
            pr = self.prompt
            r = pr.OnKBE(e, d0, d1)
            if pr.done:
                self.prompt = None
                self._full = True
            return r
        if self.pal is not None:
            pa = self.pal
            r = pa.OnKBE(e, d0, d1)
            if pa.done:
                k = pa.key
                self.pal = None
                self._full = True
                if k is not None:
                    self._act(k)
            return r

        if e == dev.KBE_DOWN:
            if d0 == dev.KSC_CTRL:
                self.ctrl = True
            elif d0 == dev.KSC_ALT:
                self.alt = True
            elif d0 == dev.KSC_SHIFT:
                self.shift = True
            elif d0 == dev.KSC_OPT:
                self._opt = True
                self._opt_used = False
            else:
                if self._opt:
                    self._opt_used = True
                if self.msg:
                    self.msg = ""
                if self.ctrl and self._gkey(d0):
                    return True
                if self.alt and self._akey(d0, d1):
                    return True
                if d1 == dev.KV_ESC:
                    return self._esc(e, d0, d1)
        elif e == dev.KBE_UP:
            if d0 == dev.KSC_CTRL:
                self.ctrl = False
            elif d0 == dev.KSC_ALT:
                self.alt = False
            elif d0 == dev.KSC_SHIFT:
                self.shift = False
            elif d0 == dev.KSC_OPT:
                if self._opt and not self._opt_used:
                    self._opt = False
                    self.host.on_theme()
                    return True
                self._opt = False
        if e == dev.KBE_INPUT and self._opt:
            # Opt+字符是组合键（比如 Opt+方向选区），不算单击 Opt
            self._opt_used = True
        return self._route(e, d0, d1)

    def _esc(self, e, d0, d1):
        if self.focus == "edit" and self.te.ime is not None and self.te.ime.composing():
            return self.te.OnKBE(e, d0, d1)
        if self.focus == "edit" and self.term_mode:
            self._set_term_mode(0)
            return True
        if self.focus != "edit":
            self.set_focus("edit")
            return True
        return False

    def _errkey(self, e, d0, d1):
        if e != dev.KBE_DOWN:
            return True
        data = self._errdata()
        ilist = data[0]
        n = len(ilist)
        if not n:
            return True
        d = 0
        if d1 == dev.KV_UP or d0 == dev.KSC_SEMI:
            d = -1
        elif d1 == dev.KV_DOWN or d0 == dev.KSC_FS:
            d = 1
        if d:
            self.errp.sel = (self.errp.sel + d) % n
            # 选中项跟着跳到对应行，列表和光标一起走
            self.te.GotoLine(ilist[self.errp.sel][0])
            self._full = True
            return True
        if d1 == dev.KSC_ENTER or d0 == dev.KSC_ENTER:
            self.set_focus("edit")
            self.te.GotoLine(ilist[self.errp.sel][0])
            self._full = True
            return True
        return True

    def _route(self, e, d0, d1):
        if self.focus == "err":
            return self._errkey(e, d0, d1)
        if self.focus == "side":
            return self.tree.OnKBE(e, d0, d1)
        if self.focus == "term":
            # Ctrl+方向键：滚动终端视图，不动光标（和编辑器一致）。
            # 输出比面板长时靠它翻回去看完整报错。
            # 这台机器的方向键在 Fn 层：Ctrl+方向 时 d1 可能不是 KV_*，
            # 必须像编辑器那样再从 d0（; . , /）推断一次，否则真机按了没反应
            _dg = d1
            if self.ctrl and d1 not in (
                    dev.KV_UP, dev.KV_DOWN, dev.KV_LEFT, dev.KV_RIGHT):
                if d0 == dev.KSC_SEMI:
                    _dg = dev.KV_UP
                elif d0 == dev.KSC_FS:
                    _dg = dev.KV_DOWN
                elif d0 == dev.KSC_COMMA:
                    _dg = dev.KV_LEFT
                elif d0 == dev.KSC_SLASH:
                    _dg = dev.KV_RIGHT
            if self.ctrl and e == dev.KBE_DOWN and _dg in (
                dev.KV_UP, dev.KV_DOWN, dev.KV_LEFT, dev.KV_RIGHT):
                d1 = _dg
                t = self.term.t
                if d1 == dev.KV_UP:
                    sy = t.sy - (t.fh + t.gap)
                    t._UpdateOR()
                    t._SetScroll(t.sx, sy)
                elif d1 == dev.KV_DOWN:
                    sy = t.sy + (t.fh + t.gap)
                    t._UpdateOR()
                    t._SetScroll(t.sx, sy)
                else:
                    sx = t.sx + (-t.fw * 4 if d1 == dev.KV_LEFT else t.fw * 4)
                    t._UpdateOR()
                    t._SetScroll(sx, t.sy)
                # 滚到底 = 恢复跟随新输出；往上翻 = 暂停跟随，
                # 否则程序一边跑输出一边把视图拽回底部，根本看不了历史报错
                t.follow = (t.sy >= t.ry)
                # 滚动打破了差分缓存的前提，整块终端重画
                t._dst = None
                try:
                    t._dsig.clear()
                except Exception:
                    pass
                self.OnCChange()
                return True
            return self.term.OnKBE(e, d0, d1)
        return self.te.OnKBE(e, d0, d1)
