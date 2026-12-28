// Facts about the machine and this process for node:os and node:process.
// system_call forwards here when it receives an operation and one argument.
// Everything is read-only. Nothing can signal, exit or change the process.
#include <ifaddrs.h>
#include <net/if.h>
#include <pwd.h>
#include <sys/resource.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#include <mach/mach.h>
#include <mach/processor_info.h>
#include <net/if_dl.h>
#include <sys/sysctl.h>
#else
#include <gnu/libc-version.h>
#include <netpacket/packet.h>
#include <sys/sysinfo.h>
#endif

typedef struct {
  JSContextRef ctx;
  JSObjectRef list;
  unsigned length;
  JSValueRef *error;
} HostList;

static void host_add(HostList *out, JSValueRef value) {
  if (out->list && !*out->error)
    JSObjectSetPropertyAtIndex(out->ctx, out->list, out->length++, value, out->error);
}
static void host_number(HostList *out, double value) {
  host_add(out, JSValueMakeNumber(out->ctx, value));
}
static void host_text(HostList *out, const char *value) {
  host_add(out, text_value(out->ctx, value ? value : ""));
}

static void host_machine(HostList *out) {
  struct utsname name = {0};
  uname(&name);
  double total = 0, available = 0, uptime = 0, load[3] = {0};
#ifdef __APPLE__
  uint64_t memory = 0;
  size_t size = sizeof memory;
  if (!sysctlbyname("hw.memsize", &memory, &size, NULL, 0)) total = (double)memory;
  vm_statistics64_data_t vm;
  mach_msg_type_number_t count = HOST_VM_INFO64_COUNT;
  mach_port_t host = mach_host_self();
  if (host_statistics64(host, HOST_VM_INFO64, (host_info64_t)&vm, &count) == KERN_SUCCESS)
    available = (double)vm.free_count * (double)sysconf(_SC_PAGESIZE);
  mach_port_deallocate(mach_task_self(), host);
  struct timeval boot;
  size = sizeof boot;
  if (!sysctlbyname("kern.boottime", &boot, &size, NULL, 0))
    uptime = (double)(time(NULL) - boot.tv_sec);
#else
  struct sysinfo info;
  if (!sysinfo(&info)) {
    total = (double)info.totalram * info.mem_unit;
    available = (double)info.freeram * info.mem_unit;
  }
  FILE *file = fopen("/proc/meminfo", "re");
  if (file) {
    char line[256];
    unsigned long long kib;
    while (fgets(line, sizeof line, file))
      if (sscanf(line, "MemAvailable: %llu", &kib) == 1) {
        available = (double)kib * 1024;
        break;
      }
    fclose(file);
  }
  struct timespec boot;
  if (!clock_gettime(CLOCK_BOOTTIME, &boot))
    uptime = boot.tv_sec + (double)(boot.tv_nsec / 10000000) / 100;
#endif
  if (getloadavg(load, 3) != 3) memset(load, 0, sizeof load);
  host_text(out, name.nodename);
  host_text(out, name.version);
  host_number(out, total);
  host_number(out, available);
  host_number(out, uptime);
  for (int i = 0; i < 3; i++) host_number(out, load[i]);
}

// Seven fields per processor: model, MHz, then milliseconds spent in user,
// nice, sys, idle and irq.
static void host_cpus(HostList *out) {
  double tick = 1000.0 / (double)sysconf(_SC_CLK_TCK);
#ifdef __APPLE__
  char model[256] = "unknown";
  size_t size = sizeof model;
  sysctlbyname("machdep.cpu.brand_string", model, &size, NULL, 0);
  uint64_t hz = 0;
  size = sizeof hz;
  // Apple Silicon has no fixed frequency. libuv reports the same constant.
  double mhz = sysctlbyname("hw.cpufrequency", &hz, &size, NULL, 0) ? 2400 : hz / 1e6;
  natural_t cpus;
  processor_cpu_load_info_data_t *load;
  mach_msg_type_number_t count;
  mach_port_t host = mach_host_self();
  kern_return_t status = host_processor_info(host, PROCESSOR_CPU_LOAD_INFO, &cpus,
                                             (processor_info_array_t *)&load, &count);
  mach_port_deallocate(mach_task_self(), host);
  if (status != KERN_SUCCESS) return;
  for (natural_t i = 0; i < cpus; i++) {
    host_text(out, model);
    host_number(out, mhz);
    host_number(out, load[i].cpu_ticks[CPU_STATE_USER] * tick);
    host_number(out, load[i].cpu_ticks[CPU_STATE_NICE] * tick);
    host_number(out, load[i].cpu_ticks[CPU_STATE_SYSTEM] * tick);
    host_number(out, load[i].cpu_ticks[CPU_STATE_IDLE] * tick);
    host_number(out, 0);
  }
  vm_deallocate(mach_task_self(), (vm_address_t)load, count * sizeof(integer_t));
#else
  char line[1024], model[256] = "unknown", *value;
  FILE *file = fopen("/proc/cpuinfo", "re");
  while (file && fgets(line, sizeof line, file))
    if (!strncmp(line, "model name", 10) && (value = strchr(line, ':'))) {
      value += strspn(value, ": \t");
      value[strcspn(value, "\n")] = 0;
      snprintf(model, sizeof model, "%s", value);
      break;
    }
  if (file) fclose(file);
  file = fopen("/proc/stat", "re");
  while (file && fgets(line, sizeof line, file)) {
    unsigned cpu;
    unsigned long long user, nice, sys, idle, wait, irq;
    // The first line sums up all processors and has no number.
    if (line[3] < '0' || line[3] > '9' || sscanf(line, "cpu%u %llu %llu %llu %llu %llu %llu", &cpu, &user, &nice, &sys,
               &idle, &wait, &irq) != 7)
      continue;
    char path[96];
    unsigned long long khz = 0;
    snprintf(path, sizeof path, "/sys/devices/system/cpu/cpu%u/cpufreq/scaling_cur_freq", cpu);
    FILE *speed = fopen(path, "re");
    if (speed) {
      if (fscanf(speed, "%llu", &khz) != 1) khz = 0;
      fclose(speed);
    }
    host_text(out, model);
    host_number(out, (double)(khz / 1000));
    host_number(out, user * tick);
    host_number(out, nice * tick);
    host_number(out, sys * tick);
    host_number(out, idle * tick);
    host_number(out, irq * tick);
  }
  if (file) fclose(file);
#endif
}

// Six fields per address: interface, address, netmask, MAC, internal, scope.
static void host_network(HostList *out) {
  struct ifaddrs *all = NULL;
  if (getifaddrs(&all)) return;
  for (struct ifaddrs *item = all; item; item = item->ifa_next) {
    if (!item->ifa_addr || !item->ifa_netmask ||
        (item->ifa_flags & (IFF_UP | IFF_RUNNING)) != (IFF_UP | IFF_RUNNING))
      continue;
    int family = item->ifa_addr->sa_family;
    if (family != AF_INET && family != AF_INET6) continue;
    const void *address, *mask;
    double scope = -1;
    if (family == AF_INET) {
      address = &((struct sockaddr_in *)item->ifa_addr)->sin_addr;
      mask = &((struct sockaddr_in *)item->ifa_netmask)->sin_addr;
    } else {
      address = &((struct sockaddr_in6 *)item->ifa_addr)->sin6_addr;
      mask = &((struct sockaddr_in6 *)item->ifa_netmask)->sin6_addr;
      scope = ((struct sockaddr_in6 *)item->ifa_addr)->sin6_scope_id;
    }
    const unsigned char *mac = NULL;
    for (struct ifaddrs *link = all; link; link = link->ifa_next) {
      if (!link->ifa_addr || strcmp(link->ifa_name, item->ifa_name)) continue;
#ifdef __APPLE__
      if (link->ifa_addr->sa_family != AF_LINK) continue;
      struct sockaddr_dl *data = (struct sockaddr_dl *)link->ifa_addr;
      if (data->sdl_alen == 6) mac = (const unsigned char *)LLADDR(data);
#else
      if (link->ifa_addr->sa_family != AF_PACKET) continue;
      struct sockaddr_ll *data = (struct sockaddr_ll *)link->ifa_addr;
      if (data->sll_halen == 6) mac = data->sll_addr;
#endif
    }
    static const unsigned char none[6];
    if (!mac) mac = none;
    char text[INET6_ADDRSTRLEN], hex[18];
    host_text(out, item->ifa_name);
    host_text(out, inet_ntop(family, address, text, sizeof text));
    host_text(out, inet_ntop(family, mask, text, sizeof text));
    snprintf(hex, sizeof hex, "%02x:%02x:%02x:%02x:%02x:%02x", mac[0], mac[1], mac[2],
             mac[3], mac[4], mac[5]);
    host_text(out, hex);
    host_add(out, JSValueMakeBoolean(out->ctx, item->ifa_flags & IFF_LOOPBACK));
    host_number(out, scope);
  }
  freeifaddrs(all);
}

static void host_user(HostList *out) {
  struct passwd entry, *found = NULL;
  char data[4096];
  if (getpwuid_r(geteuid(), &entry, data, sizeof data, &found)) found = NULL;
  host_text(out, found ? found->pw_name : "");
  host_text(out, found ? found->pw_shell : "");
}

static void host_process(HostList *out) {
  char path[4096] = "";
#ifdef __APPLE__
  uint32_t size = sizeof path;
  if (_NSGetExecutablePath(path, &size)) *path = 0;
  const char *libc = "";
#else
  ssize_t size = readlink("/proc/self/exe", path, sizeof path - 1);
  path[size > 0 ? size : 0] = 0;
  const char *libc = gnu_get_libc_version();
#endif
  host_text(out, path);
  host_text(out, libc);
  double ids[] = {getpid(), getppid(), getuid(), geteuid(), getgid(), getegid(),
                  getpriority(PRIO_PROCESS, 0)};
  for (size_t i = 0; i < sizeof ids / sizeof *ids; i++) host_number(out, ids[i]);
  gid_t groups[256];
  int count = getgroups(256, groups);
  for (int i = 0; i < count; i++) host_number(out, groups[i]);
}

static void host_usage(HostList *out) {
  struct rusage use = {0};
  getrusage(RUSAGE_SELF, &use);
  double rss = 0;
#ifdef __APPLE__
  mach_task_basic_info_data_t task;
  mach_msg_type_number_t count = MACH_TASK_BASIC_INFO_COUNT;
  if (task_info(mach_task_self(), MACH_TASK_BASIC_INFO, (task_info_t)&task, &count) == KERN_SUCCESS)
    rss = (double)task.resident_size;
  double peak = use.ru_maxrss / 1024.0;
#else
  FILE *file = fopen("/proc/self/statm", "re");
  unsigned long long total, resident;
  if (file) {
    if (fscanf(file, "%llu %llu", &total, &resident) == 2)
      rss = (double)resident * (double)sysconf(_SC_PAGESIZE);
    fclose(file);
  }
  double peak = use.ru_maxrss;
#endif
  double fields[] = {rss,
      use.ru_utime.tv_sec * 1e6 + use.ru_utime.tv_usec,
      use.ru_stime.tv_sec * 1e6 + use.ru_stime.tv_usec,
      peak, use.ru_ixrss, use.ru_idrss, use.ru_isrss, use.ru_minflt, use.ru_majflt,
      use.ru_nswap, use.ru_inblock, use.ru_oublock, use.ru_msgsnd, use.ru_msgrcv,
      use.ru_nsignals, use.ru_nvcsw, use.ru_nivcsw};
  for (size_t i = 0; i < sizeof fields / sizeof *fields; i++) host_number(out, fields[i]);
}

// JSC exports these on macOS and in JavaScriptCoreGTK 4.1, but omits them
// from the public headers. They read internal slots and never run a trap.
typedef JSObjectRef (*ProxyTarget)(JSObjectRef);
typedef JSGlobalContextRef (*ObjectContext)(JSObjectRef);
static pthread_once_t proxy_once = PTHREAD_ONCE_INIT;
static ProxyTarget proxy_target;
static ObjectContext object_context;
static void find_proxy_target(void) {
  proxy_target = (ProxyTarget)dlsym(RTLD_DEFAULT, "JSObjectGetProxyTarget");
  object_context = (ObjectContext)dlsym(RTLD_DEFAULT, "JSObjectGetGlobalContext");
}

// A revoked proxy has no target left, so the caller checks for that. A
// realm's global is wrapped in an internal proxy that scripts cannot create.
static JSValueRef host_is_proxy(JSContextRef ctx, JSValueRef value, JSValueRef *error) {
  pthread_once(&proxy_once, find_proxy_target);
  if (!proxy_target || !object_context) {
    JSValueRef reason = text_value(ctx, "This JavaScriptCore cannot identify proxies");
    *error = JSObjectMakeError(ctx, 1, &reason, NULL);
    return JSValueMakeUndefined(ctx);
  }
  if (!JSValueIsObject(ctx, value)) return JSValueMakeBoolean(ctx, false);
  JSObjectRef object = (JSObjectRef)value;
  return JSValueMakeBoolean(ctx, proxy_target(object) &&
      JSContextGetGlobalObject(object_context(object)) != object);
}

static JSValueRef node_host(JSContextRef ctx, const JSValueRef args[], JSValueRef *error) {
  char *op = argument(ctx, args[0]);
  if (!op) return JSValueMakeUndefined(ctx);
  if (!strcmp(op, "proxy")) {
    free(op);
    return host_is_proxy(ctx, args[1], error);
  }
  // Only for a value that "proxy" or Array.isArray identified.
  if (!strcmp(op, "proxyTarget")) {
    free(op);
    JSObjectRef target = proxy_target && JSValueIsObject(ctx, args[1])
        ? proxy_target((JSObjectRef)args[1]) : NULL;
    return target ? target : JSValueMakeUndefined(ctx);
  }
  HostList out = {ctx, JSObjectMakeArray(ctx, 0, NULL, error), 0, error};
  if (!strcmp(op, "machine")) host_machine(&out);
  else if (!strcmp(op, "cpus")) host_cpus(&out);
  else if (!strcmp(op, "network")) host_network(&out);
  else if (!strcmp(op, "user")) host_user(&out);
  else if (!strcmp(op, "process")) host_process(&out);
  else if (!strcmp(op, "usage")) host_usage(&out);
  free(op);
  return out.list ? out.list : JSValueMakeUndefined(ctx);
}
