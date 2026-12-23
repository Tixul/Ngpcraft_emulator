cmake_minimum_required(VERSION 3.16)

# NgpCraft for Nintendo Switch homebrew (custom firmware), WITHOUT RetroArch.
# A small SDL2 + libnx shell (src/main.cpp) drives the libretro core source
# (../libretro/libretro/libretro.cpp) directly, so every core fix reaches this
# build with nothing copied. Configure with devkitPro's Switch toolchain:
#   cmake -S switch -B switch/build -DCMAKE_TOOLCHAIN_FILE=$DEVKITPRO/cmake/Switch.cmake
project(ngpcraft_switch LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()

set(ROOT "${CMAKE_CURRENT_SOURCE_DIR}/..")
set(CORE_DIR "${ROOT}/cpp")
set(LIBRETRO_DIR "${ROOT}/libretro")

set(NGPCRAFT_HLE_BIOS "${ROOT}/hle_bios/bios_hle.bin")
set(NGPCRAFT_HLE_HEADER "${CMAKE_CURRENT_BINARY_DIR}/generated/bios_hle_data.hpp")
add_custom_command(
    OUTPUT "${NGPCRAFT_HLE_HEADER}"
    COMMAND "${CMAKE_COMMAND}"
            "-DINPUT=${NGPCRAFT_HLE_BIOS}"
            "-DOUTPUT=${NGPCRAFT_HLE_HEADER}"
            -P "${LIBRETRO_DIR}/cmake/embed_bios.cmake"
    DEPENDS "${NGPCRAFT_HLE_BIOS}" "${LIBRETRO_DIR}/cmake/embed_bios.cmake"
    COMMENT "Embedding clean-room HLE BIOS"
    VERBATIM)

# The interface's translations (switch/lang/*.json), keyed on the English text.
file(GLOB NGPCRAFT_LANG_FILES CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/lang/*.json")
set(NGPCRAFT_LANG_HEADER "${CMAKE_CURRENT_BINARY_DIR}/generated/lang_data.hpp")
add_custom_command(
    OUTPUT "${NGPCRAFT_LANG_HEADER}"
    COMMAND "${CMAKE_COMMAND}"
            "-DLANG_DIR=${CMAKE_CURRENT_SOURCE_DIR}/lang"
            "-DOUTPUT=${NGPCRAFT_LANG_HEADER}"
            -P "${CMAKE_CURRENT_SOURCE_DIR}/cmake/embed_lang.cmake"
    DEPENDS ${NGPCRAFT_LANG_FILES} "${CMAKE_CURRENT_SOURCE_DIR}/cmake/embed_lang.cmake"
    COMMENT "Embedding interface translations"
    VERBATIM)

add_executable(ngpcraft
    src/main.cpp
    "${NGPCRAFT_LANG_HEADER}"
    "${LIBRETRO_DIR}/libretro/libretro.cpp"
    "${NGPCRAFT_HLE_HEADER}"
    "${CORE_DIR}/src/core.cpp"
    "${CORE_DIR}/src/memory.cpp"
    "${CORE_DIR}/src/execute.cpp"
    "${CORE_DIR}/src/mem_family.cpp"
    "${CORE_DIR}/src/reg_family.cpp"
    "${CORE_DIR}/src/z80.cpp"
    "${CORE_DIR}/src/apu.cpp"
    "${CORE_DIR}/src/render.cpp")

target_include_directories(ngpcraft PRIVATE
    "${LIBRETRO_DIR}/libretro"
    "${CMAKE_CURRENT_BINARY_DIR}/generated"
    "${CORE_DIR}/include"
    "${CORE_DIR}/src")

target_compile_definitions(ngpcraft PRIVATE NGPC_LIBRETRO=1)
target_compile_options(ngpcraft PRIVATE -O3 -Wall -Wno-unused-parameter)
# cable_link.hpp uses select()/fd_set; glibc pulls <sys/select.h> in through
# <sys/socket.h>, libnx's newlib does not. Forced here so the shared file stays as is.
set_source_files_properties("${LIBRETRO_DIR}/libretro/libretro.cpp"
    PROPERTIES COMPILE_OPTIONS "-include;sys/select.h")

find_package(PkgConfig REQUIRED)
pkg_check_modules(SDL2 REQUIRED IMPORTED_TARGET sdl2 SDL2_ttf SDL2_image)
target_link_libraries(ngpcraft PRIVATE PkgConfig::SDL2)

nx_generate_nacp(ngpcraft.nacp
    NAME "NgpCraft"
    AUTHOR "Tixul"
    VERSION "0.1")

nx_create_nro(ngpcraft
    NACP ngpcraft.nacp
    ICON "${CMAKE_CURRENT_SOURCE_DIR}/icon.jpg")
