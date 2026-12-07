# mp3dec: MP3 解码 + I2S 输出 usermod (minimp3 + 独立解码任务)
# 只有 Python 端 import mp3dec 并 init() 时才占用运行资源；
# 未打开播放器时此模块只是被链接进来，不占堆、不占 CPU。
add_library(usermod_mp3dec INTERFACE)

target_sources(usermod_mp3dec INTERFACE
    ${CMAKE_CURRENT_LIST_DIR}/modmp3dec.c)

target_include_directories(usermod_mp3dec INTERFACE
    ${CMAKE_CURRENT_LIST_DIR})

target_link_libraries(usermod INTERFACE usermod_mp3dec)
