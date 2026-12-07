# Copyright (C) 2025 Hongyi Chen (BeanPieChen)
# Licensed under the MIT License

import dev
import cjktext
import cjkfont
# ---- International build: Pinyin IME removed -------------------------------
# A no-op stand-in keeps all call sites unchanged while making the UI
# English-only. cn=False routes key events straight through to the editor;
# feed() echoes the raw character, so input is never swallowed by an IME.
class _NoIME:
    cn = False
    buf = ""
    cands = []
    sel = 0

    def composing(self):
        return False

    def reset(self):
        pass

    def toggle(self):
        pass

    def cycle(self, d):
        pass

    def back(self):
        pass

    def pick(self):
        return ""

    def feed(self, ch):
        return ch

    def page(self):
        return (0, [])


IME = _NoIME


# 输入法候选条/拼音串的绘制走 C 内核（一次调用画完整条），没有就退回 Python
# C 绘图内核开关。默认关闭：v3/v3.1 的黑屏与这条未验证的 C 绘制链路有关，
# 关闭后走 v2 已验证可用的纯 Python 逐 token 绘制，保证一定亮屏。
# 确认真机稳定、且字库/屏幕结构匹配后，把这里改成 True 即可恢复 C 加速。
_USE_C_DRAW = False
if _USE_C_DRAW:
    try:
        import nekoedit as _NE
    except Exception:
        _NE = None
else:
    _NE = None
_NE_F = None
_NE_BAD = False

def _ne_ready(f):
    # set_fonts 返回 False 表示字库字段缺失/长度不够（C 侧不会崩，只是画不了）。
    # 这种情况必须退回纯 Python 绘制，否则屏幕只剩一片背景色 —— 看起来就是黑屏。
    global _NE_F, _NE_BAD
    if _NE is None or _NE_BAD:
        return False
    if _NE_F is not f:
        try:
            if not _NE.set_fonts(f, cjktext.CJK):
                _NE_BAD = True
                return False
            _NE_F = f
        except Exception:
            _NE_BAD = True
            return False
    return True

def _u8_back(s, c):
    # MicroPython 的 str 按字节索引：光标 c 是字节偏移，直接 c-1 会切进
    # 一个汉字的中间，留下非法 UTF-8，之后渲染/分词全乱甚至卡死。
    # 这里退回上一个完整字符的起始字节。
    if c <= 0:
        return 0
    c -= 1
    while c > 0:
        try:
            o = ord(s[c])
        except Exception:
            break
        # 0x80-0xBF 是 UTF-8 续字节，继续往前退
        if o < 0x80 or o >= 0xC0:
            break
        c -= 1
    return c

def _u8_fwd(s, c):
    # 前进到下一个完整字符的起始字节
    n = len(s)
    if c >= n:
        return n
    c += 1
    while c < n:
        try:
            o = ord(s[c])
        except Exception:
            break
        if o < 0x80 or o >= 0xC0:
            break
        c += 1
    return c

def _maxw(ls):
    w=0
    for l in ls:
        x=cjktext.width(l)
        if x>w:
            w=x
    return w

def TextH(ls,fh,gap):
    return len(ls)*(fh+gap)-gap

def TextW(ls,fw):
    w=0
    for l in ls:
        if len(l)>w:
            w=len(l)
    return w*fw


def DrawLine(l,f,fh,fw,c,x,py,fb,wx0,wy0,wx1,wy1):
    ll=len(l)
    if ll==0 or py+fh<wy0 or py>wy1:
        return
    x1=x+ll*fw
    if x1<wx0 or x>wx1:
        return
    s=0
    e=ll
    if x<wx0:
        s=int((wx0-x)/fw)
    if x1>wx1:
        e=int((wx1-x)/fw)+1
    if s==0 and e==ll:
        fb.Text(f,l,x,py,c)
    else:
        fb.Text(f,l[s:e],x+s*fw,py,c)

class TE:
    def __init__(self):
        self.ls=[""]
    
    def LN(self):
        return len(self.ls)
    
    def CheckP(self,l,c):
        ls=self.ls
        if l<0 or c<0:
            return 0,0
        if l>=len(ls):
            return len(ls)-1,len(len(ls)-1)
        if c>len(ls[l]):
            c=len(ls[l])
        return l,c
    
    def PopLine(self,l,c):
        ls=self.ls
        if len(ls)==1:
            ls[0]=""
            return 0,0
        else:
            ls.pop(0)
        if l==0:
            return 0,0
        else:
            return l-1,c
    
    def Replace(self,l,c,s):
        if not s:
            return l,c
        ls=self.ls
        head=ls[l][:c]
        tail=ls[l][c+len(s):]
        ls[l]=head+s+tail
        return l,c+len(s)
    
    def Trim(self,l,c):
        ls=self.ls
        ls[l]=ls[l][:c]
    
    def Insert(self,l,c,s):
        if not s:
            return l,c
        ls=self.ls
        nl=[]
        lb=0
        head=ls[l][:c]
        tail=ls[l][c:]
        for i in range(len(s)):
            if s[i]=="\n":
                if lb==0:
                    nl.append(s[0:i])
                else:
                    nl.append(s[lb:i])
                lb=i+1
        nl.append(s[lb:]+tail)
        for i in range(len(nl)):
            if i==0:
                ls[l]=head+nl[i]
            else:
                ls.insert(l+1,nl[i])
        if len(nl)==1:
            return l,c+len(s)
        else:
            return l+len(nl)-1,len(nl[-1])-len(tail)
    
    def LineFeed(self,l,s):
        l+=1
        self.ls.insert(l,"")
        c=0
        return l,c
    
    def Delete(self,lb,cb,le,ce):
        lb,cb=self.CheckP(lb,cb)
        le,ce=self.CheckP(le,ce)
        ls=self.ls
        if lb>le:
            le,lb=lb,le
            ce,cb=cb,ce
        elif lb==le:
            if cb==ce:
                return lb,ce
            elif cb>ce:
                ce,cb=cb,ce
        self.w=-1
        head=""
        i=cb
        while True:
            if lb==le:
                ls[lb]=head+ls[lb][0:i]+ls[lb][ce:]
                return lb,cb
            else:
                ls[lb]=ls[lb][0:i]
                if len(ls[lb])!=0:
                    head=ls[lb]
                ls.pop(lb)
                le=le-1
                i=0
    
    def Clear(self):
        self.ls=[""]
        self.w=-1

    def CLeft(self,l,c):
        l,c=self.CheckP(l,c)
        ls=self.ls
        if c==0:
            if l==0:
                return l,c
            else:
                return l-1,len(ls[l-1])
        else:
            return l,_u8_back(ls[l],c)
    
    def CRight(self,l,c):
        l,c=self.CheckP(l,c)
        ls=self.ls
        if c+1>len(ls[l]):
            if l+1>=len(ls):
                return l,c
            else:
                return l+1,0
        else:
            return l,_u8_fwd(ls[l],c)
    
    def CPos(self,f,l,c):
        fh=f.HEIGHT
        gap=int(fh/4)
        return c*f.WIDTH,l*(fh+gap)
    
    def End(self):
        ls=self.ls
        le=len(ls)-1
        ce=len(ls[le])
        return le,ce
    
    def GetText(self,*args):
        ls=self.ls
        lb=args[0]
        cb=args[1]
        le,ce=self.End()
        if len(args)>=4:
            le=args[2]
            ce=args[3]
        ret=""
        i=cb
        while True:
            if lb==le:
                return ret+ls[le][i:ce]
            else:
                ret+=ls[lb][i:]+"\n"
            lb+=1

    def Draw(self,f,gap,c,x,y,fb,wx0,wy0,wx1,wy1):
        ls=self.ls
        fh=f.HEIGHT
        fw=f.WIDTH
        py=y
        for l in ls:
            cjktext.draw(fb,l,x,py,c)
            py+=fh+gap

class TBox:
    def __init__(self,x,y,w,h,cs,f,bg,t="Text",ah=0,av=0):
        self.en=True
        self.focus=True
        self.ox=0
        self.oy=0
        self.x=x
        self.y=y
        self.w=w
        self.h=h
        self.cs=cs
        self.f=f
        self.fh=f.HEIGHT
        self.gap=int(self.fh/4)
        self.fw=f.WIDTH
        self.bg=bg
        self.t=t
        self.ls=[""]
        self.tw=0
        self.th=0
        self.ah=ah
        self.av=av
        self._UpdateText()
    
    def _UpdateText(self):
        w=self.w
        t=self.t
        ls=[]
        lb=0
        lw=0
        i=0
        l=len(t)
        while i<l:
            ch=t[i]
            if ch=="\n":
                ls.append(t[lb:i])
                lb=i+1
                i=lb
                lw=0
            else:
                cw=16 if ord(ch)>=0x80 else 8
                if lw+cw>w:
                    j=i-1
                    while j>=lb:
                        if t[j]==" " or t[j]=="/":
                            break
                        j-=1
                    if j>=lb:
                        ls.append(t[lb:j+1])
                        lb=j+1
                    else:
                        ls.append(t[lb:i])
                        lb=i+1
                    i=lb
                    lw=0
                else:
                    lw+=cw
                    i+=1
        ls.append(t[lb:i])
        self.ls=ls
        self.tw=_maxw(ls)
        self.th=TextH(self.ls,self.fh,self.gap)

    def SetText(self,s):
        self.t=s
        self._UpdateText()

    def MinW(self):
        return self.tw

    def MinH(self):
        return self.th

    def MaxW(self):
        return None
    
    def MaxH(self):
        return None

    def SetEnable(self,en):
        self.en=en

    def SetFocus(self,focus):
        self.focus=focus

    def SetOffset(self,ox,oy):
        self.ox=ox
        self.oy=oy

    def SetBox(self,x,y,w,h):
        self.x=x
        self.y=y
        self.w=w
        self.h=h
        self._UpdateText()

    def SetCS(self,cs):
        self.cs=cs

    def Draw(self,fb,win):
        wx0=self.x+self.ox
        wy0=self.y+self.oy
        w=self.w
        wx1=wx0+w-1
        h=self.h
        wy1=wy0+h-1
        if wx0>wx1 or wy0>wy1:
            return
        win=win.I(wx0,wy0,wx1,wy1)
        if win is None:
            return
        fb.Window(win.x0,win.y0,win.x1,win.y1)
        f=self.f
        fh=self.fh
        gap=self.gap
        fw=self.fw
        fg,bg=self.cs.EF(self.en,self.focus)
        if self.bg:
            fb.FRect(wx0,wy0,self.w,self.h,bg)
        py=wy0
        if self.av==2:
            py=wy1-self.th
        elif self.av==1:
            py=wy0+round(h/2)-round(self.th/2)
        for l in self.ls:
            lw=cjktext.width(l)
            if self.ah==2:
                lx=wx1-lw
            elif self.ah==1:
                lx=wx0+round((w-lw)/2)
            else:
                lx=wx0
            cjktext.draw(fb,l,lx,py,fg)
            py+=fh+gap

    def OnKBE(self,e,d0,d1):
        return False


class TEdit:
    # 跟随输出：终端往上翻看历史时置 False，新输出不再把视图拽回底部；
    # 回到底部（或按任意编辑键）自动恢复 True。用类属性做默认值，
    # 因为 SHEdit 等子类不调用父类 __init__，不能依赖实例属性
    follow=True

    def __init__(self,x,y,w,h,cs,f,bg,ime=False):
        self.ox=0
        self.oy=0
        self.x=x
        self.y=y
        self.w=w
        self.h=h
        self.cs=cs
        self.f=f
        self.fh=f.HEIGHT
        self.gap=int(self.fh/4)
        self.fw=f.WIDTH
        self.bg=bg
        self.te=TE()
        self.sx=0
        self.sy=0
        self.ctrl=False
        self.l=0
        self.c=0
        self.cx=0
        self.cy=0
        self.rx=0
        self.ry=0
        self.mc=0
        self.tw=_maxw(self.te.ls)
        self.th=TextH(self.te.ls,self.fh,self.gap)
        self.cursor=True
        self.ime=IME() if ime else None
        # 行级差分重绘的状态（None 表示下一帧全量重绘）
        self._dst=None
        self._dsig={}
        self._pbar=False
        self._fn=False
        self._fnu=False
        self.change=False
        self.p=None
    
    def _UpdateOR(self):
        self.tw=_maxw(self.te.ls)
        self.th=TextH(self.te.ls,self.fh,self.gap)
        self.ry=max(self.th+self.gap-self.h,0)
        self.rx=max(self.tw+self.fw-(self.w-(1 if self.ry else 0)),0)
    
    def _SetScroll(self,sx,sy):     
        self.sx=sx if sx<self.rx else self.rx
        self.sx=0 if self.sx<0 else self.sx
        self.sy=sy if sy<self.ry else self.ry
        self.sy=0 if self.sy<0 else self.sy
    
    def _UpdateCP(self,sx,sy):
        cx=cjktext.width(self.te.ls[self.l][:self.c])
        cy=self.l*(self.fh+self.gap)
        self.cx=cx
        self.cy=cy
        # 正文可视宽要扣掉行号区(最少 2 位 = 16px)和滚动条，
        # 用整个控件宽度的话，光标会滑到行号底下被盖住（看起来像布局错乱）
        _vw=self.w-self.fw*2-1
        if _vw<self.fw*2:
            _vw=self.w
        if cx-sx<0:
            sx=cx
        elif cx-sx>=_vw:
            sx=cx-_vw+1
        if self.follow:
            if cy-sy<0:
                sy=cy
            elif cy+self.fh-sy>=self.h:
                sy=cy+self.fh-self.h
        return sx,sy

    def LN(self):
        return self.te.LN()
    
    def PopLine(self):
        self.l,self.c=self.te.PopLine(self.l,self.c)
        self._UpdateOR()
        sx,sy=self._UpdateCP(self.sx,self.sy)
        self._SetScroll(sx,sy)
        self.change=True
    
    def Replace(self,s):
        l=self.l
        c=self.c
        l,c=self.te.Replace(l,c,s)
        if (l,c)!=(self.l,self.c):
            self.mc=c
            self._UpdateOR()
            self.l=l
            self.c=c
            sx,sy=self._UpdateCP(self.sx,self.sy)
            self._SetScroll(sx,sy)
            self.change=True
    
    def Trim(self):
        self.te.Trim(self.l,self.c)
        self.change=True
    
    def Insert(self,s):
        l=self.l
        c=self.c
        l,c=self.te.Insert(l,c,s)
        if (l,c)!=(self.l,self.c):
            self.mc=c
            self._UpdateOR()
            self.l=l
            self.c=c
            sx,sy=self._UpdateCP(self.sx,self.sy)
            self._SetScroll(sx,sy)
            self.change=True
    
    def LineFeed(self):
        self.l,self.c=self.te.LineFeed(self.l,self.c)
        self.mc=self.c
        self._UpdateOR()
        sx,sy=self._UpdateCP(self.sx,self.sy)
        self._SetScroll(sx,sy)
        self.change=True
    
    def Delete(self,lb,cb):
        l=self.l
        c=self.c
        l,c=self.te.Delete(lb,cb,l,c)
        if (l,c)!=(self.l,self.c):
            self.mc=c
            self._UpdateOR()
            self.l=l
            self.c=c
            sx,sy=self._UpdateCP(self.sx,self.sy)
            self._SetScroll(sx,sy)
            self.change=True
    
    def Clear(self):
        self.te.Clear()
        self.l=0
        self.c=0
        self.mc=0
        self._UpdateOR()
        sx,sy=self._UpdateCP(self.sx,self.sy)
        self._SetScroll(sx,sy)
        self.change=True
        
    def Left(self,n):
        if n<=0:
            return
        for _ in range(n):
            self.l,self.c=self.te.CLeft(self.l,self.c)
        self.mc=self.c
        sx,sy=self._UpdateCP(self.sx,self.sy)
        self._SetScroll(sx,sy)

    def Right(self,n):
        if n<=0:
            return
        for _ in range(n):
            self.l,self.c=self.te.CRight(self.l,self.c)
        self.mc=self.c
        sx,sy=self._UpdateCP(self.sx,self.sy)
        self._SetScroll(sx,sy)

    def ToBegin(self):
        self.l=0
        self.c=0
        sx,sy=self._UpdateCP(self.sx,self.sy)
        self._SetScroll(sx,sy)

    def ToLB(self):
        self.c=0
        self.mc=self.c
        sx,sy=self._UpdateCP(self.sx,self.sy)
        self._SetScroll(sx,sy)
    
    def ToEnd(self):
        self.l,self.c=self.te.End()
        self.mc=self.c
        sx,sy=self._UpdateCP(self.sx,self.sy)
        self._SetScroll(sx,sy)
    
    def GetText(self,*args):
        return self.te.GetText(*args)
    
    def ShowCursor(self,show):
        self.cursor=show

    def MinW(self):
        return self.fw
    
    def MinH(self):
        return self.fh+self.gap

    def MaxW(self):
        return None
    
    def MaxH(self):
        return None

    def SetOffset(self,ox,oy):
        self.ox=ox
        self.oy=oy

    def SetBox(self,x,y,w,h):
        self.x=x
        self.y=y
        if (w,h)!=(self,w,self.h):
            sxp=self.sx/self.rx if self.rx>0 else 0
            syp=self.sy/self.ry if self.ry>0 else 0
            self.w=w
            self.h=h
            self._UpdateOR()
            self._SetScroll(int(sxp*self.rx),int(syp*self.ry))

    def SetCS(self,cs):
        self.cs=cs

    def Draw(self,fb,win):
        wx0=self.x+self.ox
        wx1=wx0+self.w-1
        wy0=self.y+self.oy
        wy1=wy0+self.h-1
        win=win.I(wx0,wy0,wx1,wy1)
        if win is None:
            return
        fb.Window(win.x0,win.y0,win.x1,win.y1)
        # 行级差分：滚动/尺寸/行数不变时，只重绘内容或光标真正变化过的行，
        # 避免每个按键都把整块文本重画一遍（这是打字卡顿的主要原因）
        _st=(self.sy,self.sx,len(self.te.ls),self.w,self.h)
        full=_st!=self._dst
        if full:
            self._dst=_st
            self._dsig.clear()
            if self.bg:
                fb.FRect(wx0,wy0,self.w,self.h,self.cs.bg_en)
        _yy=wy0-self.sy
        _i=0
        _rh=self.fh+self.gap
        for _l in self.te.ls:
            _cur=self.cursor and _i==self.l
            if _cur and self.ime is not None:
                _sig=(_l,_cur,self.cx,self.ime.buf)
            else:
                _sig=(_l,_cur,self.cx if _cur else -1)
            if not full and self._dsig.get(_i)==_sig:
                _yy+=_rh
                _i+=1
                continue
            if _yy+self.fh>wy0 and _yy<=wy1:
                if self.bg:
                    fb.FRect(wx0,_yy,self.w,_rh,self.cs.bg_en)
                cjktext.draw(fb,_l,wx0-self.sx,_yy,self.cs.fg_en)
                self._dsig[_i]=_sig
            else:
                # 屏外的行没画到缓冲上，绝不能记签名，
                # 否则滚回来时被误判"没变"直接跳过 → 那一行缺一块
                if _i in self._dsig:
                    del self._dsig[_i]
            _yy+=_rh
            _i+=1
        if self.ry:
            fb.VLine(wx1,wy0,self.h,self.cs.bg_en)
            sb_h=max(round(self.h*self.h/(self.ry+self.h)),1)
            sb_o=round(self.sy/self.ry*(self.h-sb_h))
            fb.VLine(wx1,wy0+sb_o,sb_h,self.cs.fg_en)
        if self.cursor:
            fb.VLine(wx0+self.cx-self.sx,wy0+self.cy-self.sy,self.fh,self.cs.fg_en)
        if self.ime is not None and self.ime.cn:
            self.DrawIMEBar(fb,wx0,wy0,wx1,wy1)

    def DrawIMEBar(self,fb,wx0,wy0,wx1,wy1):
        ime=self.ime
        # C 内核：拼音串 + 候选条一次画完（含高亮反色和页码）
        if _ne_ready(self.f):
            try:
                if ime.buf or ime.cands:
                    _NE.imebar(fb, wx0, wy0, self.w, self.h,
                               ime.buf if ime.buf else "",
                               wx0+self.cx-self.sx, wy0+self.cy-self.sy,
                               ime.cands if ime.cands else [],
                               ime.sel, self.cs.bg_en, self.cs.fg_en)
                    self._pbar=bool(ime.cands)
                elif self._pbar:
                    fb.FRect(wx0,wy1-16,self.w,16,self.cs.bg_en)
                    self._pbar=False
                if self.h>=64 and not ime.buf and not ime.cands:
                    fb.FRect(wx1-15,wy1-16,16,16,self.cs.bg_en)
                    cjktext.draw(fb,"EN",wx1-15,wy1-16,self.cs.fg_en)
                return
            except Exception:
                pass
        # 拼音串跟随光标
        bx=wx0+self.cx-self.sx
        by=wy0+self.cy-self.sy
        if self.ime.buf:
            fb.FRect(bx,by,len(self.ime.buf)*self.fw,self.fh,self.cs.bg_en)
            cjktext.draw(fb,self.ime.buf,bx,by,self.cs.fg_en,self.cs.bg_en)
        if self.ime.cands:
            # 候选条：每页 7 条，Tab 滚动高亮（反色），右侧显示页码
            fb.FRect(wx0,wy1-16,self.w,16,self.cs.bg_en)
            _n=len(self.ime.cands)
            _pg=(_n+4)//5
            _cur_page=self.ime.sel//5+1
            s0,win=self.ime.page()
            x=wx0+1
            limit=wx1-2 if _pg<=1 else wx1-28
            for _i in range(len(win)):
                lb=win[_i]
                w=cjktext.width(lb)+4
                if x+w>limit:
                    break
                if s0+_i==self.ime.sel:
                    fb.FRect(x-1,wy1-16,w,16,self.cs.fg_en)
                    cjktext.draw(fb,lb,x,wy1-16,self.cs.bg_en,self.cs.fg_en)
                else:
                    cjktext.draw(fb,lb,x,wy1-16,self.cs.fg_en)
                x+=w
            if _pg>1:
                _s="%d/%d"%(_cur_page,_pg)
                cjktext.draw(fb,_s,wx1-len(_s)*8-1,wy1-16,self.cs.fg_en)
            self._pbar=True
        else:
            if self._pbar:
                fb.FRect(wx0,wy1-16,self.w,16,self.cs.bg_en)
                self._pbar=False
            if self.h>=64 and not self.ime.buf:
                fb.FRect(wx1-15,wy1-16,16,16,self.cs.bg_en)
                cjktext.draw(fb,"EN",wx1-15,wy1-16,self.cs.fg_en)

    def OnKBE(self,e,d0,d1):
        te=self.te
        l=self.l
        c=self.c
        tdirty=False
        sx=self.sx
        sy=self.sy
        if self.ime is not None:
            if e==dev.KBE_DOWN:
                if d0==dev.KSC_FN:
                    self._fn=True
                    self._fnu=False
                elif self._fn:
                    self._fnu=True
            elif e==dev.KBE_UP and d0==dev.KSC_FN:
                if not self._fnu:
                    self.ime.toggle()
                    tdirty=True
                    self.change=True
                self._fn=False
        if e==dev.KBE_DOWN:
            if d1==dev.KV_ESC and self.ime is not None and self.ime.composing():
                self.ime.reset()
                return True
            if d1==dev.KSC_TAB and self.ime is not None and self.ime.composing():
                # Tab 滚动候选高亮，不插入缩进
                self.ime.cycle(1)
                return True
            if d1==dev.KSC_CTRL:
                self.ctrl=True
            elif d1==dev.KSC_TAB:
                i=4-c%4
                l,c=te.Insert(l,c," "*i)
                self.mc=c
                tdirty=True
                self.change=True
            elif d1==dev.KSC_BS:
                if self.ime is not None and self.ime.composing():
                    self.ime.back()
                    tdirty=True
                else:
                    lb,cb=te.CLeft(l,c)
                    if (l,c)!=(lb,cb):
                        self.change=True
                    l,c=te.Delete(lb,cb,l,c)
                    self.mc=c
                    tdirty=True
            elif d1==dev.KSC_ENTER:
                if self.ime is not None and self.ime.composing():
                    txt=self.ime.pick()
                    if txt is None:
                        return False
                    l,c=te.Insert(l,c,txt)
                else:
                    l,c=te.Insert(l,c,"\n")
                self.mc=c
                tdirty=True
                self.change=True
            elif d1==dev.KV_DEL:
                le,ce=te.CRight(l,c)
                if (l,c)!=(le,ce):
                    self.change=True
                l,c=te.Delete(l,c,le,ce)
                self.mc=c
                tdirty=True
            elif d1==dev.KV_UP:
                if self.ctrl:
                    # Ctrl+方向键拖动视图，光标不动
                    sy-=self.fh+self.gap
                elif l>0:
                    l=l-1
                    c=min(self.mc,len(te.ls[l]))
                    tdirty=True
            elif d1==dev.KV_DOWN:
                if self.ctrl:
                    sy+=self.fh+self.gap
                elif l+1<len(te.ls):
                    l=l+1
                    c=min(self.mc,len(te.ls[l]))
                    tdirty=True
            elif d1==dev.KV_LEFT:
                if self.ctrl:
                    sx-=self.fw
                else:
                    l,c=te.CLeft(l,c)
                    self.mc=c
                    tdirty=True
            elif d1==dev.KV_RIGHT:
                if self.ctrl:
                    sx+=self.fw
                else:
                    l,c=te.CRight(l,c)
                    self.mc=c
                    tdirty=True
            elif self.ctrl:
                # 没按 Fn 时的物理方向键（; , . /）也能拖动视图
                if d1==dev.KSC_SEMI:
                    sy-=self.fh+self.gap
                elif d1==dev.KSC_FS:
                    sy+=self.fh+self.gap
                elif d1==dev.KSC_COMMA:
                    sx-=self.fw
                elif d1==dev.KSC_SLASH:
                    sx+=self.fw
        elif e==dev.KBE_UP:
            if d0==dev.KSC_CTRL:
                self.ctrl=False
        elif e==dev.KBE_INPUT:
            if not self.ctrl:
                if self.ime is not None and self.ime.cn:
                    for _ch in self.ime.feed(chr(d0)):
                        l,c=te.Insert(l,c,_ch)
                else:
                    l,c=te.Insert(l,c,chr(d0))
                self.mc=c
                tdirty=True
                self.change=True
        if tdirty or (sx,sy)!=(self.sx,self.sy):
            if tdirty:
                self.l=l
                self.c=c
                self._UpdateOR()
                sx,sy=self._UpdateCP(sx,sy)
            self._SetScroll(sx,sy)
            return True
        return False

class TLEdit:
    def __init__(self,x,y,w,h,m,cs,f,ime=True):
        self.en=True
        self.focus=True
        self.grab=False
        self.x=x
        self.y=y
        self.w=w
        self.h=h
        self.m=m
        self.ox=0
        self.oy=0
        self.cs=cs
        self.te=TEdit(x+m,y+m,w-2*m,y-2*m,cs,f,False,ime)
        self.te.ShowCursor(False)
    
    def GetText(self):
        return self.te.GetText(0,0)

    def SetText(self,t):
        self.te.Clear()
        self.te.Insert(t)

    def Clear(self):
        self.te.Clear()

    def MinW(self):
        return self.te.MinW()+2*self.m+2
    
    def MinH(self):
        return self.te.MinH()+2*self.m+2

    def MaxW(self):
        return self.MinW()
    
    def MaxH(self):
        return self.MinH()
    
    def SetEnable(self,en):
        self.en=en

    def SetFocus(self,focus):
        self.focus=focus
    
    def SetBox(self,x,y,w,h):
        self.x=x
        self.y=y
        self.w=w
        self.h=h
        self.te.SetBox(x+self.m+1,y+self.m+1,w-2*(self.m+1),h-2*(self.m+1))
    
    def SetCS(self,cs):
        self.cs=cs
        self.te.SetCS(cs)

    def SetOffset(self,ox,oy):
        self.ox=ox
        self.oy=oy
        self.te.SetOffset(ox,oy)
    
    def SetMargin(self,m):
        self.m=m
        self.te.SetBox(self.x+m+1,self.y+m+1,self.w-2*(m+1),self.h-2*(m+1))
    
    def Draw(self,fb,win):
        wx0=self.x+self.ox
        wx1=wx0+self.w-1
        wy0=self.y+self.oy
        wy1=wy0+self.h-1
        win=win.I(wx0,wy0,wx1,wy1)
        if win is None:
            return
        fb.Window(win.x0,win.y0,win.x1,win.y1)
        if self.focus:
            fb.Rect(wx0,wy0,self.w,self.h,self.cs.fg_en)
        self.te.Draw(fb,win)
    
    def OnKBE(self,e,d0,d1):
        if self.focus:
            if self.grab:
                if e==dev.KBE_DOWN and d1==dev.KSC_ENTER:
                    self.grab=False
                    self.te.ShowCursor(False)
                    return True
            else:
                if e==dev.KBE_DOWN and d1==dev.KSC_ENTER:
                    self.grab=True
                    self.te.ShowCursor(True)
                    return True
        if not self.grab:
            return False
        if e==dev.KBE_DOWN and d1==dev.KSC_ENTER:
            return False
        return self.te.OnKBE(e,d0,d1)