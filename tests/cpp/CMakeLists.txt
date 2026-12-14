cmake_minimum_required(VERSION 3.21)
project(CanMVOpenMVProductionTests LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

find_package(Qt6 REQUIRED COMPONENTS Core Gui Widgets Test SerialPort Network)

set(OPENMV_SRC_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../qt-creator/src/plugins/openmv")

# Compile the real production transport, IO parser/mailbox and decoder sources
# against a fake transport/device. OPENMV_TESTING only enables the test-only
# decode-delay hook; it is never defined by the production plugin build.
add_library(openmv_production STATIC
    "${OPENMV_SRC_DIR}/openmvpluginserialport.cpp"
    "${OPENMV_SRC_DIR}/openmvpluginserialport.h"
    "${OPENMV_SRC_DIR}/openmvpluginio.cpp"
    "${OPENMV_SRC_DIR}/openmvpluginio.h"
    "${OPENMV_SRC_DIR}/openmvpluginshutdown.cpp"
    "${OPENMV_SRC_DIR}/openmvpluginshutdown.h"
    "${OPENMV_SRC_DIR}/openmvconnectopenflow.cpp"
    "${OPENMV_SRC_DIR}/openmvconnectopenflow.h"
    "${OPENMV_SRC_DIR}/tools/myqserialportinfo.cpp"
    "${OPENMV_SRC_DIR}/tools/myqserialportinfo.h"
)
target_compile_definitions(openmv_production PUBLIC OPENMV_TESTING)
target_include_directories(openmv_production PUBLIC
    "${OPENMV_SRC_DIR}"
    "${OPENMV_SRC_DIR}/tools"
    "${CMAKE_CURRENT_SOURCE_DIR}/stubs"
)
target_link_libraries(openmv_production PUBLIC
    Qt6::Core
    Qt6::Gui
    Qt6::Widgets
    Qt6::SerialPort
    Qt6::Network
)

add_executable(tst_openmv_production
    tst_openmv_production.cpp
    fakes/fakeiotransport.cpp
    fakes/fakeiotransport.h
    fakes/fakeserialdevice.cpp
    fakes/fakeserialdevice.h
)
target_link_libraries(tst_openmv_production PRIVATE
    openmv_production
    Qt6::Test
)

enable_testing()
add_test(NAME tst_openmv_production COMMAND tst_openmv_production)
