cmake_minimum_required(VERSION 3.21)
project(PhotoShelfCpp VERSION 0.58.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
set(CMAKE_AUTORCC ON)
set(CMAKE_AUTOUIC ON)

find_package(Qt6 REQUIRED COMPONENTS Widgets Sql Concurrent Network)
find_package(OpenCV QUIET)

add_executable(PhotoShelf WIN32
    src/main.cpp
    src/Models.h
    src/Database.h
    src/Database.cpp
    src/ThumbCache.h
    src/ThumbCache.cpp
    src/PhotoGridWidget.h
    src/PhotoGridWidget.cpp
    src/InlineViewer.h
    src/InlineViewer.cpp
    src/MainWindow.h
    src/MainWindow.cpp
)

target_link_libraries(PhotoShelf PRIVATE
    Qt6::Widgets
    Qt6::Sql
    Qt6::Concurrent
    Qt6::Network
)

if(OpenCV_FOUND)
    target_compile_definitions(PhotoShelf PRIVATE PHOTOSHELF_HAS_OPENCV=1)
    target_link_libraries(PhotoShelf PRIVATE ${OpenCV_LIBS})
endif()

if(WIN32)
    target_compile_definitions(PhotoShelf PRIVATE UNICODE _UNICODE NOMINMAX)
endif()
