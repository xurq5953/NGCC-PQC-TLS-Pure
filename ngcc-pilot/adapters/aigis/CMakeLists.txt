# Configure with add_subdirectory(adapters/aigis) from the pilot root.
# The Python preparation step copies read-only upstream sources and applies
# the spec-checked patch; it never compiles during configure.
find_package(Python3 COMPONENTS Interpreter REQUIRED)
get_filename_component(NGCC_PILOT_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
execute_process(
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/build.py" --prepare-only
    RESULT_VARIABLE AIGIS_PREPARE_STATUS
    OUTPUT_VARIABLE AIGIS_PREPARE_OUTPUT
    ERROR_VARIABLE AIGIS_PREPARE_ERROR)
if(NOT AIGIS_PREPARE_STATUS EQUAL 0)
    message(FATAL_ERROR "Aigis staging failed: ${AIGIS_PREPARE_ERROR}")
endif()

set(AIGIS_SIG_FILES sign.c polyvec.c packing.c poly.c reduce.c ntt.c
    rounding.c fips202.c hashkdf.c pspm.c)
set(AIGIS_ENC_FILES cbd.c fips202.c poly.c reduce.c precomp.c ntt.c
    polyvec.c owcpa.c kem.c verify.c hashkdf.c gen_a.c pack.c)

foreach(kind IN ITEMS sig enc)
    if(kind STREQUAL "sig")
        set(upstream_files ${AIGIS_SIG_FILES})
    else()
        set(upstream_files ${AIGIS_ENC_FILES})
    endif()
    set(stage "${CMAKE_CURRENT_SOURCE_DIR}/build/${kind}-source")
    set(sources "${CMAKE_CURRENT_SOURCE_DIR}/${kind}_adapter.c"
        "${CMAKE_CURRENT_SOURCE_DIR}/os_random.c")
    foreach(filename IN LISTS upstream_files)
        list(APPEND sources "${stage}/${filename}")
    endforeach()
    set(target "ngcc_aigis_${kind}_i")
    add_library(${target} SHARED ${sources})
    target_compile_features(${target} PRIVATE c_std_11)
    target_compile_definitions(${target} PRIVATE PARAMS=1 USE_SHA3)
    if(kind STREQUAL "enc")
        target_compile_definitions(${target} PRIVATE NGCC_AIGIS_ENC)
    endif()
    target_include_directories(${target} PRIVATE "${NGCC_PILOT_ROOT}/include"
        "${CMAKE_CURRENT_SOURCE_DIR}" "${stage}")
    target_compile_options(${target} PRIVATE -O3 -fomit-frame-pointer -march=native
        -mno-avx512f -fPIC -fvisibility=hidden -Wall -Wextra)
    target_link_options(${target} PRIVATE -Wl,--no-undefined
        "-Wl,--version-script=${CMAKE_CURRENT_SOURCE_DIR}/exports_${kind}.map")
    set_target_properties(${target} PROPERTIES C_VISIBILITY_PRESET hidden
        POSITION_INDEPENDENT_CODE ON
        LIBRARY_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/build"
        LINK_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/exports_${kind}.map")
endforeach()
