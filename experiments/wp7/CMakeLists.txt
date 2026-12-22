cmake_minimum_required(VERSION 3.16)
project(wp7_device_premises LANGUAGES CXX CUDA)

find_package(ament_cmake REQUIRED)
find_package(CUDAToolkit REQUIRED)
find_package(hermoslib REQUIRED)
find_package(rclcpp REQUIRED)
find_package(std_msgs REQUIRED)

# CUDA driver API only. The observer takes one ioctl definition from the
# hermoslib headers and links no HERM0S library.
add_executable(wp7_memory_probe src/memory_probe.cpp)
add_executable(wp7_exit_observer src/exit_observer.cpp)
target_include_directories(wp7_exit_observer PRIVATE ${hermoslib_INCLUDE_DIRS})
foreach(_probe wp7_memory_probe wp7_exit_observer)
  target_compile_features(${_probe} PRIVATE cxx_std_17)
  target_link_libraries(${_probe} CUDA::cuda_driver)
endforeach()

add_executable(wp7_exit_victim src/exit_victim.cpp src/churn.cu)
target_compile_features(wp7_exit_victim PRIVATE cxx_std_17)
set_target_properties(wp7_exit_victim PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED ON)
target_link_libraries(wp7_exit_victim CUDA::cudart CUDA::cuda_driver)
ament_target_dependencies(wp7_exit_victim hermoslib rclcpp std_msgs)

install(TARGETS wp7_memory_probe wp7_exit_observer wp7_exit_victim
  DESTINATION lib/${PROJECT_NAME})

if(BUILD_TESTING)
  find_package(ament_cmake_pytest REQUIRED)
  # Skips unless WP7_RUN_DEVICE=1; run it through the device session runner.
  ament_add_pytest_test(test_device_premises test/test_premises.py TIMEOUT 900
    ENV WP7_MEMORY_PROBE=$<TARGET_FILE:wp7_memory_probe>
      WP7_EXIT_OBSERVER=$<TARGET_FILE:wp7_exit_observer>
      WP7_EXIT_VICTIM=$<TARGET_FILE:wp7_exit_victim>)
  set_tests_properties(test_device_premises PROPERTIES LABELS "requires_kernel_module;cuda")
  # The verdicts the device test applies, checked on made-up records. Needs no device.
  ament_add_pytest_test(test_judgement test/test_judgement.py TIMEOUT 60)
endif()

ament_package()
