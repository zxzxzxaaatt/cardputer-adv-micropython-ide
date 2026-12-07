# nekoedit: C 绘制内核（编辑器视图 / 输入法候选条）
add_library(usermod_nekoedit INTERFACE)

target_sources(usermod_nekoedit INTERFACE
    ${CMAKE_CURRENT_LIST_DIR}/modnekoedit.c)

# fb.h 来自 st7789 组件（同一个固件里，类型布局共享）
target_include_directories(usermod_nekoedit INTERFACE
    ${CMAKE_CURRENT_LIST_DIR}
    ${CMAKE_CURRENT_LIST_DIR}/../st7789_mpy/st7789)

target_link_libraries(usermod INTERFACE usermod_nekoedit)
