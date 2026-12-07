# Copyright (C) 2025 Hongyi Chen (BeanPieChen)
# Licensed under the MIT License
#
# 模拟终端（命令面板入口，懒加载）。
#
# 一个纯 Python 的小型 Unix 风格 shell：真文件系统（/sd 或内部盘）、
# 真命令（ls/cd/cat/mkdir/rm/cp/mv/df/mem/date…），带历史、滚动输出、
# 光标闪烁，观感参考 LX Shell。没有任何音频代码。
#
# 设计约束：
#   * 只有命令面板选中「模拟终端」时才 import，不打开就不占内存；
#   * Draw / OnKBE / Tick 全部异常隔离，终端内部出问题只降级自己，
#     绝不让异常冒到 shell.main() 把 IDE 主循环打死；
#   * 命令执行逐条 try/except，坏路径/坏参数只回一行 err:，不退出。

import os
import time
import gc
import dev

W = dev.DP_WIDTH
H = dev.DP_HEIGHT

BARH = 17
ROW = 17

BG = dev.DPC_X           # 黑底
FG = dev.DPC_G           # 终端绿
DIM = dev.DPC_DG         # 暗绿
HIL = dev.DPC_W          # 白
ERR = dev.DPC_R          # 红
ACC = dev.DPC_C          # 青

MAX_LINES = 200


def _clip(s, mw):
    # MicroPython 的 str 按字节索引，中文要按字符累计像素宽（8px / 16px）
    w = 0
    o = ""
    for ch in s:
        cw = 16 if ord(ch) >= 0x80 else 8
        if w + cw > mw:
            break
        w += cw
        o += ch
    return o


def _t(fb, s, x, y, fg=FG):
    try:
        import cjktext
        cjktext.draw(fb, s, x, y, fg, None)
    except Exception:
        try:
            fb.text(s, x, y, fg)
        except Exception:
            pass


def _sz(n):
    if n < 1024:
        return "%dB" % n
    if n < 1048576:
        return "%.1fK" % (n / 1024.0)
    return "%.1fM" % (n / 1048576.0)


class TermApp:
    def __init__(self, host, cs, f, on_exit, ui):
        self.host = host
        self.cs = cs
        self.f = f
        self.on_exit = on_exit
        self.ui = ui
        self.ready = True
        self.alive = True
        self.lines = []
        self.buf = ""
        self.hist = []
        self.hi = -1
        self.blink = 0
        self.t_blink = time.ticks_ms()
        # 起始目录：有 SD 卡就进 /sd，否则在根
        self.cwd = "/sd" if self._isdir("/sd") else "/"
        self.out("M5SH 0.1  —  help 查看命令, Esc 退出")
        try:
            self.blink = 1
            self._draw_full()
        except Exception:
            pass

    # ---------------- 输出 ----------------
    def out(self, s):
        # 一行一行存，滚动窗口只保留最后 MAX_LINES 行
        if s is None:
            s = ""
        s = str(s)
        if "\n" in s:
            for ln in s.split("\n"):
                self.lines.append(ln)
        else:
            self.lines.append(s)
        if len(self.lines) > MAX_LINES:
            del self.lines[0:len(self.lines) - MAX_LINES]

    def err(self, s):
        self.out("err: " + str(s))

    # ---------------- 路径 ----------------
    def _isdir(self, p):
        try:
            os.listdir(p)
            return True
        except Exception:
            return False

    def _join(self, p):
        if not p:
            return self.cwd
        if p == ".":
            return self.cwd
        if p.startswith("/"):
            base = p
        elif p.startswith("~"):
            base = p[1:] if len(p) > 1 else "/sd"
            if not base.startswith("/"):
                base = "/sd/" + base
        else:
            base = (self.cwd.rstrip("/") + "/" + p)
        # 折叠 // . ..
        parts = []
        for seg in base.split("/"):
            if seg == "" or seg == ".":
                continue
            if seg == "..":
                if parts:
                    parts.pop()
            else:
                parts.append(seg)
        return "/" + "/".join(parts)

    # ---------------- 解析 ----------------
    def _split(self, s):
        out = []
        cur = ""
        q = None
        for ch in s:
            if q:
                if ch == q:
                    q = None
                else:
                    cur += ch
            elif ch == '"' or ch == "'":
                q = ch
            elif ch == " " or ch == "\t":
                if cur:
                    out.append(cur)
                    cur = ""
            else:
                cur += ch
        if cur:
            out.append(cur)
        return out

    # ---------------- 命令 ----------------
    def _run(self, line):
        argv = self._split(line.strip())
        if not argv:
            return
        cmd = argv[0]
        args = argv[1:]
        try:
            self._cmd(cmd, args)
        except Exception as e:
            self.err(e)

    def _cmd(self, cmd, args):
        if cmd == "help":
            self.out("ls [-l]  cd  pwd  cat  head  mkdir  rmdir  rm  cp  mv")
            self.out("touch  echo  df  mem  date  uptime  clear  history  exit")
        elif cmd == "ls" or cmd == "dir":
            long_ = False
            path = self.cwd
            for a in args:
                if a == "-l" or a == "-la":
                    long_ = True
                else:
                    path = self._join(a)
            names = os.listdir(path)
            names.sort()
            if not names:
                self.out("  (empty)")
                return
            for nm in names:
                p = path.rstrip("/") + "/" + nm
                try:
                    st = os.stat(p)
                    d = st[0] & 0x4000
                    sz = st[6]
                except Exception:
                    d = 0
                    sz = 0
                if d:
                    self.out(("d " if long_ else "  ") + nm + "/")
                elif long_:
                    self.out("%6s %s" % (_sz(sz), nm))
                else:
                    self.out("  " + nm)
        elif cmd == "cd":
            if not args:
                self.cwd = "/sd" if self._isdir("/sd") else "/"
                return
            p = self._join(args[0])
            if self._isdir(p):
                self.cwd = p
            else:
                self.err("not a directory: " + p)
        elif cmd == "pwd":
            self.out(self.cwd)
        elif cmd == "cat":
            if not args:
                self.err("usage: cat <file>")
                return
            p = self._join(args[0])
            f = open(p, "r")
            try:
                while True:
                    chunk = f.read(1024)
                    if not chunk:
                        break
                    self.out(chunk)
            finally:
                f.close()
        elif cmd == "head":
            n = 10
            p = None
            for a in args:
                if a.isdigit():
                    n = int(a)
                else:
                    p = a
            if p is None:
                self.err("usage: head [-n] <file>")
                return
            f = open(self._join(p), "r")
            try:
                i = 0
                while i < n:
                    ln = f.readline()
                    if not ln:
                        break
                    self.out(ln.rstrip("\n"))
                    i += 1
            finally:
                f.close()
        elif cmd == "mkdir" or cmd == "rmdir":
            if not args:
                self.err("usage: %s <dir>" % cmd)
                return
            for a in args:
                p = self._join(a)
                if cmd == "mkdir":
                    try:
                        os.mkdir(p)
                        self.out("mkdir " + p)
                    except OSError as e:
                        self.err(e)
                else:
                    try:
                        os.rmdir(p)
                        self.out("rmdir " + p)
                    except OSError as e:
                        self.err(e)
        elif cmd == "rm":
            if not args:
                self.err("usage: rm <file>")
                return
            for a in args:
                p = self._join(a)
                try:
                    os.remove(p)
                    self.out("rm " + p)
                except OSError as e:
                    self.err(e)
        elif cmd == "cp" or cmd == "mv":
            if len(args) < 2:
                self.err("usage: %s <src> <dst>" % cmd)
                return
            src = self._join(args[0])
            dst = self._join(args[1])
            if self._isdir(dst):
                dst = dst.rstrip("/") + "/" + src.split("/")[-1]
            if cmd == "mv":
                try:
                    os.rename(src, dst)
                    self.out("mv %s -> %s" % (src, dst))
                except OSError as e:
                    self.err(e)
                return
            fi = open(src, "rb")
            fo = open(dst, "wb")
            try:
                while True:
                    b = fi.read(1024)
                    if not b:
                        break
                    fo.write(b)
            finally:
                try:
                    fi.close()
                finally:
                    fo.close()
            self.out("cp %s -> %s" % (src, dst))
        elif cmd == "touch":
            if not args:
                self.err("usage: touch <file>")
                return
            for a in args:
                p = self._join(a)
                try:
                    f = open(p, "a")
                    f.close()
                    self.out("touch " + p)
                except OSError as e:
                    self.err(e)
        elif cmd == "echo":
            self.out(" ".join(args))
        elif cmd == "df":
            try:
                st = os.statvfs(self.cwd)
                total = st[0] * st[2]
                free = st[0] * st[3]
                self.out("total %s  free %s  used %s" % (_sz(total), _sz(free), _sz(total - free)))
            except Exception as e:
                self.err(e)
        elif cmd == "mem" or cmd == "free":
            try:
                gc.collect()
                self.out("gc free %s  alloc %s" % (_sz(gc.mem_free()), _sz(gc.mem_alloc())))
            except Exception as e:
                self.err(e)
        elif cmd == "date":
            t = time.localtime()
            self.out("%04d-%02d-%02d %02d:%02d:%02d" %
                     (t[0], t[1], t[2], t[3], t[4], t[5]))
        elif cmd == "uptime":
            try:
                ms = time.ticks_ms()
                s = ms // 1000
                self.out("up %ds (%02d:%02d:%02d)" % (s, s // 3600, (s // 60) % 60, s % 60))
            except Exception as e:
                self.err(e)
        elif cmd == "uname":
            try:
                os.uname() and None
            except Exception:
                pass
            try:
                u = os.uname()
                self.out(" ".join([str(x) for x in u]))
            except Exception:
                self.out("MicroPython cardputer-adv")
        elif cmd == "clear":
            self.lines = []
        elif cmd == "history":
            for i in range(len(self.hist)):
                self.out("%3d  %s" % (i + 1, self.hist[i]))
        elif cmd == "exit":
            self.close()
        elif cmd == "mp3" or cmd == "play":
            self.out("audio: 本固件不含播放器")
        else:
            self.err("%s: command not found" % cmd)

    # ---------------- 生命周期 ----------------
    def close(self):
        self.alive = False
        cb = self.on_exit
        self.on_exit = None
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def Close(self):
        self.close()

    def SetBox(self, x, y, w, h):
        pass

    # ---------------- 绘制 ----------------
    def _rows(self):
        n = (H - BARH - ROW - 4) // ROW
        return n if n > 1 else 1

    def _draw_full(self):
        if self.ui is not None:
            self.ui.fb.full = True
            self.ui.Draw()

    def Draw(self, fb, win):
        try:
            self._draw(fb)
        except Exception:
            pass

    def _draw(self, fb):
        fb.Window(0, 0, W - 1, H - 1)
        fb.FRect(0, 0, W, H, BG)
        # 顶栏
        _t(fb, "模拟终端  " + _clip(self.cwd, W - 70), 2, 0, ACC)
        fb.HLine(0, BARH, W, DIM)
        # 输出区
        rows = self._rows()
        y = BARH + 2
        shown = self.lines[-rows:]
        for ln in shown:
            _t(fb, _clip(ln, W - 4), 2, y, FG)
            y += ROW
        # 输入行
        iy = H - ROW
        fb.HLine(0, iy - 1, W, DIM)
        prompt = "$ "
        _t(fb, prompt, 2, iy, HIL)
        head = _clip(self.buf, W - 26)
        _t(fb, head, 18, iy, HIL)
        if self.blink:
            x = 18
            for ch in head:
                x += 16 if ord(ch) >= 0x80 else 8
            if x > W - 10:
                x = W - 10
            _t(fb, "_", x, iy, FG)

    # ---------------- 按键 ----------------
    def OnKBE(self, e, d0, d1):
        try:
            return self._on_kbe(e, d0, d1)
        except Exception as ex:
            try:
                self.err(ex)
            except Exception:
                pass
            return True

    def _on_kbe(self, e, d0, d1):
        if e == dev.KBE_INPUT:
            # 可打印 ASCII
            if 32 <= d0 <= 126:
                if len(self.buf) < 200:
                    self.buf += chr(d0)
            self._show()
            return True
        if e != dev.KBE_DOWN:
            return False
        if d0 == dev.KSC_BS:
            if self.buf:
                self.buf = self.buf[:-1]
            self._show()
            return True
        if d0 == dev.KSC_ENTER or d1 == dev.KSC_ENTER:
            line = self.buf
            self.buf = ""
            self.out("$ " + line)
            if line.strip():
                if not self.hist or self.hist[-1] != line:
                    self.hist.append(line)
                    if len(self.hist) > 64:
                        del self.hist[0]
                self.hi = -1
                self._run(line)
            self._show()
            return True
        if d1 == dev.KV_UP:
            if self.hist:
                if self.hi < 0:
                    self.hi = len(self.hist) - 1
                elif self.hi > 0:
                    self.hi -= 1
                self.buf = self.hist[self.hi]
            self._show()
            return True
        if d1 == dev.KV_DOWN:
            if self.hist and self.hi >= 0:
                if self.hi < len(self.hist) - 1:
                    self.hi += 1
                    self.buf = self.hist[self.hi]
                else:
                    self.hi = -1
                    self.buf = ""
            self._show()
            return True
        if d0 == dev.KSC_TAB:
            # 简单补全：唯一匹配补到行尾，多个匹配列出
            if self.buf:
                self._complete()
                self._show()
            return True
        if d1 == dev.KV_ESC:
            self.close()
            return False
        if d1 == dev.KV_LEFT or d1 == dev.KV_RIGHT:
            return True
        return True

    def _complete(self):
        try:
            tok = self.buf.split(" ")[-1]
            base = tok if tok else ""
            slash = base.rfind("/")
            d = self._join(base[:slash + 1] if slash >= 0 else "")
            pre = base[slash + 1:]
            names = os.listdir(d)
            hits = [n for n in names if n.startswith(pre)]
            if len(hits) == 1:
                self.buf = self.buf[:len(self.buf) - len(tok)] + (base[:slash + 1] if slash >= 0 else "") + hits[0]
            elif len(hits) > 1:
                self.out("  ".join(hits[:20]))
        except Exception:
            pass

    def _show(self):
        # 按键即重绘（终端体量小，整屏重绘也不卡）
        try:
            self._draw_full()
        except Exception:
            pass

    def Tick(self):
        try:
            now = time.ticks_ms()
            if time.ticks_diff(now, self.t_blink) >= 500:
                self.t_blink = now
                self.blink = 0 if self.blink else 1
                self._show()
        except Exception:
            pass
