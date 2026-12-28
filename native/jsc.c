#ifndef __APPLE__
#define _GNU_SOURCE
#endif
#include "../build/libtransform.h"
#include "../build/runtime.h"
#include <JavaScriptCore/JavaScript.h>
#include <dlfcn.h>
#include <limits.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#endif
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <time.h>

// These SPI are exported by the system JavaScriptCore on current macOS and by
// JavaScriptCoreGTK 4.1 on Linux.
extern void JSContextGroupSetExecutionTimeLimit(JSContextGroupRef, double,
                                                bool (*)(JSContextRef, void *),
                                                void *);
extern void JSContextGroupClearExecutionTimeLimit(JSContextGroupRef);
extern void JSGlobalContextSetUnhandledRejectionCallback(JSGlobalContextRef,
                                                         JSObjectRef,
                                                         JSValueRef *);

typedef struct {
  pthread_t thread;
  void (*fn)(void *);
  void *arg;
} *OsThread;
static void *enter_os_thread(void *opaque) {
  OsThread t = opaque;
  t->fn(t->arg);
  return NULL;
}
static OsThread start_os_thread(void (*fn)(void *), void *arg) {
  OsThread t = malloc(sizeof *t);
  if (!t)
    abort();
  t->fn = fn;
  t->arg = arg;
  pthread_attr_t attr;
  if (pthread_attr_init(&attr) || pthread_attr_setstacksize(&attr, 8 << 20))
    abort();
#ifdef __APPLE__
  pthread_attr_set_qos_class_np(&attr, QOS_CLASS_USER_INITIATED, 0);
#endif
  if (pthread_create(&t->thread, &attr, enter_os_thread, t))
    abort();
  pthread_attr_destroy(&attr);
  return t;
}
static void wait_os_thread(OsThread t) {
  if (pthread_join(t->thread, NULL))
    abort();
  free(t);
}

// Persistent C-only thread pool for JavaScriptCore. JSC can suspend and scan
// VM threads between runs, while Blood workers enter Go and switch stacks.
// Keeping these threads alive avoids per-file pthread_create and 8 MiB stack
// allocation overhead while guaranteeing they never enter Go.
//
// Go calls made by a running test use a second pool. A VM can boot on one
// thread and run on another, and stays registered with both. If its collector
// scanned a thread that is on a goroutine stack, JSC would abort the process.
typedef struct TaskNode {
  void (*fn)(void *);
  void *arg;
  pthread_mutex_t mu;
  pthread_cond_t cv;
  bool done;
  struct TaskNode *next;
} *Task;

typedef struct {
  pthread_mutex_t mu;
  pthread_cond_t cv;
  Task head, tail;
  size_t idle;
} Pool;

static Pool vm_pool = {PTHREAD_MUTEX_INITIALIZER, PTHREAD_COND_INITIALIZER, NULL, NULL, 0};
static Pool go_pool = {PTHREAD_MUTEX_INITIALIZER, PTHREAD_COND_INITIALIZER, NULL, NULL, 0};

static void *pool_worker(void *opaque) {
  Pool *pool = opaque;
  for (;;) {
    pthread_mutex_lock(&pool->mu);
    pool->idle++;
    while (!pool->head)
      pthread_cond_wait(&pool->cv, &pool->mu);
    pool->idle--;
    Task task = pool->head;
    pool->head = task->next;
    if (!pool->head)
      pool->tail = NULL;
    pthread_mutex_unlock(&pool->mu);

    task->fn(task->arg);

    pthread_mutex_lock(&task->mu);
    task->done = true;
    pthread_cond_signal(&task->cv);
    pthread_mutex_unlock(&task->mu);
  }
  return NULL;
}

static void submit_task(Pool *pool, Task task) {
  task->done = false;
  task->next = NULL;
  pthread_mutex_lock(&pool->mu);
  if (pool->tail)
    pool->tail->next = task;
  else
    pool->head = task;
  pool->tail = task;
  bool need_thread = (pool->idle == 0);
  if (!need_thread)
    pthread_cond_signal(&pool->cv);
  pthread_mutex_unlock(&pool->mu);

  if (need_thread) {
    // The macOS default of 512 KB is too small for deeply recursive tests.
    pthread_t thread;
    pthread_attr_t attr;
    if (pthread_attr_init(&attr) || pthread_attr_setstacksize(&attr, 8 << 20) ||
        pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED))
      abort();
#ifdef __APPLE__
    pthread_attr_set_qos_class_np(&attr, QOS_CLASS_USER_INITIATED, 0);
#endif
    if (pthread_create(&thread, &attr, pool_worker, pool))
      abort();
    pthread_attr_destroy(&attr);
  }
}

static Task start_task(void (*fn)(void *), void *arg) {
  Task task = malloc(sizeof *task);
  if (!task)
    abort();
  task->fn = fn;
  task->arg = arg;
  pthread_mutex_init(&task->mu, NULL);
  pthread_cond_init(&task->cv, NULL);
  submit_task(&vm_pool, task);
  return task;
}

static void wait_task(Task task) {
  pthread_mutex_lock(&task->mu);
  while (!task->done)
    pthread_cond_wait(&task->cv, &task->mu);
  pthread_mutex_unlock(&task->mu);
  pthread_cond_destroy(&task->cv);
  pthread_mutex_destroy(&task->mu);
  free(task);
}

static void on_pool(Pool *pool, void (*fn)(void *), void *arg) {
  struct TaskNode task;
  task.fn = fn;
  task.arg = arg;
  pthread_mutex_init(&task.mu, NULL);
  pthread_cond_init(&task.cv, NULL);
  submit_task(pool, &task);
  pthread_mutex_lock(&task.mu);
  while (!task.done)
    pthread_cond_wait(&task.cv, &task.mu);
  pthread_mutex_unlock(&task.mu);
  pthread_cond_destroy(&task.cv);
  pthread_mutex_destroy(&task.mu);
}

static void on_vm_thread(void (*fn)(void *), void *arg) { on_pool(&vm_pool, fn, arg); }
static void on_go_thread(void (*fn)(void *), void *arg) { on_pool(&go_pool, fn, arg); }

#include "node.h"
#include "fs.h"
#include "binary.h"

typedef struct {
  char *path, *source, *error;
  size_t len;
  bool track, bun;
} Deferred;

// Compiled text is immutable. Every file that imports a module refers to one
// host string, while its factory and its instances belong to a single context.
typedef struct {
  size_t refs;
  pthread_mutex_t mu; // Guards lowered.
  JSStringRef source, lowered;
} SharedSource;

typedef struct {
  SharedSource *shared; // Owner of source, or NULL after a private rewrite.
  JSStringRef source, url, lowered, bun_linked;
  JSObjectRef factory;
  int async_hooks;
  bool has_async, bun_modules, has_exports;
  Deferred *pending;
} Module;

// A Blood job exclusively owns one VM for the duration of a batch.
typedef struct {
  Task starting;
  JSGlobalContextRef ctx;
  JSObjectRef run, factories;
  JSValueRef links;
  Module *modules;
  size_t count, capacity, deferred;
  int async_hooks;
  bool bun_modules;
  int bundled;
  int selector;
  int pooled;
  double callback_deadline;
  JSObjectRef *rejections;
  size_t rejection_count, rejection_capacity;
  bool judging;
  char *text;
} File;

static pthread_once_t strings_once = PTHREAD_ONCE_INIT;
static JSStringRef s_runtime;
static JSStringRef s_handle_rejection;
static JSStringRef s_tick;
static JSStringRef s_report;
static JSStringRef s_factory_args[2];
static JSStringRef s_host_args[10];
static pthread_mutex_t lib_strings_mu = PTHREAD_MUTEX_INITIALIZER;
static JSStringRef s_libraries[sizeof bt_libraries / sizeof *bt_libraries];

static void init_strings(void) {
  s_runtime = JSStringCreateWithUTF8CString(bt_runtime);
  s_handle_rejection = JSStringCreateWithUTF8CString("handleRejection");
  s_tick = JSStringCreateWithUTF8CString("tick");
  s_report = JSStringCreateWithUTF8CString("report");
  s_factory_args[0] = JSStringCreateWithUTF8CString("api");
  s_factory_args[1] = JSStringCreateWithUTF8CString("console");
  const char *args[10] = {"librarySource", "fsCall", "cryptoCall", "hostTime",
                         "systemCall", "binaryCall", "heapCall", "beginCallback",
                         "sharpBinding", "realmCall"};
  for (size_t i = 0; i < 10; i++)
    s_host_args[i] = JSStringCreateWithUTF8CString(args[i]);
}

static _Thread_local File *running_file;
static _Thread_local int rejected;

// JSC reports a rejection once, at the end of the microtask checkpoint, and
// never reports a handler attached later. This function, exported for WebCore,
// queues a promise for that same check again, so JSC itself decides whether it
// has been handled since. Without the symbol, the first report stays fatal.
typedef void (*TrackRejection)(JSGlobalContextRef, JSObjectRef, unsigned);
static pthread_once_t track_once = PTHREAD_ONCE_INIT;
static TrackRejection track_rejection;
static void find_track_rejection(void) {
  track_rejection = (TrackRejection)dlsym(
      RTLD_DEFAULT, "_ZN3JSC14JSGlobalObject23promiseRejectionTrackerEPS0_PNS_"
                    "9JSPromiseENS_27JSPromiseRejectionOperationE");
}

static bool defer_rejection(File *f, JSValueRef promise) {
  pthread_once(&track_once, find_track_rejection);
  if (!track_rejection || !JSValueIsObject(f->ctx, promise))
    return false;
  if (f->rejection_count == f->rejection_capacity) {
    size_t capacity = f->rejection_capacity ? f->rejection_capacity * 2 : 8;
    f->rejections = realloc(f->rejections, capacity * sizeof *f->rejections);
    if (!f->rejections)
      abort();
    f->rejection_capacity = capacity;
  }
  JSValueProtect(f->ctx, promise);
  f->rejections[f->rejection_count++] = (JSObjectRef)promise;
  return true;
}

static JSValueRef recheck_rejections(JSContextRef ctx, JSObjectRef fn,
                                     JSObjectRef self, size_t argc,
                                     const JSValueRef args[], JSValueRef *error) {
  File *f = running_file;
  for (size_t i = 0; i < f->rejection_count; i++)
    track_rejection(f->ctx, f->rejections[i], 0); // 0 means rejected.
  return JSValueMakeUndefined(ctx);
}

// Decide once no more test code can run. JSC checks the queued promises as it
// leaves the call, and reports those that still have no handler.
static bool has_unhandled_rejection(File *f) {
  if (rejected || !f->rejection_count)
    return rejected;
  JSValueRef err = NULL;
  f->judging = true;
  JSObjectCallAsFunction(
      f->ctx, JSObjectMakeFunctionWithCallback(f->ctx, NULL, recheck_rejections),
      NULL, 0, NULL, &err);
  f->judging = false;
  return rejected || err;
}

static void forget_rejections(File *f) {
  for (size_t i = 0; i < f->rejection_count; i++)
    JSValueUnprotect(f->ctx, f->rejections[i]);
  free(f->rejections);
  f->rejections = NULL;
  f->rejection_count = f->rejection_capacity = 0;
}

static JSValueRef unhandled(JSContextRef ctx, JSObjectRef fn, JSObjectRef self,
                            size_t argc, const JSValueRef args[],
                            JSValueRef *error) {
  File *f = running_file;
  if (f && f->ctx == ctx && argc == 2 && !f->judging) {
    JSValueRef exception = NULL;
    JSValueRef handler = JSObjectGetProperty(ctx, f->run, s_handle_rejection, &exception);
    if (!exception && handler && JSValueIsObject(ctx, handler) &&
        JSObjectIsFunction(ctx, (JSObjectRef)handler)) {
      JSValueRef handled = JSObjectCallAsFunction(
          ctx, (JSObjectRef)handler, NULL, argc, args, &exception);
      if (!exception && handled && JSValueToBoolean(ctx, handled))
        return JSValueMakeUndefined(ctx);
    }
    // The test may still await this promise. A listener that threw is final.
    if (!exception && defer_rejection(f, args[0]))
      return JSValueMakeUndefined(ctx);
  }
  rejected = 1;
  return JSValueMakeUndefined(ctx);
}

// The JS bootstrap and the compiler work on disjoint fields. Join before
// touching the VM, even on a failed build or a cancelled test session.
static void boot(void *opaque);
static void join_boot(File *f) {
  if (!f->starting)
    return;
  wait_task(f->starting);
  f->starting = NULL;
}

static void release(void *opaque) {
  File *f = opaque;
  if (f->run)
    JSValueUnprotect(f->ctx, f->run);
  if (f->links)
    JSValueUnprotect(f->ctx, f->links);
  if (f->factories)
    JSValueUnprotect(f->ctx, f->factories);
  JSGlobalContextRelease(f->ctx);
  f->ctx = NULL;
  f->links = f->factories = f->run = NULL;
  for (size_t i = 0; i < f->count; i++)
    f->modules[i].factory = NULL;
}

static void reset(File *f) {
  join_boot(f);
  if (f->ctx)
    on_vm_thread(release, f);
}

// All realms use the same epoch. Wall clock adjustments after startup
// must not affect elapsed time.
static struct timespec perf_start, perf_origin;
static double elapsed_ms(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return (t.tv_sec - perf_start.tv_sec) * 1000.0 +
         (t.tv_nsec - perf_start.tv_nsec) / 1000000.0;
}

static JSValueRef host_time(JSContextRef ctx, JSObjectRef fn, JSObjectRef self,
                            size_t argc, const JSValueRef args[], JSValueRef *err) {
  if (argc && JSValueToBoolean(ctx, args[0]))
    return JSValueMakeNumber(ctx, perf_origin.tv_sec * 1000.0 +
                                      perf_origin.tv_nsec / 1000000.0);
  return JSValueMakeNumber(ctx, elapsed_ms());
}

// A file can execute many callbacks in one JSC microtask checkpoint. Give each
// test and hook its own limit instead of bounding the whole file.
// Keep a host guard even for disabled timeouts. Shorter limits are enforced
// by the runner so a slow test can fail without losing the rest of the file.
// A callback that overlaps others must not shorten the time they have left.
static JSValueRef begin_callback(JSContextRef ctx, JSObjectRef fn,
                                 JSObjectRef self, size_t argc,
                                 const JSValueRef args[], JSValueRef *err) {
  double now = elapsed_ms();
  double ms = argc ? JSValueToNumber(ctx, args[0], err) : 0;
  bool overlaps = argc > 1 && JSValueToBoolean(ctx, args[1]);
  double deadline = now + (ms > 5000 ? ms : 5000);
  if (!overlaps || deadline > running_file->callback_deadline)
    running_file->callback_deadline = deadline;
  return JSValueMakeNumber(ctx, now);
}

static bool should_terminate(JSContextRef ctx, void *data) {
  File *f = data;
  double remaining = f->callback_deadline - elapsed_ms();
  if (remaining <= 0)
    return true;
  // A new test or hook started since the last watchdog check.
  double seconds = remaining < 5000 ? remaining / 1000 : 5.0;
  JSContextGroupSetExecutionTimeLimit(JSContextGetGroup(ctx), seconds,
                                      should_terminate, f);
  return false;
}

#define MAX_WORKERS 16
static size_t worker_limit = 8;

static pthread_once_t options_once = PTHREAD_ONCE_INIT;
static void set_options(void) {
  clock_gettime(CLOCK_MONOTONIC, &perf_start);
  clock_gettime(CLOCK_REALTIME, &perf_origin);
  // Go owns the signals that JSC uses to stop JIT code. Poll in loops instead,
  // so the time limit still ends them. JSC reads this before its first VM.
  setenv("JSC_usePollingTraps", "1", 1);
  // Strict code would otherwise drop the caller of every returned call from
  // stack traces, and endless recursion would never overflow. Node keeps both.
  setenv("JSC_useTailCalls", "0", 1);
  // Node exposes it. The heap still reserves nothing until a buffer is made.
  setenv("JSC_useSharedArrayBuffer", "1", 0);
  // The default for embedders collects garbage from the first megabyte on.
  setenv("JSC_smallHeapSize", "67108864", 0);
  long cpus = sysconf(_SC_NPROCESSORS_ONLN);
  if (cpus < 4)
    cpus = 4;
  if (cpus > MAX_WORKERS)
    cpus = MAX_WORKERS;
  worker_limit = (size_t)cpus;
}

static File *new_file(void) {
  pthread_once(&options_once, set_options);
  File *f = calloc(1, sizeof *f);
  if (!f)
    abort();
  return f;
}

#ifdef __APPLE__
// Darwin passes the program arguments to image initializers. For an explicit
// one-shot native run we can start one clean VM while the other runtimes
// initialize. No path is opened and no project code runs on this thread.
// The Blood coordinator calls bt_create serially before dispatching jobs.
static File *first_file;
__attribute__((constructor)) static void prepare_native(int argc, char **argv) {
  bool native = false, hybrid = false, shared = false;
  for (int i = 1; i < argc; ++i) {
    const char *arg = argv[i];
    if (!strcmp(arg, "--"))
      break;
    if (!strcmp(arg, "--native"))
      native = true;
    else if (!strcmp(arg, "--hybrid"))
      hybrid = true;
    else if (!strcmp(arg, "--no-isolate"))
      shared = true;
    else if (!strcmp(arg, "--framework") || !strcmp(arg, "--config") ||
             !strcmp(arg, "--rstest-config") || !strcmp(arg, "--vitest-project")) {
      if (++i == argc)
        return;
      native = true;
    } else if (!strncmp(arg, "--framework=", 12) || !strncmp(arg, "--config=", 9) ||
               !strncmp(arg, "--rstest-config=", 16) ||
               !strncmp(arg, "--vitest-project=", 17)) {
      native = true;
    } else if (!strcmp(arg, "-t") || !strcmp(arg, "--filter") ||
               !strcmp(arg, "--mode")) {
      if (++i == argc)
        return;
    } else if (!strncmp(arg, "--mode=", 7)) {
    } else if (*arg == '-' && strcmp(arg, "--json") && strcmp(arg, "--serial"))
      return;
  }
  if (native == hybrid || (hybrid && shared))
    return;
  // The final optimizing tier often finishes after a short CLI has exited.
  // Keep the baseline and DFG JITs. Respect the user's JSC tuning and leave
  // persistent sessions at their normal thresholds.
  setenv("JSC_useFTLJIT", "0", 0);
  if (hybrid)
    return;
  first_file = new_file();
  first_file->starting = start_task(boot, first_file);
}
#endif

uintptr_t bt_create(void) {
#ifdef __APPLE__
  if (first_file) {
    File *f = first_file;
    first_file = NULL;
    return (uintptr_t)f;
  }
#endif
  return (uintptr_t)new_file();
}

static void discard_pending(Deferred *p) {
  free(p->source);
  free(p->path);
  free(p->error);
  free(p);
}

uintptr_t bt_prepare_source(const char *code);
uintptr_t bt_share_source(const char *code) {
  SharedSource *s = calloc(1, sizeof *s);
  if (!s)
    abort();
  s->refs = 1;
  pthread_mutex_init(&s->mu, NULL);
  s->source = (JSStringRef)bt_prepare_source(code);
  return (uintptr_t)s;
}

void bt_drop_source(uintptr_t shared) {
  SharedSource *s = (SharedSource *)shared;
  if (!s || __atomic_sub_fetch(&s->refs, 1, __ATOMIC_ACQ_REL))
    return;
  JSStringRelease(s->source);
  if (s->lowered)
    JSStringRelease(s->lowered);
  pthread_mutex_destroy(&s->mu);
  free(s);
}

static void share_module(Module *m, uintptr_t shared) {
  m->shared = (SharedSource *)shared;
  __atomic_add_fetch(&m->shared->refs, 1, __ATOMIC_RELAXED);
  m->source = JSStringRetain(m->shared->source);
}

static void discard(Module *m) {
  if (m->pending)
    discard_pending(m->pending);
  bt_drop_source((uintptr_t)m->shared);
  if (m->source)
    JSStringRelease(m->source);
  if (m->lowered)
    JSStringRelease(m->lowered);
  if (m->bun_linked)
    JSStringRelease(m->bun_linked);
  if (m->url)
    JSStringRelease(m->url);
  *m = (Module){0};
}

void bt_trim(File *f, size_t count) {
  if (count >= f->count) {
    if (!count)
      reset(f);
    return;
  }
  reset(f);
  for (size_t i = count; i < f->count; i++)
    discard(&f->modules[i]);
  f->count = count;
}

void bt_destroy(File *f) {
  reset(f);
  bt_trim(f, 0);
  free(f->modules);
  free(f->text);
  free(f);
}

void bt_copy(File *f, char *out, size_t n) {
  if (n && f->text && strlen(f->text) == n)
    memcpy(out, f->text, n);
}

static int64_t error(File *f, const char *reason) {
  free(f->text);
  f->text = strdup(reason);
  return -(int64_t)strlen(f->text);
}

// A one-shot group retains one source reference for the lifetime of the
// process. Each VM owns its own reference and its own compiled functions.
uintptr_t bt_prepare_source(const char *code) {
  char *body = NULL;
  if (asprintf(&body,
               "const "
               "{test,it,describe,expect,beforeEach,afterEach,beforeAll,"
               "afterAll,vi,jest,context,xdescribe,xcontext,specify,xit,"
               "xspecify,before,after,suite,suiteSetup,suiteTeardown,setup,"
               "teardown%s}=api;"
               "return function(module,exports,require){\n%s\n}",
               strstr(code, "Deno.test") ? ",Deno" : "", code) < 0)
    abort();
  JSStringRef source = JSStringCreateWithUTF8CString(body);
  free(body);
  return (uintptr_t)source;
}

static void install(File *f, size_t slot, const char *path, JSStringRef source) {
  if (slot == f->count) {
    if (slot == f->capacity) {
      size_t capacity = slot ? slot * 2 : 1;
      if (capacity <= slot || capacity > SIZE_MAX / sizeof(Module))
        abort();
      f->modules = realloc(f->modules, capacity * sizeof(Module));
      if (!f->modules)
        abort();
      f->capacity = capacity;
    }
    f->count++;
  } else
    discard(&f->modules[slot]);
  f->modules[slot] =
      (Module){.source = source, .url = JSStringCreateWithUTF8CString(path)};
}

void bt_begin(File *f) {
  if (!f->starting && !f->ctx)
    f->starting = start_task(boot, f);
}

// An in-place save can wake the watcher between truncate and write.
// Only a previously loaded source observed empty gets this grace period.
void bt_settle_write(const char *path, size_t n) {
  char *name = strndup(path, n);
  if (!name)
    abort();
  struct stat st;
  for (int i = 0; i < 50; i++) {
    if (stat(name, &st) || !S_ISREG(st.st_mode) || st.st_size != 0)
      break;
    struct timespec delay = {0, 1000000};
    while (nanosleep(&delay, &delay) && errno == EINTR) {
    }
  }
  free(name);
}

// Load a new file and its imports as one script. Returns the number of modules
// compiled for it, or -1 if they have to be built one by one.
int64_t bt_bundle(File *f, const char *path, size_t n) {
  char *s = strndup(path, n);
  int compiled = 0;
  uintptr_t shared = 0;
  f->bundled = f->selector = f->pooled = f->async_hooks = 0;
  f->bun_modules = false;
  char *code = bt_bundle_script(s, &compiled, &shared, &f->selector, &f->pooled,
                                &f->async_hooks);
  if (!f->pooled)
    bt_begin(f);
  if (code || shared) {
    s[strcspn(s, "\n")] = 0;
    install(f, 0, s, shared ? JSStringRetain((JSStringRef)shared)
                            : (JSStringRef)bt_prepare_source(code));
    f->bundled = 1;
  } else
    f->selector = 0;
  free(code);
  free(s);
  return f->bundled ? compiled : -1;
}

// Only delay leaf modules. Nested imports must be discovered by Blood, and
// any computed compiler inputs must be tracked by the normal graph walker.
// A conservative false positive here costs just the usual eager transform.
static bool defer_leaf(File *f, size_t slot, char *path, char *src, size_t len) {
  const char *ext = strrchr(path, '.');
  if (slot != f->count || !ext || !len || strstr(path, ".svelte.") ||
      (strcmp(ext, ".js") && strcmp(ext, ".ts") && strcmp(ext, ".mjs") &&
       strcmp(ext, ".mts") && strcmp(ext, ".cjs") && strcmp(ext, ".cts")) ||
      memchr(src, 0, len))
    return false;
  char *copy = strndup(src, len);
  if (!copy)
    abort();
  // An escaped identifier could be require. Skip JSX entirely, since its
  // runtime imports may not occur in the spelling of the source.
  if (strstr(copy, "import") || strstr(copy, "require") ||
      strstr(copy, "from") || strchr(copy, '\\')) {
    free(copy);
    return false;
  }
  Deferred *p = calloc(1, sizeof *p);
  if (!p)
    abort();
  p->path = path;
  p->source = copy;
  p->len = len;
  install(f, slot, path, NULL);
  f->modules[slot].pending = p;
  ++f->deferred;
  return true;
}

uint64_t bt_deferred(File *f) { return f->deferred; }

// Positive byte count for the JSON import list, negative for diagnostics.
int64_t bt_build(File *f, size_t slot, const char *path, size_t n, char *src,
                 size_t len, uint32_t lazy) {
  if (len > INT32_MAX || slot > f->count)
    return error(f, "Invalid module size or slot");
  free(f->text);
  f->text = NULL;
  char *s = strndup(path, n);
  // Blood supplies the code of a module that cannot be linked. It only throws.
  if (lazy == 2) {
    char *code = strndup(src, len);
    if (!code)
      abort();
    install(f, slot, s, (JSStringRef)bt_prepare_source(code));
    free(code);
    free(s);
    f->text = strdup("[]");
    return 2;
  }
  if (lazy && defer_leaf(f, slot, s, src, len)) {
    f->text = strdup("[]");
    if (!f->text)
      abort();
    return 2;
  }
  int async_hooks = 0, bun_modules = 0, has_async = 0, has_exports = 0;
  uintptr_t shared = bt_compile(s, len ? src : "", (int)len, slot == f->count,
                                &f->text, &async_hooks, &bun_modules,
                                &has_async, &has_exports);
  if (!shared) {
    free(s);
    return -(int64_t)strlen(f->text);
  }
  install(f, slot, s, NULL);
  Module *m = &f->modules[slot];
  share_module(m, shared);
  m->async_hooks = async_hooks;
  m->has_async = has_async;
  m->bun_modules = bun_modules;
  m->has_exports = has_exports;
  free(s);
  return (int64_t)strlen(f->text);
}

// When a later static edge also names a deferred leaf, inspect it before
// linking. bt_build copies both inputs before replacing the old slot.
int64_t bt_materialize(File *f, size_t slot) {
  if (slot >= f->count || !f->modules[slot].pending)
    return 0;
  Deferred *p = f->modules[slot].pending;
  --f->deferred;
  return bt_build(f, slot, p->path, strlen(p->path), p->source, p->len, 0);
}

// Blood calls this only for parents of a statically imported async module.
// A deferred source is a leaf and has no import list to link.
int64_t bt_await_imports(File *f, size_t slot, const char *names, size_t n) {
  if (slot >= f->count || n > INT32_MAX)
    return error(f, "Invalid async module slot");
  Module *m = &f->modules[slot];
  if (!m->source)
    return 0;
  free(f->text);
  f->text = NULL;
  size_t cap = JSStringGetMaximumUTF8CStringSize(m->source);
  char *source = malloc(cap);
  if (!source || !JSStringGetUTF8CString(m->source, source, cap))
    abort();
  char *code = bt_link_await_imports(source, (char *)names, n, &f->text);
  free(source);
  if (!code)
    return -(int64_t)strlen(f->text);
  JSStringRelease(m->source);
  bt_drop_source((uintptr_t)m->shared);
  m->shared = NULL;
  m->source = (JSStringRef)bt_prepare_source(code);
  if (m->lowered)
    JSStringRelease(m->lowered);
  m->lowered = NULL;
  if (m->bun_linked)
    JSStringRelease(m->bun_linked);
  m->bun_linked = NULL;
  m->has_async = true;
  m->factory = NULL;
  free(code);
  return 0;
}

static int64_t result(File *f, JSValueRef value, int failed) {
  JSStringRef str = value ? JSValueToStringCopy(f->ctx, value, NULL) : NULL;
  if (!str)
    return error(f, "JavaScript exception or execution timeout");
  size_t cap = JSStringGetMaximumUTF8CStringSize(str);
  f->text = malloc(cap);
  JSStringGetUTF8CString(str, f->text, cap);
  JSStringRelease(str);
  int64_t n = (int64_t)strlen(f->text);
  if (failed && !n)
    return error(f, "JavaScript exception with empty message");
  return failed ? -n : n;
}

static JSStringRef string(const char *p, size_t n) {
  char *s = n ? strndup(p, n) : strdup("");
  JSStringRef str = JSStringCreateWithUTF8CString(s);
  free(s);
  return str;
}

// The VMs of a process share the source of implicit class constructors. JSC
// can crash if several VMs compile their first class at the same time.
static _Thread_local JSGlobalContextRef first;
static void compile_classes(void) {
  JSStringRef code = JSStringCreateWithUTF8CString(
      "(() => { class A {} class B extends A {} new B })()");
  JSEvaluateScript(first, code, NULL, NULL, 1, NULL);
  JSStringRelease(code);
}

// These optional JSC exports let bun:jsc report real heap statistics.
// Never replace a requested synchronous collection with a no-op.
#ifdef __APPLE__
#define BT_OPTIONAL_JSC __attribute__((weak_import))
#else
#define BT_OPTIONAL_JSC __attribute__((weak))
#endif
extern JSObjectRef JSGetMemoryUsageStatistics(JSContextRef) BT_OPTIONAL_JSC;
extern void JSSynchronousGarbageCollectForDebugging(JSContextRef) BT_OPTIONAL_JSC;

static JSValueRef heap_call(JSContextRef ctx, JSObjectRef fn, JSObjectRef self,
                            size_t argc, const JSValueRef args[], JSValueRef *err) {
  if (!JSGetMemoryUsageStatistics)
    return JSValueMakeUndefined(ctx);
  if (argc && JSValueToBoolean(ctx, args[0])) {
    if (!JSSynchronousGarbageCollectForDebugging)
      return JSValueMakeUndefined(ctx);
    JSSynchronousGarbageCollectForDebugging(ctx);
  } else if (argc) {
    JSGarbageCollect(ctx);
  }
  return JSGetMemoryUsageStatistics(ctx);
}

static JSValueRef library_source(JSContextRef ctx, JSObjectRef fn,
                                 JSObjectRef self, size_t argc,
                                 const JSValueRef args[], JSValueRef *error) {
  if (argc != 1 || !JSValueIsNumber(ctx, args[0]))
    return JSValueMakeUndefined(ctx);
  double index = JSValueToNumber(ctx, args[0], error);
  if (!(index >= 0 && index < sizeof bt_libraries / sizeof *bt_libraries))
    return JSValueMakeUndefined(ctx);
  size_t i = (size_t)index;
  JSStringRef code = __atomic_load_n(&s_libraries[i], __ATOMIC_ACQUIRE);
  if (!code) {
    pthread_mutex_lock(&lib_strings_mu);
    code = s_libraries[i];
    if (!code) {
      code = JSStringCreateWithUTF8CString(bt_libraries[i]);
      __atomic_store_n(&s_libraries[i], code, __ATOMIC_RELEASE);
    }
    pthread_mutex_unlock(&lib_strings_mu);
  }
  return JSValueMakeString(ctx, code);
}

static JSGlobalContextRef new_context(JSContextGroupRef group) {
  static pthread_once_t once = PTHREAD_ONCE_INIT;
  first = group ? JSGlobalContextCreateInGroup(group, NULL)
                : JSGlobalContextCreate(NULL);
  pthread_once(&once, compile_classes);
  return first;
}

// Go serializes compiler calls. Use a separate context and the same watchdog
// and stack as for a test VM. The project supplies its own Svelte compiler.
typedef struct {
  const char *script;
  char *text;
  size_t length;
  int failed;
} SvelteCall;

static void compile_svelte(void *opaque) {
  static JSGlobalContextRef compiler;
  SvelteCall *call = opaque;
  if (!compiler)
    compiler = new_context(NULL);
  JSContextGroupRef group = JSContextGetGroup(compiler);
  JSContextGroupSetExecutionTimeLimit(group, 5.0, NULL, NULL);
  JSValueRef error = NULL;
  JSStringRef script = JSStringCreateWithUTF8CString(call->script);
  JSValueRef value = JSEvaluateScript(compiler, script, NULL, NULL, 1, &error);
  JSStringRelease(script);
  call->failed = !value;
  JSValueRef output = value ? value : error;
  JSStringRef text = output ? JSValueToStringCopy(compiler, output, NULL) : NULL;
  JSContextGroupClearExecutionTimeLimit(group);
  if (!text) {
    call->failed = 1;
    text = JSStringCreateWithUTF8CString("Svelte compiler failed to return a result");
  }
  size_t cap = JSStringGetMaximumUTF8CStringSize(text);
  call->text = malloc(cap);
  if (!call->text)
    abort();
  call->length = JSStringGetUTF8CString(text, call->text, cap) - 1;
  JSStringRelease(text);
}

char *bt_svelte(const char *script, size_t *length, int *failed) {
  SvelteCall call = {script, NULL, 0, 0};
  on_vm_thread(compile_svelte, &call);
  *length = call.length;
  *failed = call.failed;
  return call.text;
}

// The bridge ships next to the executable and exports the Node-API symbols
// used by one trusted addon. Load it when a test first imports sharp, so
// Bloodtest starts without it. Only the launching host can override the paths
// (the VM has its own process.env). Libraries stay loaded for JSC finalizers.
typedef JSValueRef (*SharpInit)(JSContextRef, const char *, JSValueRef *);
static pthread_once_t sharp_once = PTHREAD_ONCE_INIT;
static SharpInit sharp_init;
static char *sharp_failure;

static char *sharp_bridge_path(void) {
  const char *override = getenv("BLOODTEST_SHARP_BRIDGE");
  if (override && *override)
    return strdup(override);
#ifdef __APPLE__
  char name[PATH_MAX];
  uint32_t size = sizeof name;
  char *exe = _NSGetExecutablePath(name, &size) ? NULL : realpath(name, NULL);
#else
  char *exe = realpath("/proc/self/exe", NULL);
#endif
  if (!exe)
    return NULL;
  static const char file[] = "bloodtest-sharp.so";
  size_t dir = (size_t)(strrchr(exe, '/') + 1 - exe);
  char *path = malloc(dir + sizeof file);
  if (!path)
    abort();
  memcpy(path, exe, dir);
  memcpy(path + dir, file, sizeof file);
  free(exe);
  return path;
}

static void load_sharp_bridge(void) {
  char *bridge = sharp_bridge_path();
  const char *reason = NULL;
  if (!bridge) {
    reason = "The running executable was moved or replaced";
  } else if (bridge[0] != '/') {
    reason = "The sharp bridge path must be absolute";
  } else {
    void *library = dlopen(bridge, RTLD_NOW | RTLD_GLOBAL);
    if (library) sharp_init = (SharpInit)dlsym(library, "bt_sharp_init");
    if (!sharp_init) reason = dlerror();
  }
  if (!sharp_init) {
    static const char format[] = "Cannot load Bloodtest's sharp bridge. Reinstall "
                                 "bloodtest, or run make in a source checkout: %s";
    if (!reason) reason = "Invalid sharp bridge";
    size_t size = sizeof format + strlen(reason);
    sharp_failure = malloc(size);
    if (!sharp_failure)
      abort();
    snprintf(sharp_failure, size, format, reason);
  }
  free(bridge);
}

static bool sharp_file(const char *name, const char *platform) {
  size_t prefix = strlen(platform);
  if (strncmp(name, platform, prefix))
    return false;
  for (size_t i = 0; i < sizeof bt_sharp_versions / sizeof *bt_sharp_versions; i++) {
    size_t length = strlen(bt_sharp_versions[i]);
    if (!strncmp(name + prefix, bt_sharp_versions[i], length) &&
        !strcmp(name + prefix + length, ".node"))
      return true;
  }
  return false;
}

// Returns undefined without a path, unless the host selected an addon.
static JSValueRef sharp_binding(JSContextRef ctx, JSObjectRef fn,
                                JSObjectRef self, size_t argc,
                                const JSValueRef args[], JSValueRef *error) {
#ifdef __APPLE__
  static const char platform[] = "/sharp-darwin-arm64-";
#else
  static const char platform[] = "/sharp-linux-x64-";
#endif
  const char *override = getenv("BLOODTEST_SHARP_ADDON");
  if (!argc && !(override && *override))
    return JSValueMakeUndefined(ctx);
  char *addon = argc ? argument(ctx, args[0]) : strdup(override);
  const char *failure = NULL, *name = addon ? strrchr(addon, '/') : NULL;
  JSValueRef binding = NULL;
  if (!addon || addon[0] != '/')
    failure = "The sharp addon path must be absolute";
  else if (!sharp_file(name, platform))
    failure = bt_sharp_expected;
  else {
    pthread_once(&sharp_once, load_sharp_bridge);
    if (sharp_init)
      binding = sharp_init(ctx, addon, error);
    else
      failure = sharp_failure;
  }
  free(addon);
  if (!failure)
    return binding;
  JSValueRef message = text_value(ctx, failure);
  *error = JSObjectMakeError(ctx, 1, &message, NULL);
  return JSValueMakeUndefined(ctx);
}

#include "vm.h"

static void bootstrap(File *f, JSContextGroupRef group) {
  pthread_once(&strings_once, init_strings);
  JSValueRef err = NULL;
  JSGlobalContextRef ctx = f->ctx = new_context(group);
  if (!f->run) {
    const size_t count = sizeof s_host_args / sizeof *s_host_args;
    JSObjectRef initialize =
        JSObjectMakeFunction(ctx, NULL, count, s_host_args, s_runtime, NULL, 1, &err);
    if (initialize) {
      JSValueRef host[] = {
          JSObjectMakeFunctionWithCallback(ctx, NULL, library_source),
          JSObjectMakeFunctionWithCallback(ctx, NULL, fs_call),
          JSObjectMakeFunctionWithCallback(ctx, NULL, crypto_call),
          JSObjectMakeFunctionWithCallback(ctx, NULL, host_time),
          JSObjectMakeFunctionWithCallback(ctx, NULL, system_call),
          JSObjectMakeFunctionWithCallback(ctx, NULL, binary_call),
          JSObjectMakeFunctionWithCallback(ctx, NULL, heap_call),
          JSObjectMakeFunctionWithCallback(ctx, NULL, begin_callback),
          JSObjectMakeFunctionWithCallback(ctx, NULL, sharp_binding),
          JSObjectMakeFunctionWithCallback(ctx, NULL, realm_call)};
      _Static_assert(sizeof host / sizeof *host == sizeof s_host_args / sizeof *s_host_args,
                     "Host argument count must match the runtime bootstrap");
      JSValueRef fn =
          JSObjectCallAsFunction(ctx, initialize, NULL, count, host, &err);
      if (fn && JSValueIsObject(ctx, fn))
        f->run = (JSObjectRef)fn;
    }
    if (!f->run)
      return;
    JSValueProtect(ctx, f->run);
    // Test code may install indexed setters on built-in prototypes while
    // later imports are still pending. Never write through such a setter.
    f->factories = JSObjectMake(ctx, NULL, NULL);
    JSObjectSetPrototype(ctx, f->factories, JSValueMakeNull(ctx));
    JSValueProtect(ctx, f->factories);
    JSGlobalContextSetUnhandledRejectionCallback(
        ctx, JSObjectMakeFunctionWithCallback(ctx, NULL, unhandled), &err);
    if (err) {
      JSValueUnprotect(ctx, f->run);
      f->run = NULL;
    }
  }
}

static void boot(void *opaque) { bootstrap(opaque, NULL); }

// Timer callbacks run on the owning VM thread. The VM's CPU watchdog cannot
// bound sleeps, so the timer queue also has a monotonic wall-time limit.
static int64_t drain_timers(File *f, JSObjectRef state) {
  JSContextRef ctx = f->ctx;
  JSValueRef err = NULL;
  JSValueRef tick = JSObjectGetProperty(ctx, state, s_tick, &err);
  if (err)
    return result(f, err, 1);
  if (!tick || !JSValueIsObject(ctx, tick))
    return 0;
  double queue_deadline = elapsed_ms() + 5000;
  for (;;) {
    JSValueRef value = JSObjectCallAsFunction(ctx, (JSObjectRef)tick, NULL, 0,
                                               NULL, &err);
    if (!value || err)
      return result(f, err, 1);
    if (rejected)
      return error(f, "Unhandled promise rejection");
    double delay = JSValueToNumber(ctx, value, &err);
    if (err)
      return result(f, err, 1);
    if (delay < 0)
      return 0;
    double deadline =
        f->callback_deadline ? f->callback_deadline : queue_deadline;
    if (!(elapsed_ms() + delay <= deadline))
      return error(f, f->callback_deadline
                          ? "Timer queue exceeded the test callback limit"
                          : "Timer queue exceeded the five-second limit");
    if (delay > 0) {
      long ms = (long)delay;
      struct timespec pause = {ms / 1000, (ms % 1000) * 1000000};
      nanosleep(&pause, NULL);
    }
  }
}

static bool lower_module(Module *m, bool track, bool bun, char **error);

// Run Go on its own stack. This worker never enters a JS context, and
// the caller joins it before using the newly installed source.
static void compile_deferred(void *opaque) {
  Module *m = opaque;
  Deferred *p = m->pending;
  char *code = bt_compile_leaf(p->path, p->source, (int)p->len, &p->error);
  if (!code)
    return;
  m->source = (JSStringRef)bt_prepare_source(code);
  m->has_async = strstr(code, "async") != NULL;
  m->has_exports = strstr(code, "__export") || strstr(code, "__toESM");
  lower_module(m, p->track, p->bun, &p->error);
  free(code);
}

// Factories live only in their file's realm. A module that is never imported
// at run time (a lazy import or a mock) needs no JavaScriptCore compilation.
// The compiler thread still validates source and owns all Go calls.
static JSObjectRef make_factory(File *f, size_t index, JSValueRef *err) {
  Module *m = &f->modules[index];
  if (m->factory)
    return m->factory;
  if (m->pending) {
    Deferred *p = m->pending;
    if (!p->error) {
      p->track = f->async_hooks;
      p->bun = f->bun_modules;
      wait_os_thread(start_os_thread(compile_deferred, m));
      --f->deferred;
    }
    if (p->error) {
      JSValueRef reason = text_value(f->ctx, p->error);
      *err = JSObjectMakeError(f->ctx, 1, &reason, NULL);
      return NULL;
    }
    discard_pending(p);
    m->pending = NULL;
  }
  JSStringRef code = f->bun_modules && m->bun_linked ? m->bun_linked : m->source;
  if (f->async_hooks && m->lowered)
    code = m->lowered;
  JSObjectRef fn =
      JSObjectMakeFunction(f->ctx, NULL, 2, s_factory_args, code, m->url, 1, err);
  if (!fn || *err)
    return NULL;
  // Root the function in the protected, private table before retaining
  // its address. install() clears the pointer on every source change.
  JSObjectSetPropertyAtIndex(f->ctx, f->factories, (unsigned)index, fn, err);
  if (*err)
    return NULL;
  m->factory = fn;
  return fn;
}

static JSValueRef requested_factory(JSContextRef ctx, JSObjectRef fn,
                                    JSObjectRef self, size_t argc,
                                    const JSValueRef args[], JSValueRef *err) {
  File *f = running_file;
  if (!f || argc != 1 || !JSValueIsNumber(ctx, args[0]))
    return JSValueMakeUndefined(ctx);
  double index = JSValueToNumber(ctx, args[0], err);
  if (!(index >= 0 && index < f->count && index <= UINT32_MAX) ||
      index != (unsigned)index)
    return JSValueMakeUndefined(ctx);
  JSObjectRef result = make_factory(f, (size_t)index, err);
  return result ? result : JSValueMakeUndefined(ctx);
}

typedef struct {
  char *importer, *name, *path;
  int esm;
} ResolveCall;

static void resolve_worker(void *arg) {
  ResolveCall *call = arg;
  call->path = bt_require_resolve(call->importer, call->name, call->esm);
}

// (importer, name, esm) resolves a require() or import request. The importer is
// a slot or a path.
// (slot) returns its path and (path) returns its slot.
static JSValueRef resolve_module(JSContextRef ctx, JSObjectRef fn,
                                 JSObjectRef self, size_t argc,
                                 const JSValueRef args[], JSValueRef *err) {
  File *f = running_file;
  if (!f || !argc || argc > 3)
    return JSValueMakeUndefined(ctx);
  JSValueRef importer = args[0];
  if (JSValueIsNumber(ctx, args[0])) {
    double index = JSValueToNumber(ctx, args[0], err);
    if (!(index >= 0 && index < f->count && index <= UINT32_MAX) ||
        index != (unsigned)index)
      return JSValueMakeUndefined(ctx);
    importer = JSValueMakeString(ctx, f->modules[(size_t)index].url);
    if (argc == 1)
      return importer;
  } else if (!JSValueIsString(ctx, args[0]))
    return JSValueMakeUndefined(ctx);
  if (argc == 1) {
    JSStringRef path = JSValueToStringCopy(ctx, args[0], err);
    size_t slot = 0;
    while (path && slot < f->count && !JSStringIsEqual(path, f->modules[slot].url))
      slot++;
    if (path)
      JSStringRelease(path);
    return slot < f->count ? JSValueMakeNumber(ctx, (double)slot)
                           : JSValueMakeUndefined(ctx);
  }
  ResolveCall call = {.importer = argument(ctx, importer),
                      .name = argument(ctx, args[1]),
                      .esm = argc == 3 && JSValueToBoolean(ctx, args[2])};
  if (call.importer && call.name)
    on_go_thread(resolve_worker, &call);
  JSValueRef result = call.path ? text_value(ctx, call.path) : JSValueMakeUndefined(ctx);
  free(call.importer);
  free(call.name);
  free(call.path);
  return result;
}

// A running configuration asks the compiler for environment files and the
// location of packages. Go must not run on a thread that JSC scans.
typedef struct {
  char *request, *reply;
} ConfigCall;

static void config_worker(void *arg) {
  ConfigCall *call = arg;
  call->reply = bt_config_request(call->request);
}

static JSValueRef config_call(JSContextRef ctx, JSObjectRef fn, JSObjectRef self,
                              size_t argc, const JSValueRef args[], JSValueRef *err) {
  ConfigCall call = {.request = argc == 1 ? argument(ctx, args[0]) : NULL};
  if (call.request)
    on_go_thread(config_worker, &call);
  JSValueRef result = call.reply ? text_value(ctx, call.reply) : JSValueMakeUndefined(ctx);
  free(call.request);
  free(call.reply);
  return result;
}

static int64_t invoke(File *f, const char *filter, size_t n, const char *links,
                      size_t len) {
  JSValueRef err = NULL;
  JSGlobalContextRef ctx = f->ctx;
  if (!f->run)
    return error(f, "Could not initialize JavaScriptCore");
  bool lazy = f->deferred || f->count >= 16;
  if (!lazy)
    for (size_t i = 0; i < f->count; ++i)
      if (!make_factory(f, i, &err))
        return result(f, err, 1);
  if (len) {
    if (f->links)
      JSValueUnprotect(ctx, f->links);
    JSStringRef data = string(links, len);
    f->links = JSValueMakeFromJSONString(ctx, data);
    JSStringRelease(data);
    if (f->links)
      JSValueProtect(ctx, f->links);
  }
  if (!f->links)
    return error(f, "Invalid dependency table");
  // The graph already owns canonical paths. Do not expose the factory table
  // or ask a JS callback to compile or resolve files.
  JSValueRef paths = JSValueMakeUndefined(ctx);
  if (f->bun_modules) {
    JSObjectRef table = JSObjectMake(ctx, NULL, NULL);
    JSObjectSetPrototype(ctx, table, JSValueMakeNull(ctx));
    for (size_t i = 0; i < f->count; i++) {
      JSObjectSetPropertyAtIndex(ctx, table, (unsigned)i,
                                 JSValueMakeString(ctx, f->modules[i].url), &err);
      if (err)
        return result(f, err, 1);
    }
    paths = table;
  }
  JSStringRef name = string(filter, n);
  JSObjectRef factories = lazy ? JSObjectMakeFunctionWithCallback(ctx, NULL, requested_factory)
                                : f->factories;
  JSValueRef args[] = {JSValueMakeString(ctx, name), factories, f->links,
                       JSValueMakeNumber(ctx, f->selector),
                       JSValueMakeBoolean(ctx, f->async_hooks),
                       JSValueMakeString(ctx, f->modules[0].url), paths,
                       JSObjectMakeFunctionWithCallback(ctx, NULL, resolve_module),
                       JSObjectMakeFunctionWithCallback(ctx, NULL, config_call)};
  JSStringRelease(name);
  rejected = 0;
  JSValueRef state = JSObjectCallAsFunction(ctx, f->run, NULL,
                                           sizeof args / sizeof *args, args, &err);
  if (rejected)
    return error(f, "Unhandled promise rejection");
  if (!state || !JSValueIsObject(ctx, state))
    return result(f, err, 1);
  int64_t failed = drain_timers(f, (JSObjectRef)state);
  // A lost rejection often explains why the timers or the report never settled.
  if (has_unhandled_rejection(f))
    return error(f, "Unhandled promise rejection");
  if (failed)
    return failed;
  // Promise jobs drain at the outermost JSC API boundary.
  JSValueRef report = JSObjectGetProperty(ctx, (JSObjectRef)state, s_report, &err);
  if (!report || !JSValueIsString(ctx, report))
    return error(
        f, "Promise did not settle. No pending timers.");
  return result(f, report, 0);
}

// KEEP leaves teardown to the caller, either a standby refill or process exit.
enum { FRESH, HOT, BATCH, KEEP };
typedef struct {
  File *file;
  uint32_t mode;
  const char *filter, *links;
  size_t filter_len, links_len;
  int64_t result;
} Run;

// Isolated scripts can reuse a VM, but must have fresh globals,
// prototypes, module tables and test APIs. Only one context
// may use a group at a time: its watchdog and promise queue are VM-wide.
typedef struct {
  bool busy;
  JSContextGroupRef group;
  unsigned uses;
} Worker;
static Worker workers[MAX_WORKERS];
static pthread_mutex_t pool_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t available = PTHREAD_COND_INITIALIZER;

// Prefer the first idle slot so a narrow batch reuses warm groups. A slow
// file must not block a sibling while another slot is available. The lock
// protects reservations only, never creation, execution or collection.
static Worker *acquire_worker(bool related) {
  size_t count = related ? (worker_limit < 8 ? worker_limit : 8) : worker_limit;
  pthread_mutex_lock(&pool_lock);
  for (;;) {
    for (size_t i = 0; i < count; i++) {
      if (!workers[i].busy) {
        workers[i].busy = true;
        pthread_mutex_unlock(&pool_lock);
        return &workers[i];
      }
    }
    pthread_cond_wait(&available, &pool_lock);
  }
}

static void run_js(void *opaque) {
  Run *run = opaque;
  File *f = run->file;
  Worker *worker = NULL;
  // bun:jsc can inspect the heap, which a pooled VM shares with earlier files.
  if (!f->ctx && f->pooled && !f->bun_modules && run->mode == BATCH) {
    worker = acquire_worker(f->selector != 0);
    if (!worker->group)
      worker->group = JSContextGroupCreate();
  }
  if (!f->ctx)
    bootstrap(f, worker ? worker->group : NULL);
  JSContextGroupRef vm = JSContextGetGroup(f->ctx);
  f->callback_deadline = 0;
  JSContextGroupSetExecutionTimeLimit(vm, 5.0, should_terminate, f);
  running_file = f;
  run->result = invoke(f, run->filter, run->filter_len, run->links,
                       run->links_len);
  forget_rejections(f);
  running_file = NULL;
  JSContextGroupClearExecutionTimeLimit(vm);
  if (worker) {
    release(f);
    // Released realms can stay alive until the VM's next collection.
    // Bound retention and immediately retire any interrupted VM.
    if (run->result <= 0 || ++worker->uses == 16) {
      JSContextGroupRelease(worker->group);
      worker->group = NULL;
      worker->uses = 0;
    }
    pthread_mutex_lock(&pool_lock);
    worker->busy = false;
    pthread_cond_broadcast(&available);
    pthread_mutex_unlock(&pool_lock);
  } else if (run->mode == FRESH || (run->mode == HOT && run->result <= 0))
    release(f);
}

static char *path_of(File *f) {
  size_t cap = JSStringGetMaximumUTF8CStringSize(f->modules[0].url);
  char *path = malloc(cap);
  if (!path)
    abort();
  JSStringGetUTF8CString(f->modules[0].url, path, cap);
  return path;
}

// Skip destroying VMs and caches that the system reclaims at once.
void bt_quit(int32_t status) { _exit(status); }

static void renew(void *opaque) {
  release(opaque);
  boot(opaque);
}

// Link Bun export cells before lowering async functions. Both transforms
// happen on the compiler thread, including for deferred leaf modules.
static JSStringRef transform_factory(JSStringRef original, char **error,
                                     char *(*transform)(char *, char **)) {
  size_t cap = JSStringGetMaximumUTF8CStringSize(original);
  char *source = malloc(cap);
  if (!source || !JSStringGetUTF8CString(original, source, cap))
    abort();
  char *code = transform(source, error);
  free(source);
  if (*error)
    return NULL;
  JSStringRef result = code ? JSStringCreateWithUTF8CString(code)
                            : JSStringRetain(original);
  free(code);
  return result;
}

static bool lower_module(Module *m, bool track, bool bun, char **error) {
  if (!m->source)
    return true; // Deferred until compile_deferred installs the source.
  if (bun && m->has_exports && !m->bun_linked) {
    m->bun_linked = transform_factory(m->source, error, bt_link_bun);
    if (!m->bun_linked)
      return false;
  }
  if (!track || !m->has_async || m->lowered)
    return true;
  JSStringRef source = bun && m->bun_linked ? m->bun_linked : m->source;
  if (m->shared && source == m->source) {
    pthread_mutex_lock(&m->shared->mu);
    if (!m->shared->lowered)
      m->shared->lowered = transform_factory(source, error, bt_lower_async);
    if (m->shared->lowered)
      m->lowered = JSStringRetain(m->shared->lowered);
    pthread_mutex_unlock(&m->shared->mu);
    return m->lowered != NULL;
  }
  m->lowered = transform_factory(source, error, bt_lower_async);
  return m->lowered != NULL;
}

// Switching modes in a hot VM invalidates its factories and any derived
// async source, since the original and the linked source may differ.
static bool prepare_context(File *f) {
  int track = 0;
  bool bun = false;
  for (size_t i = 0; i < f->count; i++) {
    track |= f->modules[i].async_hooks;
    bun |= f->modules[i].bun_modules;
  }
  bool changed = bun != f->bun_modules;
  if ((track != f->async_hooks || changed) && f->links)
    reset(f);
  f->async_hooks = track;
  f->bun_modules = bun;
  if (changed) {
    for (size_t i = 0; i < f->count; i++) {
      Module *m = &f->modules[i];
      if (m->lowered) {
        JSStringRelease(m->lowered);
        m->lowered = NULL;
      }
    }
  }
  if (!track && !bun)
    return true;
  for (size_t i = 0; i < f->count; i++)
    if (!lower_module(&f->modules[i], track, bun, &f->text))
      return false;
  return true;
}

int64_t bt_run(File *f, uint32_t mode, const char *filter, size_t n,
               const char *links, size_t len, File *standby) {
  free(f->text);
  f->text = NULL;
  if (!f->bundled && !prepare_context(f))
    return -(int64_t)strlen(f->text);
  File *vm = standby ? standby : f;
  join_boot(vm);
  if (standby) {
    // Lend only the compiled source. The file retains ownership and can
    // disappear or change as soon as the report has been returned.
    vm->async_hooks = f->async_hooks;
    vm->bun_modules = f->bun_modules;
    vm->modules = f->modules;
    vm->count = f->count;
  }
  Run run = {vm, standby ? KEEP : mode, filter, links, n, len, 0};
  on_vm_thread(run_js, &run);
  if (standby) {
    f->text = vm->text;
    vm->text = NULL;
    for (size_t i = 0; i < f->count; i++)
      f->modules[i].factory = NULL;
    vm->modules = NULL;
    vm->count = 0;
    vm->starting = start_task(renew, vm);
  } else if (mode == BATCH && f->ctx) {
    // Bound memory in large batches. A single final VM exits with the CLI.
    f->starting = start_task(release, f);
  }
  if (f->bundled && run.result && f->text && !strstr(f->text, "\"failed\":0")) {
    char *url = path_of(f), *text = bt_locate(url, f->text);
    free(url);
    free(f->text);
    f->text = text;
    int64_t len = (int64_t)strlen(text);
    return run.result < 0 ? -len : len;
  }
  return run.result;
}

// Run one generated script in a VM of its own and return its report. The
// compiler calls this for a configuration that it cannot read statically.
char *bt_script(const char *path, const char *code, const char *links,
                size_t *length, int *failed) {
  File *f = new_file();
  install(f, 0, path, JSStringCreateWithUTF8CString(code));
  int64_t n = bt_run(f, FRESH, "", 0, links, strlen(links), NULL);
  char *text = f->text;
  f->text = NULL;
  *failed = n <= 0;
  *length = text ? strlen(text) : 0;
  bt_destroy(f);
  return text;
}

// Evaluate the configuration for the next batch. A clean VM can start meanwhile.
int64_t bt_vitest(File *f, const char *options, size_t n) {
  free(f->text);
  f->text = bt_vitest_plan((char *)options, n);
  return (int64_t)strlen(f->text);
}

int64_t bt_rstest(File *f, const char *options, size_t n) {
  free(f->text);
  f->text = bt_rstest_plan((char *)options, n);
  return (int64_t)strlen(f->text);
}

int64_t bt_jest(File *f, const char *options, size_t n) {
  free(f->text);
  f->text = bt_jest_plan((char *)options, n);
  return (int64_t)strlen(f->text);
}

int64_t bt_compiler_inputs(File *f, const char *path, size_t n) {
  char *name = strndup(path, n);
  free(f->text);
  f->text = bt_svelte_inputs(name);
  free(name);
  return (int64_t)strlen(f->text);
}

int64_t bt_resolve(File *f, const char *path, size_t n, const char *spec,
                   size_t m) {
  char *dir = strndup(path, n), *name = strndup(spec, m);
  free(f->text);
  f->text = bt_package(dir, name);
  free(dir);
  free(name);
  return (int64_t)strlen(f->text);
}
