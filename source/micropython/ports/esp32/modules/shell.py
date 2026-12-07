# Copyright (C) 2025 Hongyi Chen (BeanPieChen)
# Licensed under the MIT License
#
# 外壳：只负责「全局服务」（亮度 / 主题 / WLAN / 休眠 / dupterm）与把键盘事件
# 转给 IDE。界面本身全部在 ide.py 里。

import adv_store
import time
import dev
from UI import UI, _ResetPaint
import CS
import t5200c_8x16 as f
import Terminal
import ide as IDEM
import WLANM
from os import dupterm
from esp32 import wake_on_ext0
from machine import Pin, lightsleep, deepsleep, Timer, RTC

# 开机是否自动把 REPL 挂到屏幕终端。
# 关掉（False）：开机只显示 IDE，屏幕终端在你按 Ctrl+` 打开面板或运行文件时
# 才接管 REPL，避免一上电就抢走串口 REPL 的输出。想恢复旧行为改成 True。
_AUTO_DUPTERM = False

_show = True
_p0 = None
_ui = None
_shell = None
_wlanm = None
_timer = None
_rtc = None
_css = [CS.BLUE, CS.WHITE, CS.GREEN, CS.ORANGE, CS.CYAN, CS.PURPLE, CS.YELLOW, CS.RED]
_csn = ["蓝色", "白色", "绿色", "橙色", "青色", "紫色", "黄色", "红色"]
_cs = 0


class Shell:
    def __init__(self):
        self.p = None
        self.wlan = None
        self.term = None
        self.word = None
        self.ide = IDEM.IDE(self, _css[_cs], f)
        self.ide.p = self

    # 根控件接口
    def SetBox(self, x, y, w, h):
        self.ide.SetBox(0, 0, w, h)
        if self.wlan is not None:
            self.wlan.SetBox(0, 0, w, h)
        if self.term is not None:
            self.term.SetBox(0, 0, w, h)
        if self.word is not None:
            self.word.SetBox(0, 0, w, h)

    def Draw(self, fb, win):
        if self.word is not None:
            self.word.Draw(fb, win)
        elif self.term is not None:
            self.term.Draw(fb, win)
        elif self.wlan is not None:
            self.wlan.Draw(fb, win)
        else:
            self.ide.Draw(fb, win)

    def OnKBE(self, e, d0, d1):
        if self.word is not None:
            return self.word.OnKBE(e, d0, d1)
        if self.term is not None:
            return self.term.OnKBE(e, d0, d1)
        if self.wlan is not None:
            return self.wlan.OnKBE(e, d0, d1)
        return self.ide.OnKBE(e, d0, d1)

    def _Quit(self):
        # IDE 里的 self.host 就是这个 Shell 实例，Ctrl+Q 走这里
        global _quit
        _quit = True

    def OnCChange(self):
        if self.p is not None:
            self.p.OnCChange()

    # 全局服务
    def on_theme(self):
        global _cs
        _cs += 1
        if _cs >= len(_css):
            _cs = 0
        self.ide.SetCS(_css[_cs])
        self.ide.msg = "主题 " + _csn[_cs]
        try:
            adv_store.set_state("theme", _cs)
            adv_store.log("theme", _csn[_cs])
        except Exception:
            pass
        if _ui is not None:
            _ui.Draw()

    def on_bright(self, d):
        v = dev._bl + d
        if v < 0:
            v = 0
        elif v > len(dev._bld) - 1:
            v = len(dev._bld) - 1
        dev._bl = v
        try:
            dev._pwm.duty(dev._bld[v])
        except Exception:
            pass
        self.ide.msg = "亮度 %d/6" % (v + 1)
        try:
            adv_store.set_state("bright", v)
            adv_store.log("bright", "%d/6" % (v + 1))
        except Exception:
            pass
        if _ui is not None:
            _ui.Draw()

    def on_repl(self, en):
        try:
            dupterm(self.ide.term if en else None)
        except Exception:
            pass

    def on_lxsh(self):
        """切到第二槽固件（LX Shell，分区 ota_1）并重启。

        两个固件是并列的 app 镜像：这里只把 otadata 指向 ota_1，
        引导器下次上电就进 LX Shell；LX Shell 里用 `boot ide` 切回来。
        分区表没更新（没有 ota_1）时给提示，不重启，避免变砖。
        """
        global _ui
        try:
            import esp32
            import machine
        except Exception:
            self.ide.msg = "缺 esp32 模块"
            return
        part = None
        try:
            for q in esp32.Partition.find(esp32.Partition.TYPE_APP, 0x11):
                part = q
        except Exception:
            part = None
        if part is None:
            self.ide.msg = "无 LX Shell 分区(先刷分区表)"
            if _ui is not None:
                _ui.fb.full = True
                _ui.Draw()
            return
        try:
            part.set_boot()
        except Exception as e:
            self.ide.msg = "切换失败"
            try:
                import sys
                sys.print_exception(e)
            except Exception:
                pass
            return
        self.ide.msg = "重启进入 LX Shell"
        try:
            if _ui is not None:
                _ui.fb.full = True
                _ui.Draw()
        except Exception:
            pass
        try:
            time.sleep_ms(600)
        except Exception:
            pass
        machine.reset()


    def on_term(self):
        """懒加载模拟终端：只有命令面板选中它才 import """
        global _ui
        if self.term is not None or self.wlan is not None:
            return
        try:
            import gc as _gc
            _gc.collect()
        except Exception:
            pass
        try:
            import termapp
        except Exception as e:
            self.ide.msg = "终端不可用"
            try:
                import sys
                sys.print_exception(e)
            except Exception:
                pass
            return
        app = termapp.TermApp(self, _css[_cs], f, _OnTermExit, _ui)
        app.p = self
        if not getattr(app, "ready", False):
            self.ide.msg = getattr(app, "msg", "终端启动失败")
            try:
                app.Close()
            except Exception:
                pass
            if _ui is not None:
                _ui.fb.full = True
                _ResetPaint(self)
                _ui.Draw()
            return
        self.term = app
        if _ui is not None:
            _ui.fb.full = True
            _ResetPaint(self)
            _ui.Draw()

    def on_word(self):
        """懒加载英语单词：只有命令面板选中它才 import """
        global _ui
        if self.word is not None:
            return
        try:
            import gc as _gc
            _gc.collect()
        except Exception:
            pass
        try:
            import wordbook
        except Exception as e:
            self.ide.msg = "单词模块不可用"
            try:
                import sys
                sys.print_exception(e)
            except Exception:
                pass
            return
        try:
            app = wordbook.WordBook(self, _css[_cs], f, _OnWordExit, _ui)
        except Exception as e:
            # 单词模块自身出错（含内存不足）只回一条提示，绝不让异常
            # 冒到 main() 把整机重启；界面仍旧留在 IDE。
            try:
                import sys, gc as _g
                sys.print_exception(e)
                _g.collect()
            except Exception:
                pass
            self.ide.msg = "单词模块出错"
            return
        app.p = self
        self.word = app
        if _ui is not None:
            _ui.fb.full = True
            _ResetPaint(self)
            _ui.Draw()

    def on_wlan(self):
        global _wlanm
        if self.wlan is not None:
            return
        self.wlan = WLANM.WLANM(0, 0, 240, 135, _css[_cs], f, _OnWLANExit)
        self.wlan.p = self
        self.wlan.on_repeat = _OnWLANR
        self.wlan._SetMode(0)
        _wlanm = self.wlan
        if _ui is not None:
            _ui.fb.full = True
            _ui.Draw()

    def redraw(self):
        # 播放器进度用的低频整屏重绘（500ms 一次），不额外起定时器
        if _ui is not None:
            _ui.fb.full = True
            _ui.Draw()

    def on_sleep(self):
        _lsleep()

    def on_dsleep(self):
        try:
            wake_on_ext0(0)
        except Exception:
            pass
        deepsleep()


def _OnWake(pin):
    global _ui
    _p0.irq(None)
    dev.add_kbl(_ui)
    _ui.fb.full = True
    _ui.Draw()


def _OnWordExit():
    global _ui
    global _shell
    if _shell is not None and _shell.word is not None:
        try:
            _shell.word.Close()
        except Exception as e:
            try:
                import sys
                sys.print_exception(e)
            except Exception:
                pass
        _shell.word = None
    _ResetPaint(_shell)


def _OnTermExit():
    # 退出播放器：先彻底释放解码器/文件/缓冲，再摘掉模态层回到 IDE。
    global _ui
    global _shell
    if _shell is not None and _shell.term is not None:
        try:
            _shell.term.Close()
        except Exception as e:
            try:
                import sys
                sys.print_exception(e)
            except Exception:
                pass
        _shell.term = None
    _ResetPaint(_shell)

def _lsleep():
    global _ui
    global _p0
    if _ui is not None:
        dev.remove_kbl(_ui)
    _p0.irq(_OnWake)
    wake_on_ext0(0)
    lightsleep()



def _OnWLANExit():
    global _ui
    global _shell
    global _wlanm
    _shell.wlan = None
    _wlanm = None
    if _ui is not None:
        _ui.fb.full = True
        _ResetPaint(_shell)
        _ui.Draw()


def _OnWLANR(en):
    global _timer
    if _timer is None:
        return
    if en:
        _timer.init(mode=Timer.PERIODIC, period=1000, callback=_OnWLANMT)
    else:
        _timer.deinit()


def _OnWLANMT(t):
    global _shell
    if _shell is None or _shell.wlan is None:
        return
    _shell.wlan._UpdateState()
    if _shell.wlan.p:
        _shell.wlan.p.OnCChange()


def _OnEditorExit():
    global _ui
    global _shell
    if _ui is not None and _shell is not None:
        _ui.SetChild(_shell)


def _OpenEditor(path=None):
    # 兼容 _boot.py 里的 edit() / os 层调用
    global _shell
    if _shell is None:
        return
    if path:
        _shell.ide.open_file(path)


def _Init():
    global _p0
    global _ui
    global _shell
    global _cs
    global _timer
    global _rtc
    _p0 = Pin(0, Pin.IN)
    _shell = Shell()
    _ui = UI()
    _ui.SetChild(_shell)
    dev.add_kbl(_ui)
    # ---- 恢复上次的主题 / 亮度 / 布局 / 打开的文件，并写启动日志 ----
    try:
        # 开机第一件事就把 SD 目录和日志文件建好，不等任何按键
        adv_store.ensure()
        _st = adv_store.load_state()
        if "theme" in _st:
            _i = int(_st["theme"])
            if 0 <= _i < len(_css):
                _cs = _i
                _shell.ide.SetCS(_css[_cs])
        if "bright" in _st:
            _b = int(_st["bright"])
            if 0 <= _b < len(dev._bld):
                dev._bl = _b
                try:
                    dev._pwm.duty(dev._bld[_b])
                except Exception:
                    pass
        _shell.ide.restore_state()
        adv_store.log("boot", "theme=%d bright=%d" % (_cs, dev._bl))
    except Exception as _e:
        pass
    if _AUTO_DUPTERM:
        try:
            dupterm(_shell.ide.term)
        except Exception:
            pass
    _timer = Timer(1)
    _rtc = RTC()


_quit = False


def _Quit():
    global _quit
    _quit = True


def main():
    """引导页调用：进入 IDE，阻塞到用户按 Ctrl+Q 退出。"""
    global _quit, _ui, _shell, _show
    if _shell is None:
        _Init()
    else:
        # 第二次进入：hide() 曾把 _show 置 False，这里必须恢复，
        # 否则再次 hide() 会直接 return，旧 UI 留在键盘分发列表里
        _show = True
        _ui.SetChild(_shell)
        dev.add_kbl(_ui)
        _ui.fb.full = True
        _ui.Draw()
    _quit = False
    try:
        _shell.ide.msg = "Ctrl+Q 返回引导页"
        _ui.fb.full = True
        _ui.Draw()
    except Exception:
        pass
    try:
        while not _quit:
            time.sleep_ms(20)
            # C 层（nekoheap）判定运行内存超过 2/3：直接收摊，
            # 由 main.c 走 soft_reset → gc_wipe() 把整块堆重新初始化。
            # MP3 播放器已移除：这里的旧 Tick() 调用一并去掉，
            # 否则终端运行时每 20ms 都会踩到不存在的 _shell.mp3 抛 AttributeError。
            if dev.pending():
                raise SystemExit
    finally:
        hide()


def datetime(*args):
    return _rtc.datetime(*args)


def ide():
    return _shell.ide


def hide():
    global _show
    if not _show:
        return
    _ui.SetChild(None)
    dev.remove_kbl(_ui)
    _show = False


def show():
    global _show
    if _show:
        return
    _ui.SetChild(_shell)
    dev.add_kbl(_ui)
    _show = True
    _ui.fb.full = True
    _ui.Draw()
