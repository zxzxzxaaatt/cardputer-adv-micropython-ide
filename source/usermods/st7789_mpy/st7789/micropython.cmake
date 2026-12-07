# ST7789 驱动（ Russ Hughes 原版 + 本项目 framebuffer/polygon 扩展 ）
add_library(usermod_st7789 INTERFACE)

target_sources(usermod_st7789 INTERFACE
    ${CMAKE_CURRENT_LIST_DIR}/st7789.c
    ${CMAKE_CURRENT_LIST_DIR}/fb.c
    ${CMAKE_CURRENT_LIST_DIR}/polygon.c
    ${CMAKE_CURRENT_LIST_DIR}/mpfile.c
    ${CMAKE_CURRENT_LIST_DIR}/jpg/tjpgd565.c
    ${CMAKE_CURRENT_LIST_DIR}/png/pngle.c
    ${CMAKE_CURRENT_LIST_DIR}/png/miniz.c)

target_include_directories(usermod_st7789 INTERFACE
    ${CMAKE_CURRENT_LIST_DIR})

target_link_libraries(usermod INTERFACE usermod_st7789)
