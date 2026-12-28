cmake_minimum_required(VERSION 3.22)
project(p2pxiv_catalog LANGUAGES C CXX)
include(CTest)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# 供給元の固定バージョンだけをビルドフォルダーに取得する。実行時に通信しない。
set(deps "${CMAKE_CURRENT_BINARY_DIR}/deps")
file(MAKE_DIRECTORY "${deps}/nlohmann")
function(fetch_checked file url sha)
  file(DOWNLOAD "${url}" "${deps}/${file}"
       EXPECTED_HASH "SHA256=${sha}" TLS_VERIFY ON TIMEOUT 90)
endfunction()

# nlohmann/json 3.12.0 (MIT)
set(json_base "https://raw.githubusercontent.com/nlohmann/json/v3.12.0")
fetch_checked(nlohmann/json.hpp "${json_base}/single_include/nlohmann/json.hpp"
  aaf127c04cb31c406e5b04a63f1ae89369fccde6d8fa7cdda1ed4f32dfc5de63)
fetch_checked(json-LICENSE.txt "${json_base}/LICENSE.MIT"
  46a65cffd1ea955132d95a8dd921640714a8d6b537d2e4e482d31145ae95b603)

# zlib 1.3.2 (zlib License)。展開と CRC に必要なソースのみを静的リンクする。
fetch_checked(zlib.tar.gz "https://codeload.github.com/madler/zlib/tar.gz/refs/tags/v1.3.2"
  b99a0b86c0ba9360ec7e78c4f1e43b1cbdf1e6936c8fa0f6835c0cd694a495a1)
file(ARCHIVE_EXTRACT INPUT "${deps}/zlib.tar.gz" DESTINATION "${deps}")
set(z "${deps}/zlib-1.3.2")
configure_file("${z}/LICENSE" "${deps}/zlib-LICENSE.txt" COPYONLY)
add_library(catalog_zlib STATIC "${z}/adler32.c" "${z}/crc32.c" "${z}/inffast.c"
  "${z}/inflate.c" "${z}/inftrees.c" "${z}/zutil.c")
target_include_directories(catalog_zlib SYSTEM PUBLIC "${z}")

add_library(catalog_core STATIC catalog.cpp)
target_include_directories(catalog_core SYSTEM PRIVATE "${deps}")
target_link_libraries(catalog_core PUBLIC catalog_zlib)
add_executable(p2pxiv-catalog main.cpp)
target_link_libraries(p2pxiv-catalog PRIVATE catalog_core)
if(MINGW)
  target_link_options(p2pxiv-catalog PRIVATE -static)
endif()
if(MSVC)
  target_compile_options(catalog_core PRIVATE /utf-8 /W4)
else()
  target_compile_options(catalog_core PRIVATE -Wall -Wextra -Wpedantic)
endif()

if(BUILD_TESTING)
  add_executable(catalog-tests tests.cpp)
  target_include_directories(catalog-tests SYSTEM PRIVATE "${deps}")
  target_link_libraries(catalog-tests PRIVATE catalog_core)
  if(MSVC)
    target_compile_options(catalog-tests PRIVATE /utf-8)
  else()
    target_compile_options(catalog-tests PRIVATE -O0)
  endif()
  add_test(NAME native-catalog COMMAND catalog-tests)
endif()
install(TARGETS p2pxiv-catalog RUNTIME DESTINATION bin)
install(FILES "${deps}/json-LICENSE.txt" "${deps}/zlib-LICENSE.txt" DESTINATION share/p2pxiv-catalog)
