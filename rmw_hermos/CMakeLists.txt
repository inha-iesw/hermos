cmake_minimum_required(VERSION 3.20)
project(rmw_hermos LANGUAGES C CXX)

find_package(ament_cmake REQUIRED)
find_package(rmw REQUIRED)
find_package(rcutils REQUIRED)
# Both the private context layout and the calls made by the concrete plugin
# are version specific. Review them together before widening the version range.
set(fastdds_rmw_version 6.2.10)
find_package(rmw_fastrtps_cpp ${fastdds_rmw_version} EXACT REQUIRED)
find_package(rmw_fastrtps_shared_cpp ${fastdds_rmw_version} EXACT REQUIRED)
find_package(tinyxml2_vendor REQUIRED)
find_package(TinyXML2 REQUIRED)

add_library(${PROJECT_NAME} SHARED
  src/dds/fastdds/backend.cpp
  src/dds/fastdds/serialization.cpp
  src/context/context.cpp
  src/context/node.cpp
  src/endpoint/publisher.cpp
  src/endpoint/subscription.cpp
  src/endpoint/service.cpp
  src/graph/queries.cpp
  src/wait/conditions.cpp
  src/wait/wait.cpp)
target_compile_features(${PROJECT_NAME} PRIVATE cxx_std_17)
target_compile_options(${PROJECT_NAME} PRIVATE -Wall -Wextra -Wpedantic)
target_compile_definitions(${PROJECT_NAME} PRIVATE FASTDDS_RMW_VERSION="${fastdds_rmw_version}")
target_include_directories(${PROJECT_NAME} PRIVATE src)
set_target_properties(${PROJECT_NAME} PROPERTIES
  CXX_VISIBILITY_PRESET hidden VISIBILITY_INLINES_HIDDEN ON)
target_link_options(${PROJECT_NAME} PRIVATE -Wl,-z,defs)
target_link_libraries(${PROJECT_NAME} PRIVATE
  rmw::rmw rcutils::rcutils rmw_fastrtps_shared_cpp::rmw_fastrtps_shared_cpp
  tinyxml2::tinyxml2 ${CMAKE_DL_LIBS})

register_rmw_implementation(
  "c:rosidl_typesupport_c:rosidl_typesupport_fastrtps_c:rosidl_typesupport_introspection_c"
  "cpp:rosidl_typesupport_cpp:rosidl_typesupport_fastrtps_cpp:rosidl_typesupport_introspection_cpp")
install(TARGETS ${PROJECT_NAME} LIBRARY DESTINATION lib)
install(FILES doc/humble-rmw-api.csv DESTINATION share/${PROJECT_NAME}/doc)
ament_export_libraries(${PROJECT_NAME})

if(BUILD_TESTING)
  add_subdirectory(test)
endif()
ament_package()
