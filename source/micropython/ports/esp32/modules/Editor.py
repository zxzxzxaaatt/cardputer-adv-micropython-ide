import dev
import os
import gc
import cjktext
from Text import TBox, TLEdit, TEdit, DrawLine
from UI import UIList, UIBtn, _ResetPaint
import re
_err_written = False

# C 绘图内核：整块编辑器视图 + 输入法候选条一次画完。
# 没有这个模块时自动退回原来的 Python 逐 token 绘制（功能一样，只是慢）。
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
        except Exception as ex:
            _NE_BAD = True
            _LogErr(ex)
            return False
    return True

def _LogErr(e):
    global _err_written
    if _err_written:
        return
    _err_written = True
    try:
        import sys
        with open("/sd/shedit_err.txt", "w") as f:
            f.write(repr(e)+"\n")
            sys.print_exception(e,f)
    except Exception:
        pass

def _is_digit(c):
    o = ord(c)
    return 48 <= o <= 57

def _is_alpha(c):
    o = ord(c)
    return (97 <= o <=122) or (65 <= o <=90)

def _is_alnum(c):
    return _is_alpha(c) or _is_digit(c)

_C_DEF = dev.DPC_W
_C_KW = dev.DPC_Y
_C_STR = dev.DPC_G
_C_DOC = dev.DPC_DOR
_C_COM = dev.DPC_GR
_C_NUM = dev.DPC_OR
_C_CON = dev.DPC_PU
_C_FN = dev.DPC_C
_C_CLS = dev.DPC_M
_C_DEC = dev.DPC_DPU
_C_VAR = dev.DPC_B
_C_PARAM = dev.DPC_DC
_C_SELF = dev.DPC_DM
_C_TYPE = dev.DPC_DG
_C_MOD = dev.DPC_DY
_C_MAGIC = dev.DPC_DR
_C_OP = dev.DPC_R
_C_MEM = dev.DPC_DB

_ERR_BG = 0xF800
_SEL_BG = 0x6D7F
_GHOST_C = 0x5D9F

# ---------- 错误分类 ----------
# 每类错误一个专属颜色：编辑器里用同色下划线标出，
# 问题面板里用同色色块显示计数。不再"一红到底"，哪类错一眼可分。
EK_COLON = 0      # 缺少冒号        黄
EK_COMMA = 1      # 缺少逗号        橙
EK_SPACE = 2      # 缺少空格        青
EK_VAR = 3        # 未声明变量      品红
EK_BRA = 4        # 括号/引号不匹配 紫
EK_IND = 5        # 缩进混用        蓝
EK_FULL = 6       # 全角标点        粉
EK_ASSIGN = 7     # 条件里写了 =    红
EK_SPELL = 8      # 关键字拼写可疑  白
EK_N = 9
EK_LABEL = ("缺少冒号", "缺少逗号", "缺少空格",
            "未声明变量", "括号引号不匹配", "缩进混用",
            "全角标点", "条件里用了 =", "关键字拼写可疑")
EK_COLOR = (0xFFE0, 0xFD20, 0x07FF, 0xF81F, 0xB01F, 0x441F,
            0xFB6B, 0xF800, 0xC618)

# 关键字后必须跟空格（if(x) → if (x)）
_SPACE_KWS = frozenset((
    "if", "elif", "while", "for", "return", "and", "or", "not",
    "in", "is", "assert", "del", "raise", "yield", "lambda"
))
_AUG_EQ = frozenset((
    "+=", "-=", "*=", "/=", "//=", "%=", "&=", "|=", "^=", "**=", ">>=", "<<="
))
_CLIP = ""
_K_OPT = None
for _n in ("KSC_OPT", "KSC_FN", "KSC_OPTS", "KSC_OPTN"):
    try:
        _K_OPT = getattr(dev, _n)
        break
    except Exception:
        pass

_OPS = frozenset(("+","-","*","/","%","&","|","^","~","<",">","=","!"))

_KW = frozenset((
    "and", "as", "assert", "async", "await", "break", "class", "continue",
    "def", "del", "elif", "else", "except", "finally", "for", "from",
    "global", "if", "import", "in", "is", "lambda", "nonlocal", "not",
    "or", "pass", "raise", "return", "try", "while", "with", "yield",
    "match", "case"
))

_CON = frozenset((
    "True", "False", "None", "NotImplemented", "Ellipsis", "__debug__"
))

_BUILTIN_TYPES = frozenset((
    "int", "str", "float", "bool", "list", "dict", "set", "tuple",
    "frozenset", "bytes", "bytearray", "complex", "range", "object",
    "type", "slice", "memoryview",
    "Exception", "BaseException", "StopIteration", "StopAsyncIteration",
    "ArithmeticError", "AttributeError", "EOFError", "ImportError",
    "IndexError", "KeyError", "KeyboardInterrupt", "LookupError",
    "MemoryError", "NameError", "NotImplementedError", "OSError",
    "OverflowError", "RuntimeError", "SyntaxError", "SystemError",
    "SystemExit", "TypeError", "ValueError", "ZeroDivisionError",
    "FileNotFoundError", "AssertionError", "IndentationError", "TabError",
    "GeneratorExit", "UnicodeError", "ReferenceError"
))

_BUILTIN_FUNCS = frozenset((
    "print", "input", "open", "len",
    "abs", "all", "any", "bin", "chr", "divmod", "enumerate", "eval",
    "filter", "getattr", "hasattr", "hex", "id",
    "isinstance", "issubclass", "iter", "map", "max", "min", "next",
    "oct", "ord", "pow", "repr", "reversed", "round", "sorted", "sum",
    "super", "vars", "zip",
    "format", "callable", "compile", "delattr", "dir", "exec",
    "globals", "hash", "help", "locals", "setattr", "ascii"
))

_STD_LIB = frozenset((
    "os", "random", "time", "math", "sys", "gc", "json", "re",
    "socket", "select", "machine", "micropython", "utime", "uos",
    "esp", "esp32", "network", "bluetooth", "uasyncio", "uselect",
    "uheapq", "ucollections", "ujson", "ure", "usocket", "ustruct",
    "ubinascii", "uzlib", "utimeq", "cmath", "hashlib", "zlib", "ssl",
    "thread", "struct", "binascii", "io", "array", "collections",
    "heapq", "uio"
))

_STD_LIB_MEMBERS = frozenset((
    "stat", "listdir", "mkdir", "rmdir", "remove", "chdir", "getcwd",
    "randint", "random", "seed", "uniform", "choice", "shuffle",
    "sleep", "sleep_ms", "ticks", "ticks_ms", "ticks_diff",
    "sqrt", "sin", "cos", "tan", "pi", "e", "floor", "ceil",
    "exit", "print_exception", "stderr", "stdout",
    "collect", "mem_free", "mem_alloc",
    "dumps", "loads",
    "Pin", "ADC", "PWM", "I2C", "SPI",
    "freq", "reset", "reset_cause", "unique_id", "soft_reset",
    "deepsleep", "lightsleep", "idle", "disable_irq", "enable_irq",
    "time_pulse_us", "Timer", "RTC", "WDT", "UART", "DAC",
    "mem_info", "opt_level", "heap_lock", "heap_unlock", "kbd_intr",
    "schedule", "stack_use", "const",
    "uname", "getenv", "putenv", "system", "rename", "statvfs",
    "ilistdir", "sync", "urandom",
    "platform", "version", "implementation", "maxsize", "byteorder",
    "WLAN", "STA_IF", "AP_IF",
    "localtime", "mktime", "gmtime", "monotonic", "ticks_add", "ticks_us",
    "pow", "log", "log2", "log10", "exp", "fabs", "fmod", "trunc",
    "degrees", "radians", "isnan", "isinf", "copysign", "atan2",
    "load", "dump",
    "run", "create_task", "gather", "sleep_ms", "Task",
    "BLE", "FLAG_NOTIFY",
    "idf_info", "raw_temperature", "hall_sensor", "wake_on_ext0",
    "wake_on_ext1", "wake_on_touch", "Partition", "NVS", "ULP",
    "flash_size", "flash_user_start", "osdebug",
    "pack", "unpack", "pack_into", "unpack_from",
    "array", "sha1", "sha256", "md5", "decompress", "wrap_socket",
    "hexlify", "unhexlify", "open", "start_new_thread", "allocate_lock",
    "deque", "namedtuple", "OrderedDict"
))

_STMT_KEYS = frozenset((
    "if", "elif", "else", "for", "while", "try", "except", "finally",
    "with", "def", "class", "async", "match", "case"
))

_COMPLETE_ALL = frozenset(
    tuple(_BUILTIN_FUNCS) + tuple(_BUILTIN_TYPES) + tuple(_CON) + tuple(_KW)
)
_COMPLETE_MEM = _STD_LIB_MEMBERS

_Q1 = "'"
_Q2 = '"'
_Q3 = "'''"
_Q4 = '"""'

PAIR_OPEN = {'(':')', '[':']', '{':'}', "'":"'", '"':'"'}
PAIR_CLOSE = {v:k for k,v in PAIR_OPEN.items()}

def _ScanStr(line, start, q):
    n = len(line)
    ql = len(q)
    qc = q[0]
    qc1 = q[1] if ql>1 else ""
    qc2 = q[2] if ql>2 else ""
    j = start
    while j < n:
        c = line[j]
        if c == "\\":
            j +=2
            continue
        if line[j]==qc and (ql==1 or (j+ql <=n and line[j+1]==qc1 and line[j+2]==qc2)):
            return j+ql, None
        j +=1
    return n, q

def _HL(line, st, vars=None):
    toks = []
    defs = set()
    if vars is None:
        vars = set()
    # 含中文的行：MicroPython 的 str 按字节索引/切片，逐字节分词会把一个
    # 汉字拆成 3 段、每段又按 16px 算宽，整行宽度直接错 3 倍（字跑到前面）。
    # 中文行不需要语法高亮，返回空 token，由绘制端整行一次画好。
    for _ch in line:
        if ord(_ch) >= 0x80:
            return toks, st, defs
    i=0
    n=len(line)
    prev=None
    import_pend=False
    def_pend=False
    in_params=False
    def_seen=False
    class_seen=False
    depth=0
    while i<n:
        if st:
            doc = len(st)==3
            j,st = _ScanStr(line,i,st)
            toks.append((line[i:j],_C_DOC if doc else _C_STR))
            i=j
            prev=None
            continue
        ch = line[i]
        if ch == "#":
            toks.append((line[i:],_C_COM))
            break
        if ch in ("'","\""):
            if line[i:i+3]==_Q3: q=_Q3
            elif line[i:i+3]==_Q4: q=_Q4
            else: q = _Q1 if ch=="'" else _Q2
            j,st = _ScanStr(line, i+len(q), q)
            toks.append((line[i:j],_C_DOC if q in (_Q3,_Q4) else _C_STR))
            i=j
            prev=None
            continue
        if _is_digit(ch) or (ch=="." and i+1<n and _is_digit(line[i+1])):
            j=i+1
            radix=False
            if ch=="0" and j+1<n and line[j] in ("x","X","b","B","o","O"):
                radix=True
            while j<n:
                c2=line[j]
                if not radix and (c2=="e" or c2=="E"):
                    if j+1<n and (line[j+1]=="+" or line[j+1]=="-") and j+2<n and _is_digit(line[j+2]):
                        j+=3
                        while j<n and (_is_digit(line[j]) or line[j]=="_"): j+=1
                        continue
                    if j+1<n and _is_digit(line[j+1]):
                        j+=2
                        while j<n and (_is_digit(line[j]) or line[j]=="_"): j+=1
                        continue
                    j+=1
                    continue
                if _is_alnum(c2) or c2=="." or c2=="_":
                    j+=1
                    continue
                break
            toks.append((line[i:j],_C_NUM))
            i=j
            prev=None
            continue
        if ch=="." and i+2<n and line[i+1]=="." and line[i+2]==".":
            toks.append(("...",_C_CON))
            i+=3
            prev=None
            continue
        if _is_alpha(ch) or ch=="_":
            j=i+1
            if (ch in ("f","r","b","u")) and j<n and line[j] in ("'","\""):
                if line[j:j+3]==_Q3: q=_Q3
                elif line[j:j+3]==_Q4: q=_Q4
                else: q = _Q1 if line[j]=="'" else _Q2
                k,st = _ScanStr(line, j+len(q), q)
                toks.append((line[i:k],_C_DOC if q in (_Q3,_Q4) else _C_STR))
                i=k
                prev=None
                continue
            if (ch in ("f","r","b")) and j+1<n and line[j] in ("f","r","b") and line[j+1] in ("'","\""):
                if line[j+1:j+4]==_Q3: q=_Q3
                elif line[j+1:j+4]==_Q4: q=_Q4
                else: q = _Q1 if line[j+1]=="'" else _Q2
                k,st = _ScanStr(line, j+1+len(q), q)
                toks.append((line[i:k],_C_DOC if q in (_Q3,_Q4) else _C_STR))
                i=k
                prev=None
                continue
            while j<n:
                c2=line[j]
                if _is_alnum(c2) or c2=="_": j+=1
                else: break
            w = line[i:j]
            is_magic = w.startswith("__") and w.endswith("__")
            if w=="self" or w=="cls":
                toks.append((w,_C_SELF))
                prev=None
            elif w in _KW:
                toks.append((w,_C_KW))
                prev=w
                if w=="def":
                    def_seen=True
                    class_seen=False
                elif w=="class":
                    class_seen=True
                    def_seen=False
                else:
                    def_seen=False
                    class_seen=False
                if w in ("import","from"):
                    import_pend=True
                else:
                    import_pend=False
            elif w in _CON:
                toks.append((w,_C_CON))
                prev=None
            elif import_pend or prev in ("import","from"):
                toks.append((w,_C_MOD))
                prev=w
                defs.add(w)
                vars.add(w)
            elif is_magic:
                toks.append((w,_C_MAGIC))
                prev=w
            elif w in _BUILTIN_TYPES:
                toks.append((w,_C_TYPE))
                prev=w
            elif w in _BUILTIN_FUNCS or w in _STD_LIB:
                toks.append((w,_C_FN))
                prev=w
            else:
                if def_seen:
                    toks.append((w,_C_FN))
                    def_pend=True
                    def_seen=False
                    defs.add(w)
                    vars.add(w)
                elif class_seen:
                    toks.append((w,_C_CLS))
                    class_seen=False
                    defs.add(w)
                    vars.add(w)
                elif prev=="def":
                    toks.append((w,_C_FN))
                    def_pend=True
                    defs.add(w)
                    vars.add(w)
                elif prev=="class":
                    toks.append((w,_C_CLS))
                    defs.add(w)
                    vars.add(w)
                elif in_params:
                    toks.append((w,_C_PARAM))
                    defs.add(w)
                    vars.add(w)
                else:
                    k=j
                    while k<n and line[k]==" ": k+=1
                    dot_before = (i>0 and line[i-1]==".")
                    if (k<n and line[k]=="(") or (dot_before and w in _STD_LIB_MEMBERS):
                        toks.append((w,_C_FN))
                    elif dot_before:
                        toks.append((w,_C_MEM))
                    else:
                        m=k
                        while m<n:
                            cm=line[m]
                            if cm==" " or cm=="," or cm=="_" or _is_alnum(cm):
                                m+=1
                            else:
                                break
                        is_assign=False
                        if m<n:
                            if line[m]=="=" and (m+1>=n or line[m+1]!="="):
                                is_assign=True
                            elif line[m] in ("+","-","*","/","%","&","|","^") and m+1<n and line[m+1]=="=":
                                is_assign=True
                        if is_assign:
                            if depth>0:
                                toks.append((w,_C_PARAM))
                            else:
                                toks.append((w,_C_VAR))
                            defs.add(w)
                            vars.add(w)
                        else:
                            if w in vars:
                                toks.append((w,_C_VAR))
                            else:
                                toks.append((w,_C_DEF))
                prev=None
            i=j
            continue
        if ch=="@":
            j=i+1
            while j<n:
                c2=line[j]
                if _is_alnum(c2) or c2=="_" or c2==".": j+=1
                else: break
            toks.append((line[i:j],_C_DEC))
            i=j
            prev=None
            continue
        j=i+1
        while j<n:
            c2=line[j]
            if c2 in ("#","'","\"","@",".","_") or _is_alnum(c2): break
            j+=1
        seg=line[i:j]
        for cch in seg:
            if cch=="(":
                if def_pend:
                    in_params=True
                def_pend=False
                depth+=1
            elif cch==")":
                if in_params:
                    in_params=False
                if depth>0: depth-=1
            elif cch in ("[","{"):
                depth+=1
            elif cch in ("]","}"):
                if depth>0: depth-=1
        k=i
        while k<j:
            c2=line[k]
            if c2 in _OPS:
                m=k+1
                while m<j and line[m] in _OPS: m+=1
                toks.append((line[k:m],_C_OP))
                k=m
            else:
                m=k+1
                while m<j and line[m] not in _OPS: m+=1
                toks.append((line[k:m],_C_DEF))
                k=m
        i=j
        prev=None
    return toks, st, defs

def _Indent(s):
    i=0
    n=len(s)
    while i<n and s[i] in (" ","\t"): i+=1
    return s[:i]

def _IsIdent(t):
    if not t:
        return False
    c0 = t[0]
    if not (_is_alpha(c0) or c0=="_"):
        return False
    for ch in t:
        if not (_is_alnum(ch) or ch=="_"):
            return False
    return True

def _IsValTok(t, c):
    # 该 token 是否表示一个"值"（用于判断两个值之间是不是漏了逗号）
    if c in (_C_NUM, _C_STR, _C_DOC, _C_CON, _C_TYPE, _C_VAR,
             _C_PARAM, _C_MEM, _C_FN, _C_SELF, _C_CLS, _C_MAGIC):
        return True
    s = t.strip()
    if s[:1] == ",":
        s = s[1:].strip()
    if not s:
        return False
    if s in (")", "]", "}"):
        return True
    if _IsIdent(s):
        return s not in _KW
    if _is_digit(s[0]) or s[0] == ".":
        return True
    return False

_FW_PUNCT = frozenset(("，", "。", "；", "：", "（", "）", "【", "】",
                       "“", "”", "‘", "’", "＝", "＋", "－", "、"))


def _Edit1(a, b):
    # 只差一个字符（替换/增删）就返回 True，用来抓关键字拼写
    if a == b:
        return False
    if len(a) == len(b):
        n = 0
        for i in range(len(a)):
            if a[i] != b[i]:
                n += 1
                if n > 1:
                    break
        if n == 1:
            return True
        if n == 2:
            # 相邻两个字母写反了：whlie / fro / retrun 之类
            for i in range(len(a) - 1):
                if a[i] != b[i] and a[i] == b[i + 1] and a[i + 1] == b[i]:
                    rest_ok = True
                    for j in range(len(a)):
                        if j not in (i, i + 1) and a[j] != b[j]:
                            rest_ok = False
                            break
                    return rest_ok
        return False
    if abs(len(a) - len(b)) != 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1:]


def _Spell1(w):
    for k in _STMT_KEYS:
        if abs(len(k) - len(w)) <= 1 and _Edit1(w, k):
            return k
    return None


def _CheckLine(line, toks, bd, vars, st=None):
    # 返回 [(start, end, kind), ...]，kind 对应 EK_* 分类
    errs = []
    ind = _Indent(line)
    if "\t" in ind and " " in ind:
        errs.append((0, len(ind), EK_IND))
    # 全角标点：中文里顺手打出来的 ，：（） 在代码里全是语法错。
    # 只在这行确实是代码（含 ASCII 字母）时才算，且跳过字符串/注释里的内容。
    _has_ascii = False
    for _ch in line:
        _o = ord(_ch)
        if 65 <= _o <= 90 or 97 <= _o <= 122:
            _has_ascii = True
            break
    if _has_ascii:
        # 用引号状态机扫一遍：字符串里、注释里的全角标点都是正常的，
        # 只有落在代码位置上的才报（不依赖分词器对中文的处理）
        _q = None
        _esc = False
        _k = 0
        _n = len(line)
        while _k < _n:
            _ch = line[_k]
            if _q is not None:
                if _esc:
                    _esc = False
                elif _ch == "\\":
                    _esc = True
                elif _ch == _q:
                    _q = None
            elif _ch in ("'", '"'):
                _q = _ch
            elif _ch == "#":
                break
            elif _ch in _FW_PUNCT:
                errs.append((_k, _k + 1, EK_FULL))
            _k += 1
    # 含非 ASCII 的行按普通文本处理：不做标识符/未定义变量检查。
    # 否则一句中文会被整行标红（错误下划线），看起来就像中文渲染坏了
    for _ch in line:
        if ord(_ch) >= 0x80:
            return errs
    first_kw = None
    first_id = None
    seen = False
    col = 0
    depth0 = len(bd)          # 本行开始前还挂着的未闭合括号数
    prev_t = None             # 上一个 token 文本
    prev_end = 0              # 上一个 token 结束列
    prev_val = False          # 上一个 token 是否为"值"
    pending_comma = False     # 上一个 token 是单独的逗号
    gap = False               # 当前 token 前面有空白
    str_col = None            # 行内最后一个字符串的起始列
    ntok = len(toks)
    ti = 0
    for t, c in toks:
        if c == _C_COM:
            break
        cs = t.strip()
        if not cs:
            # 纯空白 token：只推进列，不能打断"上一个 token 是值"的判断，
            # 否则 f(a b) 里那个空格会把 a 的值身份清掉，漏报缺逗号
            col += len(t)
            ti += 1
            gap = True
            continue
        if t == ",":
            # 逗号单独成 token：检查后面有没有空格
            if ti + 1 < ntok:
                nt = toks[ti + 1][0]
                if nt[:1] not in (" ", "\t", ")", "]", "}", ",", ":"):
                    errs.append((col, col + 1, EK_SPACE))
            prev_val = False
            prev_t = t
            prev_end = col + 1
            pending_comma = True
            col += 1
            ti += 1
            continue
        comma_before = pending_comma or cs[:1] == ","
        if c in (_C_STR, _C_DOC):
            if str_col is None:
                str_col = col
            if prev_val and cs and len(bd) > 0 and not comma_before:
                errs.append((prev_end, col + 1, EK_COMMA))
            prev_val = True
            prev_t = t
            prev_end = col + len(t)
            pending_comma = False
            col += len(t)
            ti += 1
            continue
        if not seen and cs:
            if t in _STMT_KEYS:
                first_kw = t
            else:
                first_id = cs
            seen = True
        # 条件里写了单个 =（if x = 1），几乎总是把 == 写成 =
        if cs == "=" and first_kw in ("if", "elif", "while"):
            errs.append((col, col + 1, EK_ASSIGN))
        for k in range(len(t)):
            ch = t[k]
            if ch in ("(", "[", "{"):
                bd.append((ch, col + k))
            elif ch in (")", "]", "}"):
                if bd:
                    o, oc = bd[-1]
                    if PAIR_OPEN.get(o) == ch:
                        bd.pop()
                    else:
                        errs.append((col + k, col + k + 1, EK_BRA))
                else:
                    errs.append((col + k, col + k + 1, EK_BRA))
        if c == _C_DEF and _IsIdent(t) and len(t) >= 2:
            if t not in vars:
                errs.append((col, col + len(t), EK_VAR))
        # 关键字后直接跟 "("：缺空格，如 if(x)
        if prev_t is not None and prev_t in _SPACE_KWS and t[:1] == "(":
            errs.append((prev_end - len(prev_t), prev_end, EK_SPACE))
        # 逗号后没空格：如 f(a,b) → f(a, b)
        if t[:1] == "," and len(t) > 1 and t[1] not in (" ", "\t", ")", "]", "}", ",", ":"):
            errs.append((col, col + 1, EK_SPACE))
        # 两个值挨在一起（中间只有空格）且在括号里：缺逗号，如 f(a b) / [1 2]
        if prev_val and len(bd) > 0 and cs and not comma_before \
                and cs[:1] not in (")", "]", "}") and _IsValTok(t, c):
            errs.append((prev_end, col + len(t) - (len(t) - len(t.lstrip(" "))), EK_COMMA))
        # 赋值号两边缺空格（仅限括号外，函数默认参数 f(a=1) 不算）
        if len(bd) == 0 and (t == "=" or t in _AUG_EQ or
                             (t[:1] == "=" and t[:2] != "==")):
            _sp = True
            if prev_t is not None and not gap:
                _sp = False
            if ti + 1 < ntok:
                if toks[ti + 1][0][:1] != " ":
                    _sp = False
            elif col + len(t) < len(line.rstrip()):
                _sp = False
            if not _sp:
                errs.append((col, col + len(t), EK_SPACE))
        prev_val = _IsValTok(t, c)
        prev_t = t
        prev_end = col + len(t)
        pending_comma = (t == ",")
        gap = False
        col += len(t)
        ti += 1
    # 行尾还挂着单引号字符串：引号未闭合（三引号跨行是合法的，不报）
    if st is not None and len(st) == 1:
        p = str_col if str_col is not None else max(len(line) - 1, 0)
        errs.append((p, len(line), EK_BRA))
    if first_kw:
        body = line.split("#", 1)[0].rstrip()
        if body and not body.endswith("\\") and (":" not in body) and not bd:
            p = len(body)
            errs.append((p - 1 if p > 0 else 0, p, EK_COLON))
    # 关键字拼写：首词不是关键字，但和某个语句关键字只差一个字母
    # （whlie / retrun / fro / ifff 这类手滑）
    if first_id is not None and first_kw is None and len(first_id) >= 3 \
            and first_id not in _KW:
        _hit = _Spell1(first_id)
        if _hit:
            errs.append((0, len(first_id), EK_SPELL))
    return errs

def _Words(s):
    # 从一段文本里抽出标识符（不做完整分词，够预扫描用）
    out = []
    cur = ""
    for ch in s:
        if _is_alnum(ch) or ch == "_":
            cur += ch
        else:
            if cur:
                out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    return out

def _PreScanVars(lines):
    # 先粗扫一遍全文，把"后面才赋值/定义"的名字也收进来，
    # 否则先使用后定义（函数定义在文件尾部）会被整片误报成未声明变量
    vs = set()
    for raw in lines:
        if "#" in raw and raw.count("'") % 2 == 0 and raw.count('"') % 2 == 0:
            raw = raw.split("#", 1)[0]
        s = raw.strip()
        if not s:
            continue
        try:
            if s.startswith("def ") or s.startswith("class "):
                ws = _Words(s[4:] if s[0] == "d" else s[6:])
                if ws:
                    vs.add(ws[0])
                p1 = s.find("(")
                if p1 >= 0:
                    p2 = s.find(")", p1)
                    if p2 > p1:
                        for part in s[p1 + 1:p2].split(","):
                            nm = part.split("=")[0].split(":")[0].strip()
                            nm = _Words(nm)
                            if nm:
                                vs.add(nm[0])
                continue
            if s.startswith("import "):
                for part in s[7:].split(","):
                    part = part.strip()
                    if " as " in part:
                        ws = _Words(part.split(" as ")[1])
                        if ws:
                            vs.add(ws[0])
                    elif part:
                        ws = _Words(part)
                        if ws:
                            vs.add(ws[0])
                continue
            if s.startswith("from ") and " import " in s:
                for part in s.split(" import ", 1)[1].split(","):
                    part = part.strip()
                    if " as " in part:
                        part = part.split(" as ")[1]
                    ws = _Words(part)
                    if ws:
                        vs.add(ws[0])
                continue
            if s.startswith(("for ", "global ", "nonlocal ")):
                seg = s.split(" ", 1)[1]
                if " in " in seg:
                    seg = seg.split(" in ")[0]
                for w in _Words(seg):
                    vs.add(w)
                continue
            if " as " in s:
                ws = _Words(s.split(" as ")[1])
                if ws:
                    vs.add(ws[0])
            # 赋值：找真正的赋值号（排除 ==/!=/<=/>=/+=…）
            eq = -1
            depth = 0
            q = None
            i = 0
            n = len(s)
            while i < n:
                ch = s[i]
                if q:
                    if ch == "\\":
                        i += 2
                        continue
                    if ch == q:
                        q = None
                elif ch in ("'", '"'):
                    q = ch
                elif ch in ("(", "[", "{"):
                    depth += 1
                elif ch in (")", "]", "}"):
                    if depth > 0:
                        depth -= 1
                elif ch == "=" and depth == 0:
                    if i + 1 < n and s[i + 1] == "=":
                        i += 2
                        continue
                    if i > 0 and s[i - 1] in ("!", "<", ">"):
                        i += 1
                        continue
                    if i > 1 and s[i - 1] in ("+", "-", "*", "/", "%", "&", "|", "^", "<", ">") and s[i - 2] == " ":
                        pass  # += 等也算赋值
                    eq = i
                    break
                i += 1
            if eq > 0:
                for w in _Words(s[:eq]):
                    if w not in _KW and w not in _CON:
                        vs.add(w)
        except Exception:
            continue
    return vs

def _CompleteAtLine(line, c, is_member, vars):
    j = c - 1
    while j >= 0 and (_is_alnum(line[j]) or line[j] == "_"):
        j -= 1
    word = line[j+1:c]
    if len(word) < 2:
        return ""
    if is_member:
        a = _COMPLETE_MEM
        b = None
    else:
        a = _COMPLETE_ALL
        b = vars
    m0 = None
    nm = 0
    if a:
        for m in a:
            if m.startswith(word):
                nm += 1
                m0 = m
    if b:
        for m in b:
            if m.startswith(word):
                nm += 1
                m0 = m
    if nm == 0:
        return ""
    if nm == 1:
        if len(m0) > len(word):
            return m0[len(word):]
        return ""
    pref = None
    if a:
        for m in a:
            if m.startswith(word):
                if pref is None:
                    pref = m
                else:
                    k = 0
                    mx = min(len(pref), len(m))
                    while k < mx and pref[k] == m[k]:
                        k += 1
                    pref = pref[:k]
                    if len(pref) == len(word):
                        return ""
    if b:
        for m in b:
            if m.startswith(word):
                if pref is None:
                    pref = m
                else:
                    k = 0
                    mx = min(len(pref), len(m))
                    while k < mx and pref[k] == m[k]:
                        k += 1
                    pref = pref[:k]
                    if len(pref) == len(word):
                        return ""
    if pref is not None and len(pref) > len(word):
        return pref[len(word):]
    return ""

class SHEdit(TEdit):
    def __init__(self,x,y,w,h,cs,f,bg,ime=False):
        TEdit.__init__(self,x,y,w,h,cs,f,bg,ime)
        self.hl=True
        self._tks=None
        self._st=None
        self._tk_n=0
        self._df=0
        self._vars=set()
        self._line_errs=None
        self._line_defs=None
        self._bd=None
        self._err_n=0
        self._pvars=set()      # 全文预扫描出的名字（含后面才定义的）
        self._ver=0            # 每次改动 +1，供问题面板做缓存失效
        self._stat=None        # (各类计数, 总数) 缓存
        self.sel_a=None
        self._ghost=""
        self.ctrl=False
        self.opt=False
        # 行级差分重绘状态
        self._hst=None
        self._hsig={}

    def SetHL(self,en):
        self.hl=en

    def _Dirty(self, line_idx=None):
        self._ver += 1
        self._stat = None
        if line_idx is None:
            self._df = 0
        else:
            if self._df is None or line_idx < self._df:
                self._df = line_idx

    def PreScan(self, ls):
        # 打开/新建文件时先粗扫一遍，把"后面才赋值"的名字也认下来，
        # 否则先调用后定义（函数写在文件末尾）会被整片误报成未声明变量
        try:
            self._pvars = _PreScanVars(ls)
        except Exception:
            self._pvars = set()

    def _RebuildVars(self):
        try:
            self._vars = set(self._pvars)
        except Exception:
            self._vars = set()
        nd = self._tk_n
        for k in range(nd):
            d = self._line_defs[k]
            if d:
                self._vars.update(d)

    def _SelRange(self):
        if self.sel_a is None:
            return None
        l1,c1 = self.sel_a
        l2,c2 = self.l, self.c
        if (l2,c2) < (l1,c1):
            l1,c1,l2,c2 = l2,c2,l1,c1
        return (l1,c1,l2,c2)

    def _GetSelText(self):
        r = self._SelRange()
        if r is None:
            return ""
        l1,c1,l2,c2 = r
        ls = self.te.ls
        if l1==l2:
            return ls[l1][c1:c2]
        out = [ls[l1][c1:]]
        for k in range(l1+1,l2):
            out.append(ls[k])
        out.append(ls[l2][:c2])
        return "\n".join(out)

    def _Copy(self):
        global _CLIP
        _CLIP = self._GetSelText()

    def _Cut(self):
        global _CLIP
        r = self._SelRange()
        if r is None:
            return
        _CLIP = self._GetSelText()
        l,c = self.te.Delete(r[0],r[1],r[2],r[3])
        self.sel_a=None
        self._ghost=""
        self.l=l
        self.c=c
        self.mc=c
        self._Dirty(r[0])
        self.change=True

    def _Paste(self):
        global _CLIP
        if not _CLIP:
            return
        l,c = self.te.Insert(self.l,self.c,_CLIP)
        self.sel_a=None
        self._ghost=""
        self.l=l
        self.c=c
        self.mc=c
        self._Dirty()
        self.change=True

    def OnKBE(self,e,d0,d1):
        old_l = self.l
        te = self.te
        l=self.l
        c=self.c
        tdirty=False
        tchg=False
        sx=self.sx
        sy=self.sy
        # Fn 单击切换中英文（按住 Fn 与其他键组合时不触发）
        if self.ime is not None:
            if e == dev.KBE_DOWN:
                if d0 == dev.KSC_FN:
                    self._fn=True
                    self._fnu=False
                elif self._fn:
                    self._fnu=True
            elif e == dev.KBE_UP and d0 == dev.KSC_FN:
                if not self._fnu:
                    self.ime.toggle()
                    tdirty=True
                self._fn=False
        try:
            if e == dev.KBE_DOWN:
                # Ctrl+方向键必须在最前面判断：否则组词状态下会被输入法分支吞掉
                _dg = d1
                if self.ctrl and d1 not in (dev.KV_UP, dev.KV_DOWN, dev.KV_LEFT, dev.KV_RIGHT):
                    if d0 == dev.KSC_SEMI:
                        _dg = dev.KV_UP
                    elif d0 == dev.KSC_FS:
                        _dg = dev.KV_DOWN
                    elif d0 == dev.KSC_COMMA:
                        _dg = dev.KV_LEFT
                    elif d0 == dev.KSC_SLASH:
                        _dg = dev.KV_RIGHT
                if self.ctrl and _dg in (dev.KV_UP, dev.KV_DOWN, dev.KV_LEFT, dev.KV_RIGHT):
                    # 拖动视图，光标不动（一次滚一行 / 一个字宽）
                    self._ghost = ""
                    if self.ime is not None and self.ime.composing():
                        self.ime.reset()
                    if _dg == dev.KV_UP:
                        sy = sy - (self.fh + self.gap)
                    elif _dg == dev.KV_DOWN:
                        sy = sy + (self.fh + self.gap)
                    elif _dg == dev.KV_LEFT:
                        sx = sx - self.fw
                    else:
                        sx = sx + self.fw
                elif d1 == dev.KSC_CTRL:
                    self.ctrl=True
                elif _K_OPT is not None and d1 == _K_OPT:
                    self.opt=True
                elif self.ime is not None and self.ime.composing():
                    # 拼音组词中：Tab 滚动候选高亮，Esc 取消，退格删拼音，回车上屏
                    if d1 == dev.KV_ESC:
                        self.ime.reset()
                        tdirty=True
                    elif d1 == dev.KSC_TAB:
                        if self.ime.cycle(1):
                            tdirty=True
                    elif d1 == dev.KSC_BS:
                        if self.ime.back():
                            tdirty=True
                    elif d1 == dev.KSC_ENTER:
                        _t = self.ime.pick()
                        if _t is None:
                            return True
                        l,c = te.Insert(l,c,_t)
                        self.mc=c
                        tdirty=True
                        tchg=True
                        self.change=True
                    elif d1 in (dev.KV_UP, dev.KV_DOWN, dev.KV_LEFT, dev.KV_RIGHT):
                        self.ime.reset()
                        tdirty=True
                    return True
                elif d1 == dev.KSC_TAB:
                    if self.sel_a:
                        r = self._SelRange()
                        l,c = self.te.Delete(r[0],r[1],r[2],r[3])
                        self.sel_a=None
                    _cmt = False
                    if self._ghost:
                        l,c = te.Insert(l,c,self._ghost)
                        self._ghost=""
                        _cmt = True
                    if not _cmt:
                        i=4 - c%4
                        l,c = te.Insert(l,c," "*i)
                    self.mc=c
                    tdirty=True
                    tchg=True
                    self.change=True
                elif d1 == dev.KSC_BS:
                    if self.sel_a:
                        r = self._SelRange()
                        l,c = self.te.Delete(r[0],r[1],r[2],r[3])
                        self.sel_a=None
                        self._ghost=""
                        tdirty=True
                        tchg=True
                        self.change=True
                    else:
                        self._ghost=""
                        line = te.ls[l]
                        if 0 < c < len(line):
                            left_ch = line[c-1]
                            right_ch = line[c]
                            if left_ch in PAIR_OPEN and PAIR_OPEN[left_ch]==right_ch:
                                l,c = te.Delete(l,c-1, l,c+1)
                                self.mc=c
                                tdirty=True
                                tchg=True
                                self.change=True
                            else:
                                lb,cb = te.CLeft(l,c)
                                if (l,c)!=(lb,cb): self.change=True
                                l,c = te.Delete(lb,cb,l,c)
                                self.mc=c
                                tdirty=True
                                tchg=True
                        else:
                            lb,cb = te.CLeft(l,c)
                            if (l,c)!=(lb,cb): self.change=True
                            l,c = te.Delete(lb,cb,l,c)
                            self.mc=c
                            tdirty=True
                            tchg=True

                elif d1 == dev.KSC_ENTER:
                    if self.sel_a:
                        r = self._SelRange()
                        l,c = self.te.Delete(r[0],r[1],r[2],r[3])
                        self.sel_a=None
                    if self._ghost:
                        l,c = te.Insert(l,c,self._ghost)
                        self._ghost=""
                    cur_line = te.ls[l]
                    ind = _Indent(cur_line)
                    body_part = cur_line.split("#",1)[0].rstrip()
                    if body_part.endswith(":"):
                        new_ind = ind + "    "
                    else:
                        new_ind = ind
                    l,c = te.Insert(l,c,"\n"+new_ind)
                    self.mc=c
                    tdirty=True
                    tchg=True
                    self.change=True

                elif d1 == dev.KV_DEL:
                    if self.sel_a:
                        r = self._SelRange()
                        l,c = self.te.Delete(r[0],r[1],r[2],r[3])
                        self.sel_a=None
                        self._ghost=""
                        tdirty=True
                        tchg=True
                        self.change=True
                    else:
                        self._ghost=""
                        le,ce = te.CRight(l,c)
                        if (l,c)!=(le,ce): self.change=True
                        l,c = te.Delete(l,c,le,ce)
                        self.mc=c
                        tdirty=True
                        tchg=True
                elif d1 == dev.KV_UP:
                    self._ghost=""
                    if self.ctrl:
                        # Ctrl+方向键：拖动视图，不动光标
                        sy = sy - (self.fh + self.gap)
                    else:
                        if self.opt:
                            if self.sel_a is None:
                                self.sel_a = (l,c)
                        else:
                            self.sel_a=None
                        if l>0:
                            l=l-1
                            c=min(self.mc, len(te.ls[l]))
                            tdirty=True
                elif d1 == dev.KV_DOWN:
                    self._ghost=""
                    if self.ctrl:
                        sy = sy + (self.fh + self.gap)
                    else:
                        if self.opt:
                            if self.sel_a is None:
                                self.sel_a = (l,c)
                        else:
                            self.sel_a=None
                        if l+1 < len(te.ls):
                            l=l+1
                            c=min(self.mc, len(te.ls[l]))
                            tdirty=True
                elif d1 == dev.KV_LEFT:
                    self._ghost=""
                    if self.ctrl:
                        sx = sx - self.fw
                    else:
                        if self.opt:
                            if self.sel_a is None:
                                self.sel_a = (l,c)
                        else:
                            self.sel_a=None
                        l,c = te.CLeft(l,c)
                        self.mc=c
                        tdirty=True
                elif d1 == dev.KV_RIGHT:
                    self._ghost=""
                    if self.ctrl:
                        sx = sx + self.fw
                    else:
                        if self.opt:
                            if self.sel_a is None:
                                self.sel_a = (l,c)
                        else:
                            self.sel_a=None
                        l,c = te.CRight(l,c)
                        self.mc=c
                        tdirty=True

            elif e == dev.KBE_UP:
                if d0 == dev.KSC_CTRL:
                    self.ctrl=False
                elif _K_OPT is not None and d0 == _K_OPT:
                    self.opt=False

            elif e == dev.KBE_INPUT:
                if self.ime is not None and self.ime.cn and not self.ctrl:
                    # 中文模式：按键交给输入法（数字键选词由 ime.feed 处理）
                    _out = self.ime.feed(chr(d0))
                    if _out:
                        for _ch in _out:
                            if self.sel_a:
                                r = self._SelRange()
                                l,c = self.te.Delete(r[0],r[1],r[2],r[3])
                                self.sel_a=None
                            l,c = te.Insert(l,c,_ch)
                        self.mc=c
                        tdirty=True
                        tchg=True
                        self.change=True
                    else:
                        tdirty=True
                elif self.ctrl or self.opt:
                    cc = d0
                    if cc==3 or cc==99 or cc==67:
                        self._Copy()
                        return True
                    elif cc==24 or cc==120 or cc==88:
                        self._Cut()
                        l = self.l
                        c = self.c
                        tdirty=True
                        tchg=True
                    elif cc==22 or cc==118 or cc==86:
                        self._Paste()
                        l = self.l
                        c = self.c
                        tdirty=True
                        tchg=True
                    else:
                        return True
                else:
                    ch = chr(d0)
                    cur_line = te.ls[l]
                    if ch in PAIR_CLOSE:
                        if self.sel_a:
                            r = self._SelRange()
                            l,c = self.te.Delete(r[0],r[1],r[2],r[3])
                            self.sel_a=None
                        if self._ghost:
                            l,c = te.Insert(l,c,self._ghost)
                            self._ghost=""
                        if c < len(te.ls[l]) and te.ls[l][c]==ch:
                            l,c = te.CRight(l,c)
                            self.l=l
                            self.c=c
                            self.mc=c
                            tdirty=True
                        else:
                            l,c = te.Insert(l,c,ch)
                            self.mc=c
                            tdirty=True
                            tchg=True
                            self.change=True
                    elif ch in PAIR_OPEN:
                        if self.sel_a:
                            r = self._SelRange()
                            l,c = self.te.Delete(r[0],r[1],r[2],r[3])
                            self.sel_a=None
                        if self._ghost:
                            l,c = te.Insert(l,c,self._ghost)
                            self._ghost=""
                        close_ch = PAIR_OPEN[ch]
                        l,c = te.Insert(l,c, ch+close_ch)
                        l,c = te.CLeft(l,c)
                        self.mc=c
                        tdirty=True
                        tchg=True
                        self.change=True
                    elif _is_alnum(ch) or ch=="_":
                        if self.sel_a:
                            r = self._SelRange()
                            l,c = self.te.Delete(r[0],r[1],r[2],r[3])
                            self.sel_a=None
                        if self._ghost and ch == self._ghost[0]:
                            l,c = te.Insert(l,c,ch)
                            self._ghost = self._ghost[1:]
                        else:
                            l,c = te.Insert(l,c,ch)
                            self._ghost=""
                            nl = te.ls[l]
                            jj = c-1
                            while jj>=0 and (_is_alnum(nl[jj]) or nl[jj]=="_"):
                                jj-=1
                            mem = (jj>=0 and nl[jj]==".")
                            self._ghost = _CompleteAtLine(nl, c, mem, self._vars)
                        self.mc=c
                        tdirty=True
                        tchg=True
                        self.change=True
                    else:
                        if self.sel_a:
                            r = self._SelRange()
                            l,c = self.te.Delete(r[0],r[1],r[2],r[3])
                            self.sel_a=None
                        if self._ghost:
                            l,c = te.Insert(l,c,self._ghost)
                            self._ghost=""
                        l,c = te.Insert(l,c,ch)
                        self.mc=c
                        tdirty=True
                        tchg=True
                        self.change=True

        except Exception as ex:
            _LogErr(ex)
            return TEdit.OnKBE(self,e,d0,d1)

        if tdirty or (sx,sy)!=(self.sx,self.sy):
            if tdirty:
                self.l=l
                self.c=c
                self._UpdateOR()
                sx,sy = self._UpdateCP(sx,sy)
                if tchg:
                    self._Dirty(old_l)
            self._SetScroll(sx,sy)
            return True
        return False

    def ErrCount(self):
        # 统计当前语法检查出的错误条数（每行的错误区间逐个累加）
        n = 0
        try:
            m = self._err_n
            for i in range(m):
                e = self._line_errs[i]
                if e:
                    n += len(e)
        except Exception:
            return 0
        return n

    def ErrStats(self):
        # (各类计数列表, 总数)：问题面板头部实时显示用，带缓存
        s = self._stat
        if s is not None:
            return s
        c = [0] * EK_N
        n = 0
        try:
            m = self._err_n
            for i in range(m):
                e = self._line_errs[i]
                if e:
                    for _a, _b, k in e:
                        c[k] += 1
                        n += 1
        except Exception:
            pass
        s = (c, n)
        self._stat = s
        return s

    def ErrList(self):
        # [(行号, 类别)]，只取每行的第一条，够定位就行
        out = []
        try:
            m = self._err_n
            for i in range(m):
                e = self._line_errs[i]
                if e:
                    out.append((i, e[0][2]))
                    if len(out) >= 200:
                        break
        except Exception:
            pass
        return out

    def CheckAll(self, limit=400):
        # 把整篇（上限 limit 行）都过一遍，打开问题面板/跳转时用
        ls = self.te.ls
        n = len(ls)
        if n > limit:
            n = limit
        if self._tks is None or len(self._tks) != len(ls):
            k = len(ls)
            self._tks = [None] * k
            self._st = [None] * k
            self._tk_n = 0
            self._df = 0
            self._line_errs = [None] * k
            self._line_defs = [None] * k
            self._bd = [None] * k
            self._err_n = 0
            self._RebuildVars()
        while self._tk_n < n:
            k = self._tk_n
            st = self._st[k - 1] if k > 0 else None
            bd = self._bd[k - 1] if (k > 0 and self._bd[k - 1] is not None) else []
            try:
                toks, st2, defs = _HL(ls[k], st, self._vars)
            except Exception:
                toks, st2, defs = [(ls[k], self.cs.fg_en)], st, set()
            self._tks[k] = toks
            self._st[k] = st2
            self._line_defs[k] = defs
            bd2 = list(bd)
            try:
                self._line_errs[k] = _CheckLine(ls[k], toks, bd2, self._vars, st2)
            except Exception:
                self._line_errs[k] = []
            self._bd[k] = bd2
            self._tk_n = k + 1
            self._err_n = self._tk_n
        self._FileCheck(n)
        self._stat = None
        self._ver += 1

    def _AddErr(self, l, a, b, kind):
        # 往某一行追加一条错误（文件级检查用），已存在同位置就不重复加
        if l < 0:
            l = 0
        if l >= len(self._line_errs):
            return
        e = self._line_errs[l]
        if e is None:
            e = []
            self._line_errs[l] = e
        for x in e:
            if x[0] == a and x[2] == kind:
                return
        e.append((a, b, kind))

    def _FileCheck(self, n):
        # 只有逐行检查看不出来的问题：整体括号没闭合、三引号没闭合、
        # 冒号后面该缩进却没缩进（空函数体/空 if）
        ls = self.te.ls
        if n <= 0:
            return
        # 1) 全文跑完还有挂着的括号：报在最后一行对应列
        try:
            bd = self._bd[n - 1]
            if bd and len(bd) > 0:
                o, oc = bd[-1]
                self._AddErr(n - 1, oc, min(oc + 1, max(len(ls[n - 1]), 1)), EK_BRA)
        except Exception:
            pass
        # 2) 三引号数量为奇数：有没闭合的多行字符串，报在末行
        q3a = 0
        q3b = 0
        for s in ls:
            if '"""' in s:
                q3a += s.count('"""')
            if "'''" in s:
                q3b += s.count("'''")
        if n > 0 and ((q3a % 2) == 1 or (q3b % 2) == 1):
            self._AddErr(n - 1, 0, max(len(ls[n - 1]), 1), EK_BRA)
        # 3) 上一行以 : 结尾，下一行却顶格（空循环体/空 def）
        for k in range(n - 1):
            body = ls[k].split("#", 1)[0].rstrip()
            if not body or not body.endswith(":"):
                continue
            j = k + 1
            while j < n and not ls[j].strip():
                j += 1
            if j >= n:
                self._AddErr(k, max(len(body) - 1, 0), len(body), EK_COLON)
                continue
            i1 = len(_Indent(ls[k]))
            i2 = len(_Indent(ls[j]))
            if i2 <= i1:
                self._AddErr(j, 0, max(len(_Indent(ls[j])), 1), EK_IND)

    def SetCursor(self, l, c):
        # 开机恢复用：跳到第 l 行第 c 列，并把视图滚到能看见的位置
        self.GotoLine(l)
        ls = self.te.ls
        if 0 <= l < len(ls):
            c = int(c)
            if c < 0:
                c = 0
            if c > len(ls[l]):
                c = len(ls[l])
            self.l = l
            self.c = c
            self.mc = c
        self._UpdateOR()
        sx, sy = self._UpdateCP(self.sx, self.sy)
        self._SetScroll(sx, sy)
        self._hst = None

    def GotoLine(self, l):
        ls = self.te.ls
        n = len(ls)
        if n <= 0:
            return
        if l < 0:
            l = 0
        elif l >= n:
            l = n - 1
        self.l = l
        self.c = 0
        self.mc = 0
        self.sel_a = None
        self._UpdateOR()
        sx, sy = self._UpdateCP(self.sx, self.sy)
        self._SetScroll(sx, sy)
        self._hst = None
        self._hsig.clear()

    def Draw(self,fb,win):
        if not self.hl:
            try:
                TEdit.Draw(self,fb,win)
            except Exception as ex:
                _LogErr(ex)
            return
        try:
            self._DrawHL(fb,win)
        except Exception as ex:
            _LogErr(ex)
            try:
                TEdit.Draw(self,fb,win)
            except Exception:
                pass

    def _DrawHL(self,fb,win):
        sel = None
        if self.sel_a is not None:
            l1,c1 = self.sel_a
            l2,c2 = self.l, self.c
            if (l2,c2) < (l1,c1):
                l1,c1,l2,c2 = l2,c2,l1,c1
            sel = (l1,c1,l2,c2)
        wx0 = self.x + self.ox
        wx1 = wx0 + self.w - 1
        wy0 = self.y + self.oy
        wy1 = wy0 + self.h -1
        win = win.I(wx0,wy0,wx1,wy1)
        if win is None: return
        fb.Window(win.x0, win.y0, win.x1, win.y1)
        fh = self.fh
        fw = self.fw
        rh = fh + self.gap
        ls = self.te.ls
        n = len(ls)
        nd = len(str(n)) if n>0 else 1
        if nd < 2: nd = 2
        gw = nd * fw
        # 结构签名：滚动位置/行数/行号宽度/窗口尺寸/选择/中英模式变化时才全量重绘，
        # 其余情况逐行比对内容，只重画真正变了的行（打字不再整屏重绘）
        _struct=(self.sy,self.sx,n,nd,self.w,self.h,self.sel_a is None,
                 self.ime is not None and self.ime.cn)
        _full=_struct!=self._hst
        if _full:
            self._hst=_struct
            self._hsig={}
            if self.bg:
                fb.FRect(wx0,wy0,self.w,self.h,self.cs.bg_en)
                fb.FRect(wx0,wy0,gw,self.h,self.cs.bg_dim)
        if self._tks is None or len(self._tks)!=n:
            self._tks = [None]*n
            self._st = [None]*n
            self._tk_n=0
            self._df=0
            self._line_errs = [None]*n
            self._line_defs = [None]*n
            self._bd = [None]*n
            self._err_n=0
            self._vars = set(self._pvars)
        if self._df is not None:
            df = self._df
            if df < self._tk_n:
                for k in range(df,self._tk_n):
                    self._tks[k]=None
                    self._st[k]=None
                self._tk_n=df
            if df < self._err_n:
                for k in range(df,self._err_n):
                    self._line_errs[k]=None
                    self._line_defs[k]=None
                    self._bd[k]=None
                self._err_n=df
            self._df=None
            self._RebuildVars()
        last = min(n-1, (self.sy+self.h-1)//rh)
        while self._tk_n <= last:
            st = self._st[self._tk_n-1] if self._tk_n>0 else None
            bd = self._bd[self._tk_n-1] if (self._tk_n>0 and self._bd[self._tk_n-1] is not None) else []
            try:
                toks, st2, defs = _HL(ls[self._tk_n], st, self._vars)
            except Exception as ex:
                _LogErr(ex)
                toks = [(ls[self._tk_n], self.cs.fg_en)]
                st2 = st
                defs = set()
            self._tks[self._tk_n] = toks
            self._st[self._tk_n] = st2
            self._line_defs[self._tk_n] = defs
            self._tk_n += 1
            bd2 = list(bd)
            try:
                errs = _CheckLine(ls[self._tk_n-1], toks, bd2, self._vars, st2)
            except Exception as ex:
                _LogErr(ex)
                errs = []
            self._line_errs[self._tk_n-1] = errs
            self._bd[self._tk_n-1] = bd2
            self._err_n = self._tk_n
        # ---- C 内核绘制（整块视图一次搞定）----
        if _ne_ready(self.f):
            try:
                if sel is not None:
                    _sl1, _sc1, _sl2, _sc2 = sel
                else:
                    _sl1 = _sl2 = -1
                    _sc1 = _sc2 = 0
                _NE.view(fb, ls, self._tks, self._line_errs,
                         wx0, wy0, self.w, self.h, self.sy, self.sx, gw, rh,
                         self.fh, fw,
                         self.l if self.cursor else -1, self.cx,
                         _sl1, _sc1, _sl2, _sc2,
                         self._ghost if self.cursor else "",
                         self.ry,
                         self.cs.bg_en, self.cs.bg_dim, self.cs.fg_en,
                         _SEL_BG, _GHOST_C, EK_COLOR)
                self._hst = _struct
                self._hsig.clear()
                if self.ime is not None and self.ime.cn:
                    self.DrawIMEBar(fb, wx0, wy0, wx1, wy1)
                fb.Window(win.x0, win.y0, win.x1, win.y1)
                return
            except Exception as ex:
                _LogErr(ex)
        first = max(0, self.sy//rh -1)
        basex = wx0 + gw - self.sx
        basey = wy0 - self.sy
        for i in range(first, last+1):
            py = basey + i*rh
            if py+fh <= wy0 or py>wy1: continue
            _cur=(i==self.l)
            _selr=None
            if sel is not None and sel[0]<=i<=sel[2]:
                _s=sel[1] if i==sel[0] else 0
                _e=sel[3] if i==sel[2] else len(ls[i])
                if _e>_s:
                    _selr=(_s,_e)
            _err=self._line_errs[i] if (i<self._err_n and self._line_errs[i]) else None
            _sig=(ls[i],self._tks[i],_selr,_err,_cur,self.cx if _cur else -1,
                  self._ghost if _cur else "",
                  self.ime.buf if (_cur and self.ime is not None) else None)
            if not _full and self._hsig.get(i)==_sig:
                continue
            _ok=False
            # 无条件清行底：编辑器可能以透明背景构造（bg=False），
            # 不清底的话上一帧的字会和新字叠在一起，看着就是"乱的"
            fb.FRect(wx0+gw,py,self.w-gw,rh,self.cs.bg_en)
            try:
                num = str(i+1)
                fb.Text(self.f, num, wx0+gw-len(num)*fw, py, self.cs.fg_en)
                x=basex
                if sel is not None and sel[0] <= i <= sel[2]:
                    s = sel[1] if i==sel[0] else 0
                    e = sel[3] if i==sel[2] else len(ls[i])
                    if e>s:
                        bx = x + cjktext.width(ls[i][:s])
                        bw = cjktext.width(ls[i][s:e])
                        if bx+bw > wx0 and bx < wx1:
                            bx0 = bx if bx>wx0 else wx0
                            bx1 = bx+bw if bx+bw<wx1 else wx1
                            if bx1>bx0:
                                fb.FRect(bx0, py, bx1-bx0, fh, _SEL_BG)
                errs = self._line_errs[i] if (i < self._err_n and self._line_errs[i]) else None
                if errs:
                    for _er in errs:
                        # 错误区间是 (start, end, kind)；兼容旧的 2 元组
                        s, e = _er[0], _er[1]
                        kind = _er[2] if len(_er) > 2 else 0
                        _ec = EK_COLOR[kind] if 0 <= kind < EK_N else _ERR_BG
                        bx = x + cjktext.width(ls[i][:s])
                        bw = cjktext.width(ls[i][s:e])
                        if bw <= 0:
                            bw = fw
                        if bx+bw > wx0 and bx < wx1:
                            bx0 = bx if bx>wx0 else wx0
                            bx1 = bx+bw if bx+bw<wx1 else wx1
                            if bx1>bx0:
                                # 分类报错：底部 2px 彩色下划线，不再整块染红
                                fb.FRect(bx0, py + fh - 2, bx1-bx0, 2, _ec)
                # 逐 token 绘制：ASCII 8px / 中文 16px 混排，
                # 越界部分交给 fb 的窗口裁剪，不再手动按字符截断
                _tks=self._tks[i]
                if _tks:
                    for t,c in _tks:
                        if not t:
                            continue
                        tw=cjktext.width(t)
                        if x+tw <= wx0 or x >= wx1:
                            x += tw
                            continue
                        cjktext.draw(fb, t, x, py, c)
                        x += tw
                else:
                    # 中文行（分词短路）或 token 还没算到这一行：
                    # 整行一次画，宽度和顺序都由字符迭代决定，不碰字节索引
                    cjktext.draw(fb, ls[i], basex, py, self.cs.fg_en)
                _ok=True
            except Exception as err:
                _LogErr(err)
            if not _ok:
                # 高亮绘制失败也要保证整行可见（中文只有中文字库画得出来）
                try:
                    cjktext.draw(fb, ls[i], basex, py, self.cs.fg_en)
                    _ok=True
                except Exception:
                    pass
            if _ok:
                self._hsig[i]=_sig
        if self.ry:
            fb.VLine(wx1, wy0, self.h, self.cs.bg_en)
            sb_h = max(round(self.h*self.h/(self.ry+self.h)),1)
            sb_o = round(self.sy/self.ry*(self.h-sb_h))
            fb.VLine(wx1, wy0+sb_o, sb_h, self.cs.fg_en)
        if self.cursor:
            fb.VLine(wx0+gw+self.cx-self.sx, wy0+self.cy-self.sy, self.fh, self.cs.fg_en)
            if self._ghost:
                gy = wy0 + self.cy - self.sy
                if gy+fh > wy0 and gy <= wy1:
                    gx = wx0 + gw + self.cx - self.sx
                    if gx+len(self._ghost)*fw > wx0 and gx < wx1:
                        fb.Text(self.f, self._ghost, gx, gy, _GHOST_C)
        if self.ime is not None and self.ime.cn:
            self.DrawIMEBar(fb,wx0,wy0,wx1,wy1)
        fb.Window(win.x0,win.y0,win.x1,win.y1)

def _OnEditorBtn(args):
    args[0].OnBtn(args[1])

class SHEditor:
    def __init__(self,x,y,w,h,cs,f,on_exit):
        self.mode=0
        self.te = SHEdit(x,y,w,h,cs,f,True,True)
        self.te._fn=False
        self.te._fnu=False
        self.path=None
        self.on_exit=on_exit
        self.p=None
        self.t_path = TBox(x,y,w,h,cs,f,False)
        self.t_path.SetEnable(False)
        self.t_path.SetText(self._PathText())
        self.b_save_as = UIBtn(x,y,w,h,2,cs,f,"Save As...", _OnEditorBtn, (self,"save_as"))
        self.ui_menu = UIList(x,y,w,h,cs)
        self.ui_menu.SetChildren([
            self.t_path,
            UIBtn(x,y,w,h,2,cs,f,"Back",_OnEditorBtn,(self,"back")),
            UIBtn(x,y,w,h,2,cs,f,"Save",_OnEditorBtn,(self,"save")),
            self.b_save_as,
            UIBtn(x,y,w,h,2,cs,f,"Exit",_OnEditorBtn,(self,"exit"))
        ])
        self.ui_path = UIList(x,y,w,h,cs)
        t=TBox(x,y,w,h,cs,f,False)
        t.SetText("Save to...")
        t.SetEnable(False)
        self.tle_path = TLEdit(x,y,w,h,2,cs,f)
        self.ui_path.SetChildren([
            t, self.tle_path,
            UIBtn(x,y,w,h,2,cs,f,"OK",_OnEditorBtn,(self,"ok")),
            UIBtn(x,y,w,h,2,cs,f,"Cancel",_OnEditorBtn,(self,"cancel"))
        ])
        t=TBox(x,y,w,h,cs,f,False)
        t.SetText("Unsave change will be discarded, proceed?")
        t.SetEnable(False)
        self.ui_quest = UIList(x,y,w,h,cs)
        self.ui_quest.SetChildren([
            t,
            UIBtn(x,y,w,h,2,cs,f,"Yes",_OnEditorBtn,(self,"yes")),
            UIBtn(x,y,w,h,2,cs,f,"No",_OnEditorBtn,(self,"no"))
        ])
        self.ui_error = UIList(x,y,w,h,cs)
        self.t_error = TBox(x,y,w,h,cs,f,False)
        self.t_error.SetEnable(False)
        self.ui_error.SetChildren([
            self.t_error,
            UIBtn(x,y,w,h,2,cs,f,"OK",_OnEditorBtn,(self,"ok"))
        ])

    def _PathText(self):
        ret = self.path if self.path else "[New]"
        if self.te.change: ret += "*"
        return ret

    def _DefPath(self):
        try:
            if os.stat("/sd")[0] & 0x4000: return "/sd/"
        except OSError: pass
        return os.getcwd()

    def _SetMode(self,mode):
        if mode == self.mode: return
        self.mode = mode
        if mode == 1:
            self.ui_menu.SetSelected(1)
            self.t_path.SetText(self._PathText())
        elif mode == 2:
            self.ui_path.SetSelected(1)
            if self.path:
                self.tle_path.SetText(self.path)
            else:
                self.tle_path.SetText(self._DefPath())
        # 菜单/路径框画在同一块常驻帧缓冲上，回到编辑时必须全量重画，
        # 否则残留的菜单像素会被当成编辑器内容（缺一块/半屏错乱）
        _ResetPaint(self.te)
        if self.p is not None and hasattr(self.p,'fb') and self.p.fb is not None:
            try:
                self.p.fb.Fill(self.cs.bg_en)
            except Exception:
                pass
            self.p.fb.full=True

    def Open(self,path):
        self.Clear()
        f=open(path,"r")
        lines=[]
        ll = f.readlines()
        for L in ll:
            lines.append(L.rstrip("\n"))
        f.close()
        self.te.te.ls[:] = lines
        self.te.ToBegin()
        self.path = path
        self.te.change = False
        self.te.SetHL(path.lower().endswith(".py"))
        dev.clean()

    def Save(self,path):
        try:
            with open(path,"w") as f:
                for line in self.te.te.ls:
                    f.write(line+"\n")
            self.te.change=False
            self.path=path
            self.t_path.SetText(self._PathText())
            dev.clean()
            return True
        except Exception as e:
            self.t_error.SetText(str(e))
            return False

    def Clear(self):
        self.path=None
        self.te.Clear()
        self.te.sel_a=None
        self.te._ghost=""
        self.te.change=False
        self.te._Dirty()
        self.ui_menu.children[0].SetText(self._PathText())
        dev.clean()

    def OnBtn(self,btn):
        if self.mode ==0: return
        elif self.mode ==1:
            if btn=="back": self._SetMode(0)
            elif btn=="save":
                if self.path:
                    if self.Save(self.path): self._SetMode(0)
                    else: self._SetMode(4)
                else:
                    self._SetMode(2)
            elif btn=="save_as": self._SetMode(2)
            elif btn=="exit":
                if self.te.change: self._SetMode(3)
                else:
                    self.Clear()
                    self._SetMode(0)
                    self.on_exit()
        elif self.mode ==2:
            if btn=="ok":
                if self.Save(self.tle_path.GetText()): self._SetMode(0)
                else: self._SetMode(4)
            elif btn=="cancel": self._SetMode(0)
        elif self.mode ==3:
            if btn=="yes":
                self.Clear()
                self._SetMode(0)
                self.on_exit()
            elif btn=="no": self._SetMode(0)
        else:
            self._SetMode(0)
        if self.p: self.p.OnCChange()

    def SetBox(self,x,y,w,h):
        self.te.SetBox(x,y,w,h)
        self.ui_menu.SetBox(x,y,w,h)
        self.ui_path.SetBox(x,y,w,h)
        self.ui_quest.SetBox(x,y,w,h)
        self.ui_error.SetBox(x,y,w,h)

    def Draw(self,fb,win):
        if self.mode ==0: self.te.Draw(fb,win)
        elif self.mode ==1: self.ui_menu.Draw(fb,win)
        elif self.mode ==2: self.ui_path.Draw(fb,win)
        elif self.mode ==3: self.ui_quest.Draw(fb,win)
        else: self.ui_error.Draw(fb,win)

    def OnKBE(self,e,d0,d1):
        if self.mode ==0:
            if e == dev.KBE_INPUT and self.te.ctrl:
                cc=d0
                if cc==19 or cc==115 or cc==83:
                    # Ctrl+S：保存（无文件名时弹 Save As）
                    self.te._ghost=""
                    if self.path:
                        if not self.Save(self.path):
                            self._SetMode(4)
                    else:
                        self._SetMode(2)
                    return True
                elif cc==14 or cc==110 or cc==78:
                    # Ctrl+N：新建空白文档
                    self.Clear()
                    return True
            if e == dev.KBE_DOWN and d1 == dev.KV_ESC:
                if self.te.ime is not None and self.te.ime.composing():
                    return self.te.OnKBE(e,d0,d1)
                self._SetMode(1)
                return True
            return self.te.OnKBE(e,d0,d1)
        elif self.mode ==1:
            return self.ui_menu.OnKBE(e,d0,d1)
        elif self.mode ==2:
            return self.ui_path.OnKBE(e,d0,d1)
        elif self.mode ==3:
            return self.ui_quest.OnKBE(e,d0,d1)
        else:
            return self.ui_error.OnKBE(e,d0,d1)

# 兼容 shell.py 的调用方式：Editor.Editor(...)
Editor = SHEditor
