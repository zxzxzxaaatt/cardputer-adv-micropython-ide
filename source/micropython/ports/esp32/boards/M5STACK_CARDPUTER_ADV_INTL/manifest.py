# International (English-only) build of ShellMicroPythonShell.
# Freezes modules_intl: every UI string is English and the Pinyin IME
# (ime.py + pydata.py) is intentionally absent, so no Chinese input method
# is compiled in and the pinyin dictionary costs no flash/RAM.
freeze("$(PORT_DIR)/modules_intl")
include("$(MPY_DIR)/extmod/asyncio")
