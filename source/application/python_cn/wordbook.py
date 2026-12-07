# Copyright (C) 2025 Hongyi Chen (BeanPieChen)
# Licensed under the MIT License
#
# 英语单词（命令面板入口，懒加载）。
#
# 两个入口：
#   1) 背单词：卡片式翻看，Enter 显示/隐藏释义，← → 换词，↑ ↓ 翻释义页；
#   2) 查单词：输入英文按字母查（前缀优先），或按中文释义查（Fn 切中文，
#      拼音候选 1-9 选词、Tab 翻页），Enter 打开选中的单词卡片。
#
# 词库：进入模块先弹出路径输入框，按 Enter 后才读取指定的 txt。
# 默认读取 SD 卡根目录 word 文件夹（/sd/word），里面可放多个 txt 词库；
# 也可以只输 words02，会自动补成 /sd/word/words02.txt。
# 每行一个词，英文在前、中文在后，支持这些写法：
#     apple 苹果
#     abandon vt. 放弃；抛弃 / n. 放任；狂热
#     apple,苹果
#     apple\t苹果
#     apple | 苹果 / apple = 苹果 / apple：苹果
# 英文和中文之间可以带词性（n./v./vt./vi./adj./adv. 等），会原样显示在释义前；
# 多个词性用 " / " 分隔。空行、# 或 ; 开头的注释行会被跳过；英文短语可以带空格
# （按第一个汉字的位置切开，所以 "give up 放弃" 也能正确解析）。
# 单个文件限制 200 词，超过会提示并拒绝加载，防止误选整份大词表把内存撑爆。

import os
import dev

W = dev.DP_WIDTH
H = dev.DP_HEIGHT

BARH = 18
ROW = 17
FOOT = 15

MAX_WORDS = 200
MAX_ROWS = 6
_LAST_PATH = "/sd/word"

_PUNC = "，,。；;：:、！!？?（）()《》<>“”‘’\"'·…—～"
_FILES = ("words.txt", "word.txt", "单词.txt", "词汇.txt", "wordlist.txt",
          "english.txt", "English.txt", "dict.txt", "单词表.txt", "生词本.txt")


def _t(fb, s, x, y, fg, bg=None):
    try:
        import cjktext
        cjktext.draw(fb, s, x, y, fg, bg)
    except Exception:
        try:
            fb.text(s, x, y, fg)
        except Exception:
            pass


def _clip(s, mw):
    w = 0
    o = ""
    for ch in s:
        cw = 16 if ord(ch) >= 0x80 else 8
        if w + cw > mw:
            break
        w += cw
        o += ch
    return o


def _del_last(s):
    # MicroPython 的 str 按字节切片，直接 s[:-1] 会把一个汉字砍成半个
    i = len(s) - 1
    if i < 0:
        return s
    while i > 0 and (ord(s[i]) & 0xC0) == 0x80:
        i -= 1
    return s[:i]


def _wrap(s, mw, maxl=3):
    out = []
    cur = ""
    w = 0
    for ch in s:
        cw = 16 if ord(ch) >= 0x80 else 8
        if w + cw > mw and cur:
            out.append(cur)
            if len(out) >= maxl:
                return out
            cur = ""
            w = 0
        cur += ch
        w += cw
    if cur:
        out.append(cur)
    return out


def _big(fb, s, x, y, fg, sc=2):
    # 8x16 点阵按 sc 倍放大；逐行按连续 1 的区间画横条，比逐像素快很多
    try:
        import t5200c_8x16 as fnt
    except Exception:
        _t(fb, s, x, y, fg)
        return
    fw = 8
    fh = 16
    data = fnt.FONT
    first = fnt.FIRST
    last = fnt.LAST
    for ch in s:
        o = ord(ch)
        if o < first or o > last:
            o = ord("?")
        idx = (o - first) * fh
        for r in range(fh):
            b = data[idx + r]
            c = 0
            while c < fw:
                if b & (0x80 >> c):
                    st = c
                    while c < fw and (b & (0x80 >> c)):
                        c += 1
                    try:
                        fb.FRect(x + st * sc, y + r * sc, (c - st) * sc, sc, fg)
                    except Exception:
                        pass
                else:
                    c += 1
        x += fw * sc


def _is_word(ch):
    return ("a" <= ch <= "z") or ("A" <= ch <= "Z") or ch in "'-."


_POS = ("n", "v", "vt", "vi", "adj", "adv", "prep", "conj", "pron",
        "num", "art", "int", "phr", "pl", "aux", "abbr")


def _take_pos(en):
    # 把词尾的词性标记取出来并保留到释义里：
    # "abandon vt." -> ("abandon", "vt.")；"give up" -> ("give up", "")
    ps = en.split()
    pos = ""
    while len(ps) > 1 and ps[-1].lower().strip(".") in _POS:
        pos = ps.pop()
    return " ".join(ps), pos


def _parse(line):
    line = line.strip().strip("\ufeff")
    if not line or line[0] in "#;":
        return None
    # 1) 第一个汉字处切开（全角标点不算，跳过）
    cut = -1
    for i, ch in enumerate(line):
        if ord(ch) >= 0x2E80 and ch not in _PUNC:
            cut = i
            break
    if cut > 0:
        # 释义里常见的 (使)联合、（计）账户 这类括号要跟着中文走，
        # 不能留在英文词头里，否则词性标记会认不出来
        while cut > 0 and line[cut - 1] in "(（":
            cut -= 1
        en = line[:cut].strip(" \t,，;；:：-=|/")
        zh = line[cut:].strip().strip(" \t，,。；;：:、！!？?|/-")
    else:
        en = ""
        zh = ""
        for sep in ("\t", "|", "=", "，", ",", "：", ":"):
            if sep in line:
                a, b = line.split(sep, 1)
                en = a.strip()
                zh = b.strip()
                break
        if not en:
            sp = -1
            for i, ch in enumerate(line):
                if ch == " ":
                    sp = i
            if sp > 0:
                en = line[:sp].strip()
                zh = line[sp:].strip()
    if not en or not zh:
        return None
    ok = False
    for ch in en:
        if "a" <= ch.lower() <= "z":
            ok = True
            break
    if not ok:
        return None
    en, pos = _take_pos(en)
    if pos:
        zh = pos + " " + zh
    return (en, zh)


class WordBook:
    def __init__(self, host, cs, f, on_exit, ui):
        self.host = host
        self.cs = cs
        self.f = f
        self.on_exit = on_exit
        self.ui = ui
        self.alive = True
        # 0 菜单 / 1 背单词 / 2 查单词 / 3 输入词表路径
        self.mode = 3
        self.sel = 0
        self.i = 0             # 背单词当前序号
        self.back = 0          # 从查词进入卡片时，Esc 回查词
        self.rev = False       # 是否已显示释义
        self.mpg = 0           # 释义分页（多义词可能不止一屏）
        self.q = ""            # 查词输入
        self.res = []          # 查词结果（词条下标）
        self.rsel = 0
        self.rtop = 0
        # 词库不存成 (英文,中文) 元组列表：1000 条元组要 150KB+ 堆，
        # 会把内部 RAM 挤爆。这里只存所选文件原始字节 + 行首偏移。
        self.data = b""
        self.starts = []
        self.n = 0
        self.path = None
        self.err = None
        self.books = []        # 当前文件夹里的 txt 词库列表
        self.bidx = 0          # 当前词库在 books 里的下标
        self.book_dir = None   # 词库所在文件夹（/sd/word）
        self._auto_pref = None # 自动换库只按查询词前两个字符试一次
        self.dpath = _LAST_PATH
        self.dcur = len(self.dpath)
        self.ime = None
        self._imno = False
        self._fn = False
        self._fnu = False
        # 不在构造时读词库：先弹窗让用户确认/输入路径，确认后才读，
        # 避免一进入就把大文件塞进本就很紧的内部 RAM。

    def _ime(self):
        # 拼音输入法（pydata 很大）等第一次按 Fn 才加载，省内存
        if self.ime is not None:
            return self.ime
        if self._imno:
            return None
        try:
            import ime
            self.ime = ime.IME()
        except Exception:
            self._imno = True
            self.ime = None
        return self.ime

    # ---------------- 词库 ----------------
    def _load_path(self):
        global _LAST_PATH
        p = self.dpath.strip()
        if p.endswith("/"):
            p = p[:-1]
        if not p:
            self.err = "请输入词表路径或文件夹"
            return False
        if not p.startswith("/"):
            if p.startswith("sd/"):
                p = "/" + p
            else:
                p = "/sd/" + p
        self.err = None
        self.data = b""
        self.starts = []
        self.n = 0
        self.path = None
        try:
            import gc
            gc.collect()
        except Exception:
            pass
        # 允许直接给文件夹：优先读里面的 words01.txt / words.txt，否则读第一个 txt。
        # 也允许省略 .txt 后缀，例如 words01 会补成 words01.txt。
        cands = []
        is_dir = False
        listing = []
        if p.lower().endswith(".txt"):
            cands.append(p)
        else:
            names = None
            try:
                names = os.listdir(p)
            except Exception:
                names = None
            if names is not None:
                is_dir = True
                try:
                    names = sorted(names)
                except Exception:
                    pass
                listing = names
                for want in ("words01.txt", "words.txt"):
                    if want in names:
                        cands.append(p + "/" + want)
                for n in names:
                    low = n.lower()
                    if low.endswith(".txt"):
                        c = p + "/" + n
                        if c not in cands:
                            cands.append(c)
            if not cands:
                cands.append(p + ".txt")
        fp = None
        real = None
        for c in cands:
            try:
                fp = open(c, "rb")
                real = c
                break
            except Exception:
                continue
        if fp is None:
            self.err = "打不开 " + p
            return False
        # 逐行读：100 词一份，避免整份读进内存再拆行。
        chunks = []
        starts = [0]
        cnt = 0
        got = 0
        lines = 0
        bad = None
        too_many = False
        try:
            while True:
                try:
                    raw = fp.readline()
                except Exception:
                    bad = "读文件失败"
                    break
                if not raw:
                    break
                got += len(raw)
                if got > 48 * 1024:
                    bad = "文件太大，请用拆分后的词表"
                    break
                raw = raw.rstrip(b"\r\n")
                if len(raw) > 400:
                    continue
                lines += 1
                if lines % 128 == 0:
                    try:
                        import time
                        time.sleep_ms(0)
                    except Exception:
                        pass
                try:
                    pr = _parse(raw.decode("utf-8"))
                except Exception:
                    continue
                if pr is None:
                    continue
                if cnt >= MAX_WORDS:
                    too_many = True
                    break
                chunks.append(raw)
                cnt += 1
        finally:
            try:
                fp.close()
            except Exception:
                pass
        if bad:
            self.err = bad
            return False
        if too_many:
            self.err = "超过 %d 词，请用拆分文件" % MAX_WORDS
            return False
        if cnt == 0:
            self.err = "没有可用词条（每行: 英文 空格 中文）"
            return False
        self.data = b"\n".join(chunks)
        pos = 0
        for ln in chunks:
            pos += len(ln) + 1
            starts.append(pos)
        self.starts = starts
        self.n = cnt
        self.path = real
        self.err = None
        # 记录同一文件夹里的全部 txt，按文件名排序（words01..words10）。
        # 查词时当前库没有就自动切下一本，Opt 键也能手动切。
        if is_dir:
            bp = []
            for n in listing:
                try:
                    if n.lower().endswith(".txt"):
                        c = p + "/" + n
                        if c not in bp:
                            bp.append(c)
                except Exception:
                    pass
            bp.sort()
            if real not in bp:
                bp.insert(0, real)
            self.books = bp
            self.book_dir = p
            try:
                self.bidx = bp.index(real)
            except Exception:
                self.bidx = 0
            _LAST_PATH = p
        else:
            self.books = [real]
            self.bidx = 0
            self.book_dir = p
            _LAST_PATH = real
        self.mode = 0
        self.sel = 0
        self._auto_pref = None
        return True

    def _get(self, i):
        if i < 0 or i >= self.n:
            return ("", "")
        a = self.starts[i]
        if i + 1 >= self.n:
            b = len(self.data)
        else:
            b = self.starts[i + 1] - 1
        try:
            r = _parse(self.data[a:b].decode("utf-8"))
        except Exception:
            r = None
        if r is None:
            return ("?", "")
        return r

    def _load_book(self, idx, keep=2):
        """切到同一文件夹里的第 idx 本词库，保留当前查询词。"""
        global _LAST_PATH
        if idx < 0 or idx >= len(self.books):
            return False
        books = self.books
        book_dir = self.book_dir
        q = self.q
        old_mode = self.mode
        old_path = self.dpath
        old_sel = self.sel
        self.dpath = books[idx]
        ok = self._load_path()
        # _load_path 是按“单个文件”加载的，会把 books 重置成一本，要还原
        self.books = books
        self.book_dir = book_dir
        if not ok:
            self.mode = old_mode
            self.dpath = old_path
            self.sel = old_sel
            return False
        self.bidx = idx
        self.q = q
        self.mode = keep
        self._search(auto=False)
        if book_dir:
            _LAST_PATH = book_dir
        return True

    def _cycle_book(self):
        n = len(self.books)
        if n < 2:
            self.err = "这个文件夹只有一个词库"
            return False
        return self._load_book((self.bidx + 1) % n, 2)

    def _next_book_match(self):
        """依次试同文件夹其它词库，找到有结果的库就留下；都没有则回原库。"""
        n = len(self.books)
        if n < 2:
            return False
        start = self.bidx
        for k in range(1, n):
            idx = (start + k) % n
            if self._load_book(idx, 2) and self.res:
                return True
        self._load_book(start, 2)
        return False

    def _txts(self):
        r = []
        try:
            names = os.listdir("/sd")
        except Exception:
            return r
        for n in names:
            low = n.lower()
            if low.endswith(".txt"):
                r.append(n)
        return r

    def _find(self):
        names = self._txts()
        for c in _FILES:
            if c in names:
                return "/sd/" + c
        # 退一步：挑一个前 40 行里像词表最多的 txt
        best = None
        best_score = 0
        for n in names:
            score = 0
            try:
                fp = open("/sd/" + n, "r")
            except Exception:
                continue
            try:
                for k in range(40):
                    ln = fp.readline()
                    if not ln:
                        break
                    if _parse(ln):
                        score += 1
            except Exception:
                pass
            finally:
                try:
                    fp.close()
                except Exception:
                    pass
            if score > best_score:
                best_score = score
                best = n
        if best is not None and best_score >= 8:
            return "/sd/" + best
        return None

    # ---------------- 查词 ----------------
    def _search(self, auto=True):
        self.res = []
        self.rsel = 0
        self.rtop = 0
        q = self.q
        if not q or self.n == 0:
            return
        ql = q.lower().encode()
        qb = q.encode()
        pre = []
        sub = []
        zh = []
        data = self.data
        starts = self.starts
        n = self.n
        for i in range(n):
            a = starts[i]
            if i + 1 >= n:
                b = len(data)
            else:
                b = starts[i + 1] - 1
            raw = bytes(data[a:b])
            low = raw.lower()
            if low.startswith(ql):
                pre.append(i)
            elif ql in low:
                sub.append(i)
            elif qb in raw:
                zh.append(i)
            if len(pre) + len(sub) + len(zh) >= 40:
                break
        self.res = pre + sub + zh
        # 当前库没有结果时，自动去同文件夹下一本找；按前两个字符只试一次，
        # 避免每敲一个字母都扫十份文件造成卡顿。中文查询不自动换库。
        if auto and not self.res and self.q and len(self.books) > 1:
            if ord(self.q[0]) < 128 and len(self.q) >= 2:
                key = self.q[:2]
                if self._auto_pref != key:
                    self._auto_pref = key
                    self._next_book_match()

    # ---------------- 绘制 ----------------
    def _head(self, fb, title, right=""):
        cs = self.cs
        fb.FRect(0, 0, W, BARH, cs.fg_en)
        _t(fb, title, 4, 1, cs.bg_en)
        if right:
            _t(fb, right, W - _w(right) - 4, 1, cs.bg_en)
        fb.FRect(0, BARH - 1, W, 1, cs.fg_en)

    def _foot(self, fb, s):
        cs = self.cs
        fb.FRect(0, H - FOOT, W, FOOT, cs.bg_en)
        _t(fb, _clip(s, W - 6), 3, H - FOOT + 1, cs.fg_en)

    def _draw_full(self):
        try:
            fb = dev._fb
        except Exception:
            return
        fb.full = True
        self.Draw(fb, None)

    def Draw(self, fb, win):
        cs = self.cs
        try:
            if self.mode == 0:
                self._draw_menu(fb)
            elif self.mode == 1:
                self._draw_card(fb)
            elif self.mode == 2:
                self._draw_search(fb)
            else:
                self._draw_prompt(fb)
        except Exception as e:
            try:
                self.err = str(e)
            except Exception:
                pass

    def _draw_prompt(self, fb):
        cs = self.cs
        fb.FRect(0, 0, W, H, cs.bg_en)
        self._head(fb, "读取词表")
        _t(fb, "输入词表文件或文件夹路径", 6, 22, cs.fg_en)
        y = 42
        fb.Rect(6, y, W - 12, 22, cs.fg_en)
        # 路径只允许 ASCII，按 8px 估宽做横向滚动，保证光标可见
        maxc = (W - 26) // 8
        start = 0
        if self.dcur >= maxc:
            start = self.dcur - maxc + 1
        _t(fb, self.dpath[start:start + maxc], 10, y + 3, cs.fg_en)
        cx = 10 + (self.dcur - start) * 8
        fb.FRect(cx, y + 4, 1, 14, cs.fg_en)
        if self.err:
            _t(fb, _clip(self.err, W - 12), 6, y + 26, cs.fg_en)
        _t(fb, "文件夹会自动找 words01.txt", 6, y + 46, cs.fg_en)
        self._foot(fb, "Enter/空格读取  Esc退出")

    def _draw_menu(self, fb):
        cs = self.cs
        fb.FRect(0, 0, W, H, cs.bg_en)
        self._head(fb, "英语单词")
        y = 22
        n = self.n
        ct = "%d 词" % n if n else "无词库"
        lab = ("背单词", "查单词", "换词表", "退出")
        rgt = (ct, "字母/中文", "", "")
        for i in range(4):
            if i == self.sel:
                fb.FRect(4, y - 1, W - 8, ROW, cs.fg_en)
                c = cs.bg_en
            else:
                c = cs.fg_en
            _t(fb, lab[i], 12, y, c)
            if rgt[i]:
                _t(fb, rgt[i], W - _w(rgt[i]) - 12, y, c)
            y += ROW + 2
        if self.err:
            _t(fb, _clip(self.err, W - 8), 4, H - 34, cs.fg_en)
        elif self.path:
            _t(fb, _clip(self.path, W - 8), 4, H - 34, cs.fg_en)
        self._foot(fb, "↑↓ 选择   Enter 进入   Esc 退出")

    def _draw_card(self, fb):
        cs = self.cs
        fb.FRect(0, 0, W, H, cs.bg_en)
        n = self.n
        if n == 0:
            self._head(fb, "背单词")
            _t(fb, _clip(self.err or "没有词", W - 8), 6, 40, cs.fg_en)
            self._foot(fb, "Esc 返回")
            return
        en, zh = self._get(self.i)
        self._head(fb, "背单词", "%d/%d" % (self.i + 1, n))
        # 英文：能放下就 2 倍放大，放不下退回 1 倍
        big = len(en) * 16 <= W - 12
        if big:
            wpx = len(en) * 16
            _big(fb, en, (W - wpx) // 2, 24, cs.fg_en, 2)
            y = 58
            lines = 3
        else:
            en2 = _clip(en, W - 12)
            _t(fb, en2, (W - _w(en2)) // 2, 25, cs.fg_en)
            y = 43
            lines = 4
        fb.FRect(10, y, W - 20, 1, cs.fg_en)
        if self.rev:
            all_lines = _wrap(zh, W - 16, 99)
            pages = (len(all_lines) + lines - 1) // lines
            if pages < 1:
                pages = 1
            if self.mpg >= pages:
                self.mpg = pages - 1
            i = self.mpg * lines
            yy = y + 5
            while i < len(all_lines) and i < (self.mpg + 1) * lines:
                _t(fb, all_lines[i], 8, yy, cs.fg_en)
                yy += 17
                i += 1
            if pages > 1:
                self._foot(fb, "←→词  ↑↓页  Enter藏  %d/%d" % (self.mpg + 1, pages))
            else:
                self._foot(fb, "←→ 换词   Enter 隐藏   Esc 返回")
        else:
            _t(fb, "Enter 显示释义", (W - _w("Enter 显示释义")) // 2, y + 26, cs.fg_en)
            self._foot(fb, "←→ 换词   Enter 释义   Esc 返回")

    def _draw_ime(self, fb):
        """编辑器同款候选条：5 个/页，Tab 翻候选，右侧页码，高亮反色。"""
        ime = self.ime
        if ime is None or not ime.cn:
            return
        cs = self.cs
        by = H - FOOT - 16
        if not ime.cands:
            return
        fb.FRect(0, by, W, 16, cs.bg_en)
        s0, win = ime.page()
        n = len(ime.cands)
        pg = (n + 4) // 5
        cp = ime.sel // 5 + 1
        x = 2
        limit = W - 2 if pg <= 1 else W - 30
        k = 0
        for lb in win:
            w = _w(lb) + 4
            if x + w > limit:
                break
            if s0 + k == ime.sel:
                fb.FRect(x - 1, by, w, 16, cs.fg_en)
                _t(fb, lb, x, by, cs.bg_en, cs.fg_en)
            else:
                _t(fb, lb, x, by, cs.fg_en)
            x += w
            k += 1
        if pg > 1:
            _t(fb, "%d/%d" % (cp, pg), W - _w("%d/%d" % (cp, pg)) - 2, by, cs.fg_en)

    def _draw_search(self, fb):
        cs = self.cs
        fb.FRect(0, 0, W, H, cs.bg_en)
        self._head(fb, "查单词", "%d/%d" % (self.bidx + 1, len(self.books) or 1))
        # 输入行：已上屏的查询词 + 正在组词的拼音
        fb.Rect(4, BARH + 2, W - 8, 20, cs.fg_en)
        disp = _clip(self.q, W - 40)
        _t(fb, "查:", 8, BARH + 4, cs.fg_en)
        _t(fb, disp, 32, BARH + 4, cs.fg_en)
        comp = False
        ime = self.ime
        if ime is not None and ime.cn and ime.buf:
            lw = W - 34 - _w(disp) - 4
            if lw < 8:
                lw = 8
            _t(fb, _clip(ime.buf, lw), 34 + _w(disp), BARH + 4, cs.fg_en)
        if ime is not None and ime.cn and (ime.buf or ime.cands):
            comp = True
        y0 = BARH + 26
        # 组词时底部留一行，和编辑器的候选条一样
        bot = H - FOOT - (16 if comp else 0)
        rows = (bot - y0) // ROW
        if rows > MAX_ROWS:
            rows = MAX_ROWS
        if self.rtop > self.rsel:
            self.rtop = self.rsel
        elif self.rsel >= self.rtop + rows:
            self.rtop = self.rsel - rows + 1
        i = self.rtop
        y = y0
        while i < len(self.res) and i < self.rtop + rows:
            idx = self.res[i]
            en, zh = self._get(idx)
            line = en + "  " + zh
            if i == self.rsel:
                fb.FRect(2, y - 1, W - 4, ROW, cs.fg_en)
                c = cs.bg_en
            else:
                c = cs.fg_en
            _t(fb, _clip(line, W - 8), 5, y, c)
            y += ROW
            i += 1
        if not self.res and self.q:
            _t(fb, "没有匹配的词", 6, y0, cs.fg_en)
        self._draw_ime(fb)
        if comp:
            self._foot(fb, "Tab 翻候选  Enter 上屏  Esc 取消")
        else:
            self._foot(fb, "Opt 换库  %d/%d  Enter 打开" % (self.bidx + 1, len(self.books) or 1))

    # ---------------- 交互 ----------------
    def _open_card(self, idx, back=0):
        self.i = idx
        self.rev = False
        self.mpg = 0
        self.back = back
        self.mode = 1

    def OnKBE(self, e, d0, d1):
        try:
            r = self._kbe(e, d0, d1)
        except Exception as e:
            # 出错也要在屏幕上留一行，不能悄悄吞掉
            try:
                self.err = "出错 " + str(e)
            except Exception:
                pass
            r = True
        if r and self.alive:
            self._show()
        return r

    def _show(self):
        # 按键即整屏重绘（240x135 体量小，和模拟终端一个做法）
        try:
            if self.ui is not None:
                self.ui.fb.full = True
                self.ui.Draw()
        except Exception:
            pass

    def _kbe(self, e, d0, d1):
        cs_mode = self.mode
        # Fn 单击切中英（和其它键组合时不切）
        if e == dev.KBE_DOWN:
            if d0 == dev.KSC_FN:
                self._fn = True
                self._fnu = False
            elif self._fn:
                self._fnu = True
        elif e == dev.KBE_UP and d0 == dev.KSC_FN:
            if not self._fnu and self.mode == 2:
                im = self._ime()
                if im is not None:
                    im.toggle()
            self._fn = False

        if cs_mode == 3:
            # 路径输入弹窗：只收 ASCII 可见字符；Enter/空格 读取，Esc/` 退出。
            # 注意只在按下时确认，松键不能再触发一次，否则会重复加载/重复退出。
            if e == dev.KBE_DOWN:
                if d1 == dev.KV_ESC or d0 == dev.KSC_GRAVE or d1 == dev.KSC_GRAVE:
                    self._quit()
                    return True
                if (d0 == dev.KSC_ENTER or d1 == dev.KSC_ENTER or
                        d0 == dev.KSC_SPACE):
                    self._load_path()
                    return True
                if d1 == dev.KV_DEL or d0 == dev.KSC_BS or d1 == dev.KSC_BS:
                    if self.dcur > 0:
                        self.dpath = self.dpath[:self.dcur - 1] + self.dpath[self.dcur:]
                        self.dcur -= 1
                    return True
                if d1 == dev.KV_LEFT:
                    if self.dcur > 0:
                        self.dcur -= 1
                    return True
                if d1 == dev.KV_RIGHT:
                    if self.dcur < len(self.dpath):
                        self.dcur += 1
                    return True
            elif e == dev.KBE_UP:
                return True
            elif e == dev.KBE_INPUT:
                if d0 == 10 or d0 == 13:
                    self._load_path()
                elif 32 < d0 < 127 and len(self.dpath) < 80:
                    ch = chr(d0)
                    self.dpath = self.dpath[:self.dcur] + ch + self.dpath[self.dcur:]
                    self.dcur += 1
                    if self.err:
                        self.err = None
            return True

        if cs_mode == 0:
            if e == dev.KBE_DOWN:
                if d1 == dev.KV_UP or d0 == dev.KSC_SEMI:
                    if self.sel > 0:
                        self.sel -= 1
                    return True
                if d1 == dev.KV_DOWN or d0 == dev.KSC_FS:
                    if self.sel < 3:
                        self.sel += 1
                    return True
                if d0 == dev.KSC_ENTER or d1 == dev.KSC_ENTER:
                    if self.sel == 0:
                        if self.n:
                            self.i = 0
                            self.rev = False
                            self.mode = 1
                    elif self.sel == 1:
                        self.q = ""
                        self.res = []
                        self.mode = 2
                    elif self.sel == 2:
                        self.dpath = self.book_dir or self.path or _LAST_PATH
                        self.dcur = len(self.dpath)
                        self.err = None
                        self.mode = 3
                    else:
                        self._quit()
                    return True
                if d1 == dev.KV_ESC:
                    self._quit()
                    return True
            return True

        if cs_mode == 1:
            if e == dev.KBE_DOWN:
                if d1 == dev.KV_ESC:
                    self.mode = self.back
                    self.back = 0
                    return True
                if d0 == dev.KSC_ENTER or d0 == dev.KSC_SPACE or d1 == dev.KSC_ENTER:
                    self.mpg = 0
                    self.rev = not self.rev
                    return True
                if d1 == dev.KV_UP or d0 == dev.KSC_SEMI:
                    if self.rev:
                        if self.mpg > 0:
                            self.mpg -= 1
                    elif self.i > 0:
                        self.i -= 1
                    return True
                if d1 == dev.KV_DOWN or d0 == dev.KSC_FS:
                    if self.rev:
                        self.mpg += 1
                    elif self.i + 1 < self.n:
                        self.i += 1
                    return True
                if d1 == dev.KV_LEFT:
                    if self.i > 0:
                        self.i -= 1
                        self.rev = False
                        self.mpg = 0
                    return True
                if d1 == dev.KV_RIGHT:
                    if self.i + 1 < self.n:
                        self.i += 1
                        self.rev = False
                        self.mpg = 0
                    return True
            return True

        # 查词
        if e == dev.KBE_DOWN:
            if d0 == dev.KSC_OPT:
                self._cycle_book()
                return True
            if d1 == dev.KV_ESC or d0 == dev.KSC_GRAVE or d1 == dev.KSC_GRAVE:
                if self.ime is not None and self.ime.composing():
                    self.ime.reset()
                    return True
                self.mode = 0
                return True
            if d1 == dev.KV_UP or d0 == dev.KSC_SEMI:
                if self.rsel > 0:
                    self.rsel -= 1
                return True
            if d1 == dev.KV_DOWN or d0 == dev.KSC_FS:
                if self.rsel + 1 < len(self.res):
                    self.rsel += 1
                return True
            if d0 == dev.KSC_TAB or d1 == dev.KSC_TAB:
                if self.ime is not None and self.ime.composing():
                    self.ime.cycle(1)
                return True
            if d1 == dev.KV_DEL or d0 == dev.KSC_BS or d1 == dev.KSC_BS:
                if self.ime is not None and self.ime.composing():
                    self.ime.back()
                elif self.q:
                    self.q = _del_last(self.q)
                    self._search()
                return True
            if d0 == dev.KSC_ENTER or d1 == dev.KSC_ENTER:
                ch = None
                if self.ime is not None and self.ime.composing():
                    ch = self.ime.pick()
                if ch:
                    self.q += ch
                    self._search()
                elif self.res:
                    self._open_card(self.res[self.rsel], 2)
                elif self.q:
                    # 当前库没结果：Enter 自动去同文件夹下一本找
                    self._next_book_match()
                return True
            return True

        if e == dev.KBE_INPUT:
            ch = chr(d0)
            if self.ime is not None and self.ime.cn:
                out = self.ime.feed(ch)
                if out:
                    for c in out:
                        self.q += c
                    self._search()
            elif ch == " ":
                if self.q:
                    self.q += ch
                    self._search()
            elif _is_word(ch):
                self.q += ch
                self._search()
            return True
        return True

    def _quit(self):
        try:
            self.alive = False
            self.on_exit()
        except Exception:
            pass

    def Close(self):
        self.alive = False
        self.data = b""
        self.starts = []
        self.n = 0
        self.res = []
        self.ime = None

    def SetBox(self, x, y, w, h):
        pass


def _w(s):
    w = 0
    for ch in s:
        w += 16 if ord(ch) >= 0x80 else 8
    return w
