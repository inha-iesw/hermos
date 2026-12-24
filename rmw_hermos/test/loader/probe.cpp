// Keep this executable linked to the ROS selector, as an unmodified app would be.
#include <fstream>
#include <iostream>

#include "rclcpp/rclcpp.hpp"
#include "rmw/rmw.h"

int main(int argc, char ** argv)
{
  rclcpp::init(argc, argv);
  std::cout << rmw_get_implementation_identifier() << '\n';
  std::cout << std::ifstream("/proc/self/maps").rdbuf();
  rclcpp::shutdown();
}
