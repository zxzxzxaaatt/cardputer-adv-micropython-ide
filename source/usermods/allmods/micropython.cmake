# 顶层 USER_C_MODULES：把各子模块合成一个入口
include(${CMAKE_CURRENT_LIST_DIR}/../st7789_mpy/st7789/micropython.cmake)
# nekoedit 必须留在编译里：MP_REGISTER_MODULE 会把它写进 MicroPython 的
# 内建模块表，摘掉会导致链接期 undefined reference。是否调用由 Python 端
# Editor.py / Text.py 的 _USE_C_DRAW 开关决定（默认 False = 纯 Python 绘制）。
include(${CMAKE_CURRENT_LIST_DIR}/../nekoedit/micropython.cmake)
# MP3 解码 usermod 已整体移除（音频不做，改由「模拟终端」承担终端功能）。
# 源码保留在 usermods/mp3player/，需要时可取消注释接回编译。
# include(${CMAKE_CURRENT_LIST_DIR}/../mp3player/micropython.cmake)
