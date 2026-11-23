cmake_minimum_required(VERSION 3.14)
project(hermos_cpu_export_examples)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
find_package(hermos_runtime REQUIRED)
find_package(rclpy_hermos_codegen REQUIRED)

ament_python_install_package(${PROJECT_NAME})
hermos_add_dds_exporter(hermos_dds_export
  TYPES sensor_msgs/msg/Image std_msgs/msg/String)
rclpy_hermos_generate_adapters(_types TYPES std_msgs/msg/String)
hermos_install_cpu_executable(image_writer
  PYTHON_ENTRY hermos_cpu_export_examples.pipeline.producer:main
  PROVIDERS rclpy_hermos_adapters hermos_cpu_export_examples)
install(PROGRAMS scripts/dds_control scripts/epoch_control DESTINATION lib/${PROJECT_NAME})
install(DIRECTORY config/ DESTINATION share/${PROJECT_NAME}/config)

if(BUILD_TESTING)
  find_package(ament_cmake_pytest REQUIRED)
  ament_add_pytest_test(test_cpu_export_proof test/test_proof.py TIMEOUT 30)
  ament_add_pytest_test(test_cpu_export_installation test/test_installed.py TIMEOUT 300)
  set_tests_properties(test_cpu_export_installation PROPERTIES
    LABELS "pytest;system;requires_kernel_module;requires_heaphook")
endif()
ament_package()
