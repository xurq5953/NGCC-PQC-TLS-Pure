# Frozen source, isolated symbols, generic x86-64 with vectorization disabled.
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/external/pqmagic-aigis-sig/adapter.c")
  set(PQMAGIC_SOURCE "${CMAKE_CURRENT_SOURCE_DIR}/../.runtime/upstream/pqmagic")
  set(AIGIS_SOURCE "${PQMAGIC_SOURCE}/sig/aigis-sig/std")
  add_library(pqfin_aigis_source STATIC
    "${AIGIS_SOURCE}/sign.c" "${AIGIS_SOURCE}/polyvec.c"
    "${AIGIS_SOURCE}/packing.c" "${AIGIS_SOURCE}/poly.c"
    "${AIGIS_SOURCE}/reduce.c" "${AIGIS_SOURCE}/ntt.c"
    "${AIGIS_SOURCE}/rounding.c"
    "${PQMAGIC_SOURCE}/hash/sm3/x86-64/sm3.c"
    "${PQMAGIC_SOURCE}/hash/sm3/sm3_extended.c")
  target_include_directories(pqfin_aigis_source PUBLIC "${PQMAGIC_SOURCE}" "${PQMAGIC_SOURCE}/include" "${AIGIS_SOURCE}")
  target_compile_definitions(pqfin_aigis_source PRIVATE AIGIS_SIG_MODE=2 malloc=pqmagic_checked_malloc free=pqmagic_checked_free)
  target_compile_options(pqfin_aigis_source PRIVATE -O2)
  if(APPLE)
    target_compile_options(pqfin_aigis_source PRIVATE -fno-vectorize -fno-slp-vectorize)
  elseif(CMAKE_SYSTEM_PROCESSOR MATCHES "^(x86_64|AMD64)$")
    target_compile_options(pqfin_aigis_source PRIVATE -march=x86-64 -mtune=generic -fno-tree-vectorize -fno-tree-slp-vectorize)
  else()
    target_compile_options(pqfin_aigis_source PRIVATE -fno-tree-vectorize -fno-tree-slp-vectorize)
  endif()
  add_library(pqfin_aigis_adapter STATIC external/pqmagic-aigis-sig/adapter.c external/pqmagic-aigis-sig/runtime_shim.c)
  target_include_directories(pqfin_aigis_adapter PRIVATE "${PQFIN_PREFIX}/include")
  target_compile_definitions(pqfin_aigis_adapter PRIVATE AIGIS_SIG_MODE=2)
  target_link_libraries(pqfin_aigis_adapter PUBLIC pqfin_common pqfin_aigis_source "${PQFIN_CRYPTO}")
  add_executable(pqfin-aigis-native core/main.c core/files.c external/pqmagic-aigis-sig/registry.c)
  target_compile_definitions(pqfin-aigis-native PRIVATE PQFIN_RUNTIME_ROOT="${PQFIN_RUNTIME_ROOT}")
  target_include_directories(pqfin-aigis-native PRIVATE "${PQFIN_PREFIX}/include")
  target_link_libraries(pqfin-aigis-native PRIVATE pqfin_aigis_adapter)
  set_target_properties(pqfin-aigis-native PROPERTIES BUILD_RPATH "${PQFIN_PREFIX}/lib")
  if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/../tests/native/expansion/aigis/test_adapter.c")
    add_executable(pqfin-aigis-test ../tests/native/expansion/aigis/test_adapter.c)
    target_link_libraries(pqfin-aigis-test PRIVATE pqfin_aigis_adapter)
    set_target_properties(pqfin-aigis-test PROPERTIES BUILD_RPATH "${PQFIN_PREFIX}/lib")
  endif()
endif()
