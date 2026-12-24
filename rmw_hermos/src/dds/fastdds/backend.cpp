#include "dds/fastdds/backend.hpp"

#include <dlfcn.h>

#include <cstdio>
#include <cstring>
#include <filesystem>

#include <tinyxml2.h>

namespace rmw_hermos
{
namespace
{
// Check the manifest next to the actual loaded library, not an arbitrary
// overlay selected by AMENT_PREFIX_PATH. Both packages have unversioned SONAMEs.
bool matches_install(void * address, const char * package)
{
  Dl_info info{};
  if (!dladdr(address, &info)) {
    return false;
  }
  const auto prefix = std::filesystem::path(info.dli_fname).parent_path().parent_path();
  tinyxml2::XMLDocument doc;
  if (doc.LoadFile((prefix / "share" / package / "package.xml").c_str()) != tinyxml2::XML_SUCCESS) {
    return false;
  }
  auto root = doc.FirstChildElement("package");
  auto name = root ? root->FirstChildElement("name") : nullptr;
  auto version = root ? root->FirstChildElement("version") : nullptr;
  return name && name->GetText() && std::strcmp(package, name->GetText()) == 0 &&
         version && version->GetText() && std::strcmp(FASTDDS_RMW_VERSION, version->GetText()) == 0;
}
}  // namespace

template<typename F>
bool Backend::bind(F & fn, const char * name)
{
  fn = reinterpret_cast<F>(dlsym(library_, name));
  if (!fn) {
    std::snprintf(error_, sizeof(error_), "Fast DDS does not export %s", name);
    return false;
  }
  return true;
}

Backend::Backend()
{
  library_ = dlopen("librmw_fastrtps_cpp.so", RTLD_LOCAL | RTLD_NOW);
  if (!library_) {
    std::snprintf(error_, sizeof(error_), "Cannot load rmw_fastrtps_cpp: %s", dlerror());
    return;
  }

  decltype(&::rmw_get_implementation_identifier) get_id = nullptr;
  if (!bind(get_id, "rmw_get_implementation_identifier")) {
    return;
  }
  try {
    if (!matches_install(reinterpret_cast<void *>(get_id), "rmw_fastrtps_cpp") ||
      !matches_install(reinterpret_cast<void *>(&fast::__rmw_publish), "rmw_fastrtps_shared_cpp"))
    {
      std::snprintf(
        error_, sizeof(error_),
        "rmw_hermos requires matching Fast DDS RMW packages " FASTDDS_RMW_VERSION);
      return;
    }
  } catch (const std::exception & e) {
    std::snprintf(error_, sizeof(error_), "Cannot check Fast DDS installation: %s", e.what());
    return;
  }

  // In Humble, the plugin's rmw_init and rmw_context_fini call preemptible
  // rmw_init_options_* symbols. They must never be used through this table.
  if (!bind(create_node, "rmw_create_node") || !bind(destroy_node, "rmw_destroy_node") ||
    !bind(create_publisher, "rmw_create_publisher") ||
    !bind(create_subscription, "rmw_create_subscription") ||
    !bind(create_client, "rmw_create_client") || !bind(create_service, "rmw_create_service") ||
    !bind(set_filter, "rmw_subscription_set_content_filter") ||
    !bind(serialization_format, "rmw_get_serialization_format") ||
    !bind(serialized_size, "rmw_get_serialized_message_size") ||
    !bind(serialize, "rmw_serialize") || !bind(deserialize, "rmw_deserialize"))
  {
    return;
  }
  id = get_id();
  if (!id || std::strcmp(id, "rmw_fastrtps_cpp") != 0) {
    std::snprintf(error_, sizeof(error_), "Unexpected DDS backend identifier");
  }
}

bool Backend::ready() const
{
  if (error_[0]) {
    RMW_SET_ERROR_MSG(error_);
    return false;
  }
  return true;
}

Backend::~Backend()
{
  if (library_) {
    dlclose(library_);
  }
}

const Backend & backend()
{
  static const Backend instance;
  return instance;
}
}  // namespace rmw_hermos
