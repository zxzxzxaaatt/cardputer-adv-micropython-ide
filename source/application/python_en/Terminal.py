# Copyright (C) 2025 Hongyi Chen (BeanPieChen)
# Licensed under the MIT License

import dev
import io
import os
from Text import TEdit
from micropython import schedule

DK=[dev.KV_UP,dev.KV_DOWN,dev.KV_LEFT,dev.KV_RIGHT]

EOL=b'\r\n'
ESC_UP=b'\x1B[A'
ESC_DOWN=b'\x1B[B'
ESC_RIGHT=b'\x1B[C'
ESC_LEFT=b'\x1B[D'
ESC_TRIM=b'\x1B[K'

MAXL=const(50)

RN=hasattr(os, "dupterm_notify")

def TRInfo(a):
    os.dupterm_notify(None)

def U8(ch):
    o=ord(ch)
    if o<0x80:
        return (o,)
    if o<0x800:
        return (0xC0|(o>>6),0x80|(o&0x3F))
    if o<0x10000:
        return (0xE0|(o>>12),0x80|((o>>6)&0x3F),0x80|(o&0x3F))
    return (0xF0|(o>>18),0x80|((o>>12)&0x3F),0x80|((o>>6)&0x3F),0x80|(o&0x3F))

class Terminal(io.IOBase):
    def __init__(self,x,y,w,h,cs,f,bg):
        self.t=TEdit(x,y,w,h,cs,f,bg,True)
        self.ime=self.t.ime
        self.ub=b""
        self.uneed=0
        self.t.p=self
        self.ctrl=False
        self.p=None
        self.q=[]
        self.esc=0
        self.esc_arg=0
        self._fn=False
        self._fnu=False
        
    def readinto(self,buf):
        if not self.q:
            return None
        l=min(len(buf),len(self.q))
        for i in range(l):
            buf[i]=self.q.pop(0)
        return l

    def _Notify(self):
        if RN:
            schedule(TRInfo,None)

    def _Redraw(self):
        if self.p:
            self.p.OnCChange()

    def _Send(self,ch):
        q=self.q
        for b in U8(ch):
            q.append(b)

    def _Commit(self,s):
        for c in s:
            self._Send(c)
        self.ime.reset()
        self._Notify()
        self._Redraw()

    def Composing(self):
        return self.ime.cn and self.ime.composing()
    
    def write(self,buf):
        l=len(buf)
        dirty=False
        for c in buf:
            if self.esc==0:
                if c==27:
                    self.esc=1
                    self.esc_arg=0
                    self.ub=b""
                elif c==EOL[0]:
                    self.t.ToLB()
                    dirty=True
                elif c==EOL[1]:
                    self.t.LineFeed()
                    if self.t.LN()>MAXL:
                        self.t.PopLine()
                    dirty=True
                elif c==8:
                    self.t.OnKBE(dev.KBE_DOWN,None,dev.KV_LEFT)
                    dirty=True
                elif c>=0x80:
                    if self.ub and (c&0xC0)!=0x80:
                        # broken sequence, start over
                        self.ub=b""
                        self.uneed=0
                    self.ub+=bytes([c])
                    if len(self.ub)==1:
                        if c>=0xF0:
                            self.uneed=4
                        elif c>=0xE0:
                            self.uneed=3
                        elif c>=0xC0:
                            self.uneed=2
                        else:
                            self.uneed=1
                    if len(self.ub)>=self.uneed:
                        try:
                            self.t.Replace(self.ub.decode())
                        except:
                            # 字节序列不完整/损坏：画一个占位符而不是静默丢字
                            self.t.Replace("?")
                        self.ub=b""
                        self.uneed=0
                    dirty=True
                else:
                    self.t.Replace(chr(c))
                    dirty=True
            elif self.esc==1:
                if c==91:
                    self.esc=2
                elif c==79:
                    self.esc=3
                else:
                    self.esc=0
            elif self.esc==2:
                if c>=48 and c<=57:
                    self.esc_arg=self.esc_arg*10+c-48
                else:
                    n=self.esc_arg if self.esc_arg else 1
                    self.esc=0
                    self.esc_arg=0
                    if c==75:
                        self.t.Trim()
                        dirty=True
                    elif c==68:
                        self.t.Left(n)
                        dirty=True
                    elif c==67:
                        self.t.Right(n)
                        dirty=True
            else:
                self.esc=0
        if dirty:
            self._Redraw()
        return l
    
    def MinW(self):
        return self.t.MinW()

    def MaxW(self):
        return self.t.MaxW()
    
    def MaxH(self):
        return self.t.MaxH()

    def SetBox(self,x,y,w,h):
        self.t.SetBox(x,y,w,h)
    
    def SetCS(self,cs):
        self.t.SetCS(cs)

    def SetOffset(self,ox,oy):
        self.t.SetOffset(ox,oy)

    def Draw(self,fb,win):
        self.t.Draw(fb,win)
    
    def OnKBE(self,e,d0,d1):
        t=self.t
        ime=self.ime
        # 用户开始打字 = 回到输出末尾，恢复自动跟随
        if e==dev.KBE_INPUT or e==dev.KBE_DOWN:
            t.follow=True
        if e==dev.KBE_DOWN:
            if d0==dev.KSC_FN:
                self._fn=True
                self._fnu=False
                return True
            if self._fn:
                self._fnu=True
        elif e==dev.KBE_UP:
            if d0==dev.KSC_FN:
                if not self._fnu:
                    ime.toggle()
                    self._Redraw()
                self._fn=False
                self._fnu=False
                return True
        if e==dev.KBE_DOWN:
            if d1==dev.KSC_CTRL:
                self.ctrl=True
                return False
            if ime.cn:
                if d1==dev.KV_ESC:
                    if ime.composing():
                        ime.reset()
                        self._Redraw()
                        return True
                elif d1==dev.KSC_BS:
                    if ime.composing():
                        ime.back()
                        self._Redraw()
                        return True
                elif d1==dev.KSC_TAB:
                    if ime.composing():
                        ime.cycle(1)
                        self._Redraw()
                        return True
                elif d1==dev.KSC_ENTER:
                    if ime.composing():
                        _t=ime.pick()
                        if _t is not None:
                            self._Commit(_t)
                        return True
            if d1==dev.KSC_ENTER:
                for c in EOL:
                    self.q.append(c)
            elif d1==dev.KSC_TAB:
                self.q.append(9)
            elif d1==dev.KV_UP:
               for c in ESC_UP:
                   self.q.append(c)
            elif d1==dev.KV_DOWN:
                for c in ESC_DOWN:
                   self.q.append(c)
            elif d1==dev.KV_LEFT:
                for c in ESC_LEFT:
                   self.q.append(c)
            elif d1==dev.KV_RIGHT:
                for c in ESC_RIGHT:
                   self.q.append(c)
            elif d1==dev.KSC_BS:
                self.q.append(8)
            else:
                if self.ctrl:
                    # 标准 readline 控制字符交给 REPL：行首/前移/中断/软件复位/
                    # 行尾/删到行尾/清屏/清空当前行/删一个词
                    if d1==dev.KSC_A:
                        self.q.append(1)
                    elif d1==dev.KSC_B:
                        self.q.append(2)
                    elif d1==dev.KSC_C:
                        self.q.append(3)
                    elif d1==dev.KSC_D:
                        self.q.append(4)
                    elif d1==dev.KSC_E:
                        self.q.append(5)
                    elif d1==dev.KSC_K:
                        self.q.append(11)
                    elif d1==dev.KSC_L:
                        self.q.append(12)
                    elif d1==dev.KSC_U:
                        self.q.append(21)
                    elif d1==dev.KSC_W:
                        self.q.append(23)
                    else:
                        return t.OnKBE(e,d0,d1)
            if RN:
                schedule(TRInfo,None)
            return False
        elif e==dev.KBE_UP:
            if d0==dev.KSC_CTRL:
                self.ctrl=False
            return t.OnKBE(e,d0,d1)
        else:
            if self.ctrl:
                return False
            if ime.cn:
                ch=chr(d0)
                if 65<=d0<=90:
                    ch=chr(d0+32)
                out=ime.feed(ch)
                if out:
                    for o in out:
                        for b in U8(o):
                            self.q.append(b)
                    self._Notify()
                self._Redraw()
                return True
            self.q.append(d0)
            if RN:
                schedule(TRInfo,None)
            return False
