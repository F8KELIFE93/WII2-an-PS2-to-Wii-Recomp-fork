cmake_minimum_required(VERSION 3.20)
project(ps2wii_eerecomp LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

set(PS2NR_ROOT "${CMAKE_CURRENT_LIST_DIR}/../../third_party/ps2-native-recomp")

add_executable(eerecomp
    "${PS2NR_ROOT}/recomp/main.cpp"
    "${PS2NR_ROOT}/recomp/analysis.cpp"
    "${PS2NR_ROOT}/recomp/codegen.cpp"
    "${PS2NR_ROOT}/recomp/eerecomp_gen.cpp"
    "${PS2NR_ROOT}/recomp/elf.cpp"
    "${PS2NR_ROOT}/recomp/r5900.cpp"
    "${PS2NR_ROOT}/recomp/snr2.cpp"
    "${PS2NR_ROOT}/runtime/src/os.cpp"
)

target_include_directories(eerecomp PRIVATE
    "${PS2NR_ROOT}/runtime/include"
    "${PS2NR_ROOT}/runtime/src"
    "${PS2NR_ROOT}/recomp"
)

if(WIN32)
    target_link_libraries(eerecomp PRIVATE shell32)
endif()
