cmake_minimum_required(VERSION 3.22)
project(xumi_xray_check LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
find_package(absl CONFIG REQUIRED)
find_package(gflags CONFIG REQUIRED)
find_package(yaml-cpp CONFIG REQUIRED)

# Keep X-Ray's own library source and link list. Its top-level project
# otherwise configures several vendored projects and unrelated tools.
add_subdirectory("${PRJXRAY}/lib" xray-lib)
target_compile_options(libprjxray PRIVATE -include cstdint)
add_executable(bitread "${PRJXRAY}/tools/bitread.cc")
target_link_libraries(bitread PRIVATE absl::optional absl::strings gflags libprjxray)
