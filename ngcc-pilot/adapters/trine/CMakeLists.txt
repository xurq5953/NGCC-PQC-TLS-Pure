set(TRINE_UPSTREAM "${CMAKE_CURRENT_SOURCE_DIR}/../../upstream/TRINE/Implementations/Reference_Implementation/TRINE-128-balanced")
set(TRINE_SOURCES
    trine.c util.c field.c matrixmod.c matrixelim.c triform.c canonical.c
    corank1.c trine_expand.c trine_codec.c bitstream.c hashkdf.c fips202.c)
list(TRANSFORM TRINE_SOURCES PREPEND "${TRINE_UPSTREAM}/")
add_library(ngcc_trine SHARED adapter.c randombytes_os.c ${TRINE_SOURCES})
target_include_directories(ngcc_trine PRIVATE "${TRINE_UPSTREAM}" "${TRINE_UPSTREAM}/iccs" "${CMAKE_CURRENT_SOURCE_DIR}/../../include")
target_compile_definitions(ngcc_trine PRIVATE PARAMS=1 USE_SHA3)
target_compile_options(ngcc_trine PRIVATE -O3 -fomit-frame-pointer -march=native -mno-avx512f -fPIC -fvisibility=hidden)
target_link_options(ngcc_trine PRIVATE "-Wl,--version-script=${CMAKE_CURRENT_SOURCE_DIR}/exports.map" -Wl,--no-undefined)
set_target_properties(ngcc_trine PROPERTIES LIBRARY_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/../../build/modules")
