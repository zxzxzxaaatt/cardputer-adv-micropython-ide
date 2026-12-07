# 拼音输入法：单字 + 常用词组，数据来自 pydata.py
# Tab 键在候选间滚动高亮，每页 7 条，超出部分自动翻页
import pydata
import adv_store

SYL = pydata.SYL
TAB = pydata.TAB
ROWS = len(TAB) // 4

# 词组表（无声调拼音键，已排序）
try:
    WK = pydata.WK
    WV = pydata.WV
    NW = len(WK)
except AttributeError:
    WK = ()
    WV = ()
    NW = 0

PAGE = 5          # 每页候选数（240px 屏幕上不显示序号时正好放得下）
MAX_CHARS = 18    # 单字候选上限
MAX_WORDS = 6     # 词组候选上限

# ---------------- 词频学习（联想排序）----------------
# 同一个字被上屏 3 次以上（>2 次），就排到该音节的候选最前面，
# 和手机输入法一个手感：打得越多越靠前。
_FREQ = {}
try:
    _FREQ = adv_store.load_freq()
except Exception:
    _FREQ = {}
_FDIRTY = [0]


def freq_of(ch):
    return _FREQ.get(ord(ch), 0)


def _rank_key(ch):
    c = _FREQ.get(ord(ch), 0)
    if c >= 3:
        return (0, -c, _PRI.get(ch, 999))
    return (1, 0, _PRI.get(ch, 999))


def _is_cjk(ch):
    o = ord(ch)
    return 0x3400 <= o <= 0x9FFF or 0x20000 <= o <= 0x3FFFD


def learn(ch):
    """上屏内容可以是单字，也可以是「你好」这类多字词组，逐字计数。

    原来只按单字处理，词组的第二个字会让 ord() 抛异常，导致终端/编辑器
    按回车选词组时整条提交流程被打断，表现就是「只能打拼音、中文上不去」。
    """
    if not ch:
        return
    n = 0
    for c in ch:
        if not _is_cjk(c):
            continue
        o = ord(c)
        _FREQ[o] = _FREQ.get(o, 0) + 1
        n += 1
    if not n:
        return
    _FDIRTY[0] += n
    if _FDIRTY[0] >= 4:
        _FDIRTY[0] = 0
        try:
            adv_store.save_freq(_FREQ)
        except Exception:
            pass


def flush_freq():
    try:
        adv_store.save_freq(_FREQ)
    except Exception:
        pass


COMMON = "的一是了我不人在他有这个上们来到时大地为子中你说生国年着就那和要她出也得里后自以会家可下而过天去能对小多然于心学么之都好看起发当没成只如事把还用第样道想作种开美总从无情己面最女但现前些所同日手又行意动方期它头经长儿回位分爱老因很给名法间斯知世什两次使身者被高已亲其进此话常与活正感"
_PRI = {}
_i = 0
for _c in COMMON:
    if _c not in _PRI:
        _PRI[_c] = _i
        _i += 1
del _i


def _rows_of(sid):
    """该音节在 TAB 中的第一行（TAB 按 音节+字频 排序）。"""
    lo = 0
    hi = ROWS
    while lo < hi:
        mid = (lo + hi) >> 1
        v = (TAB[mid * 4] << 8) | TAB[mid * 4 + 1]
        if v < sid:
            lo = mid + 1
        else:
            hi = mid
    return lo


def _chars_at(i, limit):
    """从第 i 行起，取同一音节的至多 limit 个字。"""
    if i >= ROWS:
        return []
    sid = (TAB[i * 4] << 8) | TAB[i * 4 + 1]
    out = []
    while i < ROWS and len(out) < limit:
        v = (TAB[i * 4] << 8) | TAB[i * 4 + 1]
        if v != sid:
            break
        out.append(chr((TAB[i * 4 + 2] << 8) | TAB[i * 4 + 3]))
        i += 1
    return out


def _find_syl(s):
    lo = 0
    hi = len(SYL)
    while lo < hi:
        mid = (lo + hi) >> 1
        if SYL[mid] < s:
            lo = mid + 1
        else:
            hi = mid
    return lo


def lookup(s):
    if not s:
        return []
    lo = _find_syl(s)
    if lo < len(SYL) and SYL[lo] == s:
        # 完整音节：按常用度排出全部候选
        out = _chars_at(_rows_of(lo), MAX_CHARS)
        out.sort(key=_rank_key)
        return out
    # 还没打完整（b / ban / bang...）：把所有以它开头的音节各取头几个字。
    # 桌面输入法就是这么干的，否则单字母只剩词组，看起来像"没字"。
    out = []
    i = lo
    # 不设收集上限：首字母后面可能跟着十几个音节，早截断会把 bu（不）
    # 这种排在最末的常用字丢掉，看起来就是"打 b 没有不"。
    while i < len(SYL) and SYL[i].startswith(s):
        out.extend(_chars_at(_rows_of(i), 3))
        i += 1
    out.sort(key=_rank_key)
    return out[:MAX_CHARS]


def exact_words(key):
    """拼音与 key 完全相同的词组（nihao -> 你好）。"""
    i = _find_word(key)
    out = []
    while i < NW and WK[i] == key and len(out) < 4:
        out.append(WV[i])
        i += 1
    return out


def _find_word(buf):
    lo = 0
    hi = NW
    while lo < hi:
        mid = (lo + hi) >> 1
        if WK[mid] < buf:
            lo = mid + 1
        else:
            hi = mid
    return lo


def lookup_words(buf):
    # 前缀匹配词组：找到第一个 >= buf 的键后向后扫描
    lo = _find_word(buf)
    out = []
    i = lo
    while i < NW and len(out) < MAX_WORDS:
        if not WK[i].startswith(buf):
            break
        out.append(WV[i])
        i += 1
    return out


# 中英模式全局共享：编辑器/REPL/输入框一起切换
_MODE = [False]


class IME:
    def __init__(self):
        self.buf = ""
        self.cands = []
        self.sel = 0

    @property
    def cn(self):
        return _MODE[0]

    @cn.setter
    def cn(self, v):
        _MODE[0] = v

    def toggle(self):
        _MODE[0] = not _MODE[0]
        self.reset()

    def reset(self):
        self.buf = ""
        self.cands = []
        self.sel = 0

    def composing(self):
        return len(self.buf) > 0

    def page(self):
        # 返回 (页首索引, 本页候选列表)
        if not self.cands:
            return 0, []
        s = (self.sel // PAGE) * PAGE
        return s, self.cands[s:s + PAGE]

    def cycle(self, d):
        # Tab 滚动高亮：d=1 下一项，d=-1 上一项，到头循环
        if not self.cands:
            return False
        n = len(self.cands)
        self.sel = (self.sel + d) % n
        return True

    def _refresh(self):
        chars = lookup(self.buf)
        i = _find_syl(self.buf)
        full = i < len(SYL) and SYL[i] == self.buf
        if full:
            # 完整音节：只认拼音完全相等的词组（nihao -> 你好），
            # 不然打 shi 会先冒出「失败 士兵 是不是」，把「是」挤到第二页。
            words = exact_words(self.buf)[:2]
        elif len(self.buf) >= 3:
            # 没打完（bangm）：给两个前缀词组，符合桌面输入法的手感
            words = lookup_words(self.buf)[:2]
        else:
            words = []
        self.cands = words + chars
        self.sel = 0

    def back(self):
        if self.buf:
            self.buf = self.buf[:-1]
            if self.buf:
                self._refresh()
            else:
                self.cands = []
                self.sel = 0
            return True
        return False

    def feed(self, ch):
        out = self._feed(ch)
        for c in out:
            learn(c)
        return out

    def _feed(self, ch):
        if not self.cn:
            if self.buf:
                self.reset()
            return [ch]
        if "a" <= ch <= "z":
            self.buf += ch
            self._refresh()
            return []
        if ch == " ":
            if self.cands:
                c = self.cands[self.sel]
                self.reset()
                return [c]
            if self.buf:
                out = list(self.buf)
                self.reset()
                return out
            return [" "]
        if "1" <= ch <= "9" and self.cands:
            # 数字键选择当前页内的候选
            i = (self.sel // PAGE) * PAGE + (ord(ch) - 49)
            if i < len(self.cands):
                c = self.cands[i]
                self.reset()
                return [c]
        out = []
        if self.cands:
            out.append(self.cands[self.sel])
        elif self.buf:
            out.extend(self.buf)
        self.reset()
        out.append(ch)
        return out

    def pick(self):
        out = self._pick()
        if out:
            learn(out)
        return out

    def _pick(self):
        # 取当前高亮候选并结束组词（供 Enter 流程）
        if self.cands:
            c = self.cands[self.sel]
            self.reset()
            return c
        if self.buf:
            b = self.buf
            self.reset()
            return b
        return None
