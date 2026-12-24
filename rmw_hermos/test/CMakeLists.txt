find_package(ament_cmake_gtest REQUIRED)
find_package(ament_cmake_pytest REQUIRED)
find_package(rclcpp REQUIRED)
find_package(rclcpp_action REQUIRED)
find_package(rmw_implementation REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(std_msgs REQUIRED)
find_package(std_srvs REQUIRED)
find_package(tf2_msgs REQUIRED)

add_executable(rmw_hermos_probe loader/probe.cpp)
ament_target_dependencies(rmw_hermos_probe rclcpp rmw_implementation)

ament_add_pytest_test(install_and_select loader TIMEOUT 70
  ENV "RMW_HERMOS_PROBE=$<TARGET_FILE:rmw_hermos_probe>")

# Link each executable to exactly one RMW. pytest reserves two domains
# for the duration of each run and checks the GoogleTest report.
foreach(implementation rmw_fastrtps_cpp rmw_hermos)
  set(target contract_${implementation})
  ament_add_gtest_executable(${target}
    context/test_session.cpp endpoint/test_message.cpp endpoint/test_service.cpp wait/test_wait.cpp)
  target_include_directories(${target} PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
  target_link_libraries(${target}
    rmw::rmw rcutils::rcutils std_msgs::std_msgs__rosidl_typesupport_cpp
    std_srvs::std_srvs__rosidl_typesupport_cpp ${CMAKE_DL_LIBS})
endforeach()
target_link_libraries(contract_rmw_fastrtps_cpp ${rmw_fastrtps_cpp_LIBRARIES})
target_link_libraries(contract_rmw_hermos rmw_hermos)
target_compile_definitions(contract_rmw_hermos PRIVATE TEST_HERMOS)
ament_add_pytest_test(direct_contract context TIMEOUT 75
  ENV "RMW_FASTRTPS_CPP_CONTRACT=$<TARGET_FILE:contract_rmw_fastrtps_cpp>"
  "RMW_HERMOS_CONTRACT=$<TARGET_FILE:contract_rmw_hermos>")

add_executable(rmw_hermos_peer integration/peer.cpp)
ament_target_dependencies(rmw_hermos_peer
  rclcpp rclcpp_action rmw_implementation sensor_msgs std_msgs std_srvs tf2_msgs)

foreach(implementation rmw_fastrtps_cpp rmw_hermos)
  ament_add_pytest_test(interop_python_${implementation} integration TIMEOUT 120
    ENV "RMW_HERMOS_PEER=$<TARGET_FILE:rmw_hermos_peer>"
    "RMW_IMPLEMENTATION=${implementation}" "ROS_LOCALHOST_ONLY=1")
endforeach()
