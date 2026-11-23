cmake_minimum_required(VERSION 3.20)
project(mq_identity_benchmark LANGUAGES CXX)

find_package(ament_cmake REQUIRED)
find_package(hermoslib REQUIRED)
find_package(hermos_runtime REQUIRED)
find_package(rclcpp REQUIRED)

add_executable(mq_registration registration.cpp)
target_compile_features(mq_registration PRIVATE cxx_std_17)
ament_target_dependencies(mq_registration hermoslib hermos_runtime rclcpp)
target_link_libraries(mq_registration dl rt)
