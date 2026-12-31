// Node-API for BloodJS. An addon runs on a stack of its own. Whenever it needs
// the VM, ask() switches back to the VM's stack with a message, and the VM
// answers through bn_step(). So no C frame ever calls into Blood, and a value
// is only a checked slot number here. See engine/napi.blood for the other half.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <math.h>
#include <pthread.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#ifdef __APPLE__
#include <malloc/malloc.h>
#include <sys/event.h>
#elif defined(__GLIBC__)
#include <malloc.h>
#endif

// The ABI types of node_api.h, version 10.
typedef enum {
  napi_ok, napi_invalid_arg, napi_object_expected, napi_string_expected, napi_name_expected, napi_function_expected,
  napi_number_expected, napi_boolean_expected, napi_array_expected, napi_generic_failure, napi_pending_exception,
  napi_cancelled, napi_escape_called_twice, napi_handle_scope_mismatch, napi_callback_scope_mismatch, napi_queue_full,
  napi_closing, napi_bigint_expected, napi_date_expected, napi_arraybuffer_expected, napi_detachable_arraybuffer_expected,
  napi_would_deadlock, napi_no_external_buffers_allowed, napi_cannot_run_js,
  // Only between the VM and this file: a weak reference whose value is gone.
  value_gone = 100,
} napi_status;
typedef struct env *napi_env;
typedef struct slot *napi_value;
typedef struct ref *napi_ref;
typedef struct scope *napi_handle_scope;
typedef struct info *napi_callback_info;
typedef struct deferred *napi_deferred;
typedef struct work *napi_async_work;
typedef struct tsfn *napi_threadsafe_function;
typedef struct token *napi_token;
typedef napi_value (*napi_callback)(napi_env, napi_callback_info);
typedef napi_value (*napi_init)(napi_env, napi_value);
typedef void (*napi_finalize)(napi_env, void *data, void *hint);
typedef void (*napi_cleanup_hook)(void *);
typedef void (*napi_execute)(napi_env, void *);
typedef void (*napi_complete)(napi_env, napi_status, void *);
typedef void (*napi_call_js)(napi_env, napi_value, void *context, void *data);
typedef struct { const char *error_message; void *engine_reserved; uint32_t engine_error_code; napi_status error_code; } napi_extended_error_info;
typedef struct { uint32_t major, minor, patch; const char *release; } napi_node_version;
typedef struct { uint64_t lower, upper; } napi_type_tag;
typedef struct {
  const char *utf8name; napi_value name; napi_callback method, getter, setter; napi_value value; int attributes; void *data;
} napi_property_descriptor;
typedef struct {
  int nm_version; unsigned nm_flags; const char *nm_filename; napi_init nm_register_func; const char *nm_modname;
  void *nm_priv, *reserved[4];
} napi_module;
enum { napi_static = 1 << 10 };
#define AUTO_LENGTH SIZE_MAX
#define NAPI_LEVEL 10

// Slots that every VM fills before the first call.
enum { SLOT_UNDEFINED = 1, SLOT_NULL, SLOT_FALSE, SLOT_TRUE, SLOT_GLOBAL, SLOT_EXCEPTION, SLOT_FIRST };

struct list { struct list *prev, *next; };
struct function { struct list link; napi_env env; napi_callback cb; void *data; };
struct box { struct list link; napi_env env; void *data, *hint; napi_finalize finalize; };
struct ref { struct list link; napi_env env; uint32_t count; };
struct hook { struct list link; napi_cleanup_hook run; void *arg; };
struct deferred { struct list link; };
struct scope { uint64_t base, slot; bool escaped; };
struct info { struct function *fn; size_t argc; uint64_t base; };

#define MAGIC 0x626c6f6f646e6170ull
struct env {
  uint64_t magic; // First, so that an env of the sharp bridge can be told apart.
  struct env *next;
  struct vm *vm;
  napi_init init;
  napi_extended_error_info error;
  bool pending;
  int32_t level;
  unsigned scopes, callback_scopes;
  struct list functions, boxes, refs, hooks, deferreds;
  struct box instance;
  int64_t external;
  char *url;
};

struct job {
  enum { JOB_INIT, JOB_CALL, JOB_FINALIZE, JOB_TURN, JOB_CLOSE } kind;
  napi_env env;
  struct info info;
  struct box *box;
  struct event *event;
};
struct fiber {
  void *sp, *back;
  struct fiber *outer; // The next idle one, too.
  bool finished, dead;
  struct job job;
  napi_value result;
};
struct event {
  struct event *next;
  enum { EVENT_WORK, EVENT_CALL, EVENT_FINAL } kind;
  void *target, *data;
};
struct vm {
  struct env *envs;
  struct fiber *active, *idle;
  pthread_t thread;
  // Creation stamps of the slots below top. A stale value has another stamp.
  uint32_t *stamps, stamp;
  uint64_t top, room;
  uint64_t *out;
  size_t out_size, out_room;
  const uint64_t *in;
  size_t in_size;
  // Everything below is guarded by queue_lock.
  struct event *first, *last;
  int wake[2];
  bool signalled;
  uint64_t open, held, running;
};

struct work {
  struct work *next;
  napi_env env;
  struct vm *vm;
  napi_execute execute;
  napi_complete complete;
  void *data;
  enum { WORK_IDLE, WORK_QUEUED, WORK_RUNNING, WORK_DONE, WORK_CANCELLED } state;
  bool deleted;
};
struct tsfn {
  struct tsfn *next;
  napi_env env; // NULL once the environment is gone.
  struct vm *vm;
  pthread_cond_t space;
  size_t limit, count, threads;
  void *context, *finalize_data;
  napi_finalize finalize;
  napi_call_js call;
  bool function, held, closing, finished;
};

static pthread_mutex_t queue_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t work_ready = PTHREAD_COND_INITIALIZER, work_done = PTHREAD_COND_INITIALIZER;
static struct work *work_first, *work_last;
static struct tsfn *tsfns;
static unsigned workers, workers_idle;
static napi_node_version node_version = {0, 0, 0, "node"};
static _Thread_local const uint8_t *noted;
static _Thread_local struct vm *spoke;

static void *must(void *memory) {
  if (!memory) { fputs("BloodJS: out of memory in a native addon\n", stderr); abort(); }
  return memory;
}
static void list_open(struct list *list) { list->prev = list->next = list; }
static void list_add(struct list *list, struct list *item) {
  item->next = list->next; item->prev = list; list->next->prev = item; list->next = item;
}
static void list_drop(struct list *item) { item->prev->next = item->next; item->next->prev = item->prev; }

// Stacks

enum { STACK_SIZE = 16 << 20 };
void bn_switch(void **from, void *to) __asm__("bn_switch");
void bn_begin(void) __asm__("bn_begin");
#if !defined(__aarch64__) && !defined(__x86_64__)
#error "Unsupported processor"
#endif
#if defined(__aarch64__)
__asm__(".text\n.p2align 2\n"
        "bn_switch:\n"
        "  sub sp, sp, #160\n"
        "  stp x19, x20, [sp]\n  stp x21, x22, [sp, #16]\n  stp x23, x24, [sp, #32]\n  stp x25, x26, [sp, #48]\n"
        "  stp x27, x28, [sp, #64]\n  stp x29, x30, [sp, #80]\n"
        "  stp d8, d9, [sp, #96]\n  stp d10, d11, [sp, #112]\n  stp d12, d13, [sp, #128]\n  stp d14, d15, [sp, #144]\n"
        "  mov x9, sp\n  str x9, [x0]\n  mov sp, x1\n"
        "  ldp x19, x20, [sp]\n  ldp x21, x22, [sp, #16]\n  ldp x23, x24, [sp, #32]\n  ldp x25, x26, [sp, #48]\n"
        "  ldp x27, x28, [sp, #64]\n  ldp x29, x30, [sp, #80]\n"
        "  ldp d8, d9, [sp, #96]\n  ldp d10, d11, [sp, #112]\n  ldp d12, d13, [sp, #128]\n  ldp d14, d15, [sp, #144]\n"
        "  add sp, sp, #160\n  ret\n"
        "bn_begin:\n  mov x0, x20\n  mov x29, xzr\n  mov x30, xzr\n  br x19\n");
#else
__asm__(".text\n.p2align 4\n"
        "bn_switch:\n"
        "  pushq %rbp\n  pushq %rbx\n  pushq %r12\n  pushq %r13\n  pushq %r14\n  pushq %r15\n"
        "  subq $8, %rsp\n  stmxcsr (%rsp)\n  fnstcw 4(%rsp)\n"
        "  movq %rsp, (%rdi)\n  movq %rsi, %rsp\n"
        "  ldmxcsr (%rsp)\n  fldcw 4(%rsp)\n  addq $8, %rsp\n"
        "  popq %r15\n  popq %r14\n  popq %r13\n  popq %r12\n  popq %rbx\n  popq %rbp\n  ret\n"
        "bn_begin:\n  movq %r12, %rdi\n  xorl %ebp, %ebp\n  pushq $0\n  jmpq *%rbx\n");
#endif

static void run_job(struct fiber *fiber, struct vm *vm);
struct start { struct fiber *fiber; struct vm *vm; };

// The next turn of a finished stack starts here again.
static void fiber_main(struct start *start) {
  struct fiber *fiber = start->fiber;
  struct vm *vm = start->vm;
  for (;;) {
    run_job(fiber, vm);
    fiber->finished = true;
    bn_switch(&fiber->sp, fiber->back);
  }
}

static struct fiber *fiber_new(struct vm *vm) {
  struct fiber *fiber = vm->idle;
  if (fiber) { vm->idle = fiber->outer; return fiber; }
  size_t page = (size_t)sysconf(_SC_PAGESIZE);
  uint8_t *stack = mmap(NULL, STACK_SIZE, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON | MAP_NORESERVE, -1, 0);
  if (stack == MAP_FAILED || mprotect(stack, page, PROT_NONE)) return NULL;
  // The record and its start block live at the far end of the stack itself.
  uint8_t *end = stack + STACK_SIZE - ((sizeof *fiber + sizeof(struct start) + 63) & ~(size_t)63);
  fiber = (struct fiber *)end;
  struct start *start = (struct start *)(fiber + 1);
  *start = (struct start){fiber, vm};
  void **sp;
#if defined(__aarch64__)
  sp = (void **)(end - 160);
  sp[0] = (void *)fiber_main;
  sp[1] = start;
  sp[11] = (void *)bn_begin;
#else
  // Return address, six registers and the two control words.
  sp = (void **)(end - 64);
  uint32_t *control = (uint32_t *)sp;
  __asm__("stmxcsr %0\n\tfnstcw %1" : "=m"(control[0]), "=m"(control[1]));
  sp[4] = start;                 // r12
  sp[5] = (void *)fiber_main;    // rbx
  sp[7] = (void *)bn_begin;
#endif
  fiber->sp = sp;
  return fiber;
}

static void fiber_free(struct fiber *fiber) {
  size_t page = (size_t)sysconf(_SC_PAGESIZE);
  uintptr_t end = ((uintptr_t)fiber + page) & ~(uintptr_t)(page - 1);
  munmap((void *)(end - STACK_SIZE), STACK_SIZE);
}

// Messages. Words, then text. The VM reads and writes them as little-endian.

enum { OUT_KIND, OUT_FLAGS, OUT_TOP, OUT_A, OUT_B, OUT_C, OUT_ARGS, OUT_WORDS = OUT_ARGS + 6 };
enum { KIND_DONE, KIND_ASK, KIND_ERROR, KIND_NONE };
enum { FLAG_HELD = 1, FLAG_OPEN = 2, FLAG_MORE = 4 };
enum { WANT_NOTHING, WANT_VALUE, WANT_NUMBER, WANT_TEXT };
enum { IN_VM, IN_VERB, IN_A, IN_B, IN_C, IN_D, IN_WORDS };
enum { VERB_OPEN, VERB_INIT, VERB_CALL, VERB_REPLY, VERB_TURN, VERB_FINALIZE, VERB_KILL, VERB_CLOSE, VERB_WAKE };

static uint64_t *say(struct vm *vm, uint64_t kind, size_t text) {
  size_t size = OUT_WORDS * 8 + text;
  if (size > vm->out_room) {
    vm->out_room = size * 2;
    vm->out = must(realloc(vm->out, vm->out_room));
  }
  vm->out_size = size;
  memset(vm->out, 0, OUT_WORDS * 8);
  vm->out[OUT_KIND] = kind;
  vm->out[OUT_TOP] = vm->top;
  return vm->out;
}

static void set_top(struct vm *vm, uint64_t top) {
  if (top < vm->top) vm->stamp++;
  if (top > vm->room) {
    vm->room = top * 2;
    vm->stamps = must(realloc(vm->stamps, vm->room * sizeof *vm->stamps));
  }
  for (uint64_t i = vm->top; i < top; i++) vm->stamps[i] = vm->stamp;
  vm->top = top;
}
static napi_value value_of(struct vm *vm, uint64_t slot) {
  return (napi_value)(uintptr_t)(slot | (uint64_t)(slot < SLOT_FIRST ? 0 : vm->stamps[slot]) << 32);
}
// Zero for a value of a closed scope.
static uint64_t slot_of(struct vm *vm, napi_value value) {
  uint64_t slot = (uint32_t)(uintptr_t)value, stamp = (uint64_t)(uintptr_t)value >> 32;
  if (slot < SLOT_FIRST) return stamp ? 0 : slot;
  return slot < vm->top && vm->stamps[slot] == (uint32_t)stamp ? slot : 0;
}

static napi_status set(napi_env env, napi_status status) {
  env->error = (napi_extended_error_info){.error_code = status};
  return status;
}
static napi_status refuse(napi_env env, const char *message) {
  env->error = (napi_extended_error_info){.error_code = napi_generic_failure, .error_message = message};
  return napi_generic_failure;
}

struct ask {
  const char *op; // A name in the table of engine/napi_js.blood or napi.blood.
  int want;
  unsigned values; // Bit i is set if args[i] is a napi_value.
  uint64_t args[6];
  const void *text;
  size_t size;
  // The answer. Its text lives until the next question.
  uint64_t slot;
  double number;
  const char *reply;
  size_t length;
};
#define N(x) ((uint64_t)(x))
#define V(x) ((uint64_t)(uintptr_t)(x))

// Whether this thread runs native code that the VM waits for.
static bool alive(napi_env env) {
  struct fiber *fiber = env->vm->active;
  return fiber && !fiber->dead && pthread_equal(env->vm->thread, pthread_self());
}

static napi_status ask(napi_env env, struct ask *q) {
  struct vm *vm = env->vm;
  struct fiber *fiber = vm->active;
  if (!fiber || !pthread_equal(vm->thread, pthread_self())) return refuse(env, "Node-API was called outside of a callback of its environment");
  if (fiber->dead) return set(env, napi_pending_exception);
  size_t name = strlen(q->op);
  uint64_t slots[6];
  for (int i = 0; i < 6; i++) {
    slots[i] = q->args[i];
    if (q->values >> i & 1 && !(slots[i] = slot_of(vm, (napi_value)(uintptr_t)q->args[i]))) return set(env, napi_invalid_arg);
  }
  uint64_t *out = say(vm, KIND_ASK, name + q->size);
  out[OUT_A] = name;
  out[OUT_B] = (uint64_t)q->want;
  out[OUT_C] = q->values | (q->text ? 64 : 0);
  memcpy(out + OUT_ARGS, slots, sizeof slots);
  memcpy((char *)(out + OUT_WORDS), q->op, name);
  if (q->size) memcpy((char *)(out + OUT_WORDS) + name, q->text, q->size);
  bn_switch(&fiber->sp, fiber->back);
  // Killed while it waited. The VM has a failure of its own to report.
  if (fiber->dead) return set(env, napi_pending_exception);
  napi_status status = (napi_status)vm->in[IN_A];
  set_top(vm, vm->in[IN_B]);
  q->slot = vm->in[IN_C];
  memcpy(&q->number, &vm->in[IN_C], 8);
  q->reply = (const char *)(vm->in + IN_WORDS);
  q->length = vm->in_size - IN_WORDS * 8;
  // The flag stands for a pending exception beside another status.
  if (status == napi_pending_exception || status & 256) env->pending = true;
  return set(env, status & 255);
}

static napi_status ask_value(napi_env env, struct ask q, napi_value *result) {
  q.want = WANT_VALUE;
  napi_status status = ask(env, &q);
  if (status == napi_ok && result) *result = value_of(env->vm, q.slot);
  return status;
}
static napi_status ask_number(napi_env env, struct ask q, double *result) {
  q.want = WANT_NUMBER;
  napi_status status = ask(env, &q);
  if (status == napi_ok) *result = q.number;
  return status;
}
static napi_status ask_bool(napi_env env, struct ask q, bool *result) {
  double number;
  napi_status status = ask_number(env, q, &number);
  if (status == napi_ok) *result = number != 0;
  return status;
}
static napi_status tell(napi_env env, struct ask q) { return ask(env, &q); }

// The bytes behind an ArrayBuffer or a view. The VM never moves them again.
static napi_status address(napi_env env, napi_value value, void **data) {
  double offset;
  noted = NULL;
  napi_status status = ask_number(env, (struct ask){.op = "address", .values = 1, .args = {V(value)}}, &offset);
  if (status == napi_ok) *data = noted ? (void *)(noted + (size_t)offset) : NULL;
  return status;
}

// Exported functions

// Bloodtest's sharp bridge has the same names for JavaScriptCore. Its addons
// can find these symbols first, so they pass a foreign environment on.
void *bn_foreign;
static void *foreign(const char *name) { return bn_foreign ? dlsym(bn_foreign, name) : NULL; }
#define EXPORT __attribute__((visibility("default"), used))
#define API(name, params, args) \
  static napi_status do_##name params; \
  EXPORT napi_status name params { \
    if (!env) return napi_invalid_arg; \
    if (env->magic != MAGIC) { \
      napi_status (*other) params = (napi_status (*) params)foreign(#name); \
      return other ? other args : napi_generic_failure; \
    } \
    return do_##name args; \
  } \
  static napi_status do_##name params
#define NEED(x) do { if (!(x)) return set(env, napi_invalid_arg); } while (0)
// Whatever may run JavaScript refuses to do so while an exception is pending.
#define JS() do { if (env->pending) return set(env, napi_pending_exception); } while (0)

static const char *const messages[] = {
  NULL, "Invalid argument", "An object was expected", "A string was expected", "A string or symbol was expected", "A function was expected",
  "A number was expected", "A boolean was expected", "An array was expected", "Unknown failure", "An exception is pending",
  "The async work item was cancelled", "napi_escape_handle already called on scope", "Invalid handle scope usage", "Invalid callback scope usage",
  "Thread-safe function queue is full", "Thread-safe function handle is closing", "A bigint was expected", "A date was expected",
  "An arraybuffer was expected", "A detachable arraybuffer was expected", "Main thread would deadlock", "External buffers are not allowed",
  "Cannot run JavaScript",
};
API(napi_get_last_error_info, (napi_env env, const napi_extended_error_info **result), (env, result)) {
  NEED(result);
  if (!env->error.error_message && env->error.error_code <= napi_cannot_run_js) env->error.error_message = messages[env->error.error_code];
  *result = &env->error;
  return napi_ok;
}

static napi_status fixed(napi_env env, uint64_t slot, napi_value *result) {
  NEED(result);
  *result = value_of(env->vm, slot);
  return set(env, napi_ok);
}
API(napi_get_undefined, (napi_env env, napi_value *result), (env, result)) { return fixed(env, SLOT_UNDEFINED, result); }
API(napi_get_null, (napi_env env, napi_value *result), (env, result)) { return fixed(env, SLOT_NULL, result); }
API(napi_get_global, (napi_env env, napi_value *result), (env, result)) { return fixed(env, SLOT_GLOBAL, result); }
API(napi_get_boolean, (napi_env env, bool value, napi_value *result), (env, value, result)) { return fixed(env, value ? SLOT_TRUE : SLOT_FALSE, result); }

API(napi_create_object, (napi_env env, napi_value *result), (env, result)) { NEED(result); return ask_value(env, (struct ask){.op = "object"}, result); }
API(napi_create_array, (napi_env env, napi_value *result), (env, result)) { NEED(result); return ask_value(env, (struct ask){.op = "array"}, result); }
API(napi_create_array_with_length, (napi_env env, size_t length, napi_value *result), (env, length, result)) {
  NEED(result);
  return ask_value(env, (struct ask){.op = "array", .args = {length}}, result);
}
API(napi_create_double, (napi_env env, double value, napi_value *result), (env, value, result)) {
  NEED(result);
  struct ask q = {.op = "number"};
  memcpy(q.args, &value, 8);
  return ask_value(env, q, result);
}
API(napi_create_int32, (napi_env env, int32_t value, napi_value *result), (env, value, result)) { return do_napi_create_double(env, value, result); }
API(napi_create_uint32, (napi_env env, uint32_t value, napi_value *result), (env, value, result)) { return do_napi_create_double(env, value, result); }
API(napi_create_int64, (napi_env env, int64_t value, napi_value *result), (env, value, result)) { return do_napi_create_double(env, (double)value, result); }

// Text crosses as UTF-8. "units" also carries lone surrogates in three bytes.
static size_t put_unit(uint8_t *out, uint32_t c) {
  if (c < 0x80) { out[0] = (uint8_t)c; return 1; }
  if (c < 0x800) { out[0] = 0xc0 | c >> 6; out[1] = 0x80 | (c & 63); return 2; }
  if (c < 0x10000) { out[0] = 0xe0 | c >> 12; out[1] = 0x80 | (c >> 6 & 63); out[2] = 0x80 | (c & 63); return 3; }
  out[0] = 0xf0 | c >> 18; out[1] = 0x80 | (c >> 12 & 63); out[2] = 0x80 | (c >> 6 & 63); out[3] = 0x80 | (c & 63);
  return 4;
}
static napi_status text_value(napi_env env, const char *text, size_t length, napi_value *result) {
  if (text) { if (length == AUTO_LENGTH) length = strlen(text); }
  else NEED(length == 0);
  NEED(result && length <= INT_MAX);
  return ask_value(env, (struct ask){.op = "string", .text = text, .size = length}, result);
}
static napi_status wide_value(napi_env env, const void *text, size_t length, bool latin, napi_value *result) {
  const uint8_t *bytes = text;
  const uint16_t *units = text;
  if (!text) NEED(length == 0);
  else if (length == AUTO_LENGTH) { length = 0; while (latin ? bytes[length] : units[length]) length++; }
  NEED(result && length <= INT_MAX);
  uint8_t *out = must(malloc(length * 3 + 1));
  size_t size = 0;
  for (size_t i = 0; i < length; i++) {
    uint32_t c = latin ? bytes[i] : units[i];
    if (c >> 10 == 0x36 && i + 1 < length && units[i + 1] >> 10 == 0x37) c = 0x10000 + ((c & 1023) << 10) + (units[++i] & 1023);
    size += put_unit(out + size, c);
  }
  napi_status status = ask_value(env, (struct ask){.op = latin ? "string" : "units", .text = out, .size = size}, result);
  free(out);
  return status;
}
API(napi_create_string_utf8, (napi_env env, const char *text, size_t length, napi_value *result), (env, text, length, result)) { return text_value(env, text, length, result); }
API(napi_create_string_latin1, (napi_env env, const char *text, size_t length, napi_value *result), (env, text, length, result)) { return wide_value(env, text, length, true, result); }
API(napi_create_string_utf16, (napi_env env, const uint16_t *text, size_t length, napi_value *result), (env, text, length, result)) { return wide_value(env, text, length, false, result); }
API(node_api_create_property_key_utf8, (napi_env env, const char *text, size_t length, napi_value *result), (env, text, length, result)) { return text_value(env, text, length, result); }
API(node_api_create_property_key_latin1, (napi_env env, const char *text, size_t length, napi_value *result), (env, text, length, result)) { return wide_value(env, text, length, true, result); }
API(node_api_create_property_key_utf16, (napi_env env, const uint16_t *text, size_t length, napi_value *result), (env, text, length, result)) { return wide_value(env, text, length, false, result); }
// Node-API lets the engine copy the text and say so.
static napi_status external_text(napi_env env, void *text, size_t length, bool latin, napi_finalize finalize, void *hint, napi_value *result, bool *copied) {
  napi_status status = wide_value(env, text, length, latin, result);
  if (status != napi_ok) return status;
  if (copied) *copied = true;
  if (finalize) finalize(env, text, hint);
  return napi_ok;
}
API(node_api_create_external_string_latin1, (napi_env env, char *text, size_t length, napi_finalize finalize, void *hint, napi_value *result, bool *copied), (env, text, length, finalize, hint, result, copied)) {
  return external_text(env, text, length, true, finalize, hint, result, copied);
}
API(node_api_create_external_string_utf16, (napi_env env, uint16_t *text, size_t length, napi_finalize finalize, void *hint, napi_value *result, bool *copied), (env, text, length, finalize, hint, result, copied)) {
  return external_text(env, text, length, false, finalize, hint, result, copied);
}
API(napi_create_symbol, (napi_env env, napi_value description, napi_value *result), (env, description, result)) {
  NEED(result);
  return ask_value(env, (struct ask){.op = "symbol", .values = 1, .args = {description ? V(description) : SLOT_UNDEFINED, !description}}, result);
}
API(node_api_symbol_for, (napi_env env, const char *text, size_t length, napi_value *result), (env, text, length, result)) {
  napi_value name;
  napi_status status = text_value(env, text, length, result ? &name : NULL);
  return status ? status : ask_value(env, (struct ask){.op = "symbolFor", .values = 1, .args = {V(name)}}, result);
}

static napi_status error_value(napi_env env, unsigned kind, napi_value code, napi_value message, napi_value *result) {
  NEED(message && result);
  return ask_value(env, (struct ask){.op = "error", .values = 6, .args = {kind, code ? V(code) : SLOT_UNDEFINED, V(message)}}, result);
}
API(napi_create_error, (napi_env env, napi_value code, napi_value message, napi_value *result), (env, code, message, result)) { return error_value(env, 0, code, message, result); }
API(napi_create_type_error, (napi_env env, napi_value code, napi_value message, napi_value *result), (env, code, message, result)) { return error_value(env, 1, code, message, result); }
API(napi_create_range_error, (napi_env env, napi_value code, napi_value message, napi_value *result), (env, code, message, result)) { return error_value(env, 2, code, message, result); }
API(node_api_create_syntax_error, (napi_env env, napi_value code, napi_value message, napi_value *result), (env, code, message, result)) { return error_value(env, 3, code, message, result); }
API(napi_throw, (napi_env env, napi_value error), (env, error)) {
  JS();
  NEED(error);
  napi_status status = tell(env, (struct ask){.op = "throw", .values = 1, .args = {V(error)}});
  // The VM keeps the value in its own slot.
  if (status == napi_ok) env->pending = true;
  return status;
}
static napi_status throw_text(napi_env env, unsigned kind, const char *code, const char *message) {
  JS();
  uint64_t top = env->vm->top;
  napi_value error, text, tag = NULL;
  napi_status status = text_value(env, message, message ? AUTO_LENGTH : 0, &text);
  if (!status && code) status = text_value(env, code, AUTO_LENGTH, &tag);
  if (!status) status = error_value(env, kind, tag, text, &error);
  if (!status) status = do_napi_throw(env, error);
  if (alive(env)) set_top(env->vm, top);
  return status;
}
API(napi_throw_error, (napi_env env, const char *code, const char *message), (env, code, message)) { return throw_text(env, 0, code, message); }
API(napi_throw_type_error, (napi_env env, const char *code, const char *message), (env, code, message)) { return throw_text(env, 1, code, message); }
API(napi_throw_range_error, (napi_env env, const char *code, const char *message), (env, code, message)) { return throw_text(env, 2, code, message); }
API(node_api_throw_syntax_error, (napi_env env, const char *code, const char *message), (env, code, message)) { return throw_text(env, 3, code, message); }
API(napi_is_exception_pending, (napi_env env, bool *result), (env, result)) { NEED(result); *result = env->pending; return set(env, napi_ok); }
API(napi_get_and_clear_last_exception, (napi_env env, napi_value *result), (env, result)) {
  NEED(result);
  if (!env->pending) return fixed(env, SLOT_UNDEFINED, result);
  napi_status status = ask_value(env, (struct ask){.op = "caught"}, result);
  if (status == napi_ok) env->pending = false;
  return status;
}
API(napi_fatal_exception, (napi_env env, napi_value error), (env, error)) { JS(); NEED(error); return tell(env, (struct ask){.op = "fatal", .values = 1, .args = {V(error)}}); }
EXPORT _Noreturn void napi_fatal_error(const char *place, size_t place_size, const char *message, size_t size) {
  int a = place ? (int)(place_size == AUTO_LENGTH ? strlen(place) : place_size) : 0;
  int b = message ? (int)(size == AUTO_LENGTH ? strlen(message) : size) : 0;
  fprintf(stderr, "FATAL ERROR: %.*s %.*s\n", a, place ? place : "", b, message ? message : "");
  abort();
}

// Reading values
API(napi_typeof, (napi_env env, napi_value value, int *result), (env, value, result)) {
  NEED(value && result);
  double kind;
  napi_status status = ask_number(env, (struct ask){.op = "kind", .values = 1, .args = {V(value)}}, &kind);
  if (status == napi_ok) *result = (int)kind;
  return status;
}
API(napi_get_value_double, (napi_env env, napi_value value, double *result), (env, value, result)) {
  NEED(value && result);
  return ask_number(env, (struct ask){.op = "double", .values = 1, .args = {V(value)}}, result);
}
static uint32_t wrapped(double number) {
  if (!isfinite(number)) return 0;
  number = fmod(trunc(number), 4294967296.0);
  return (uint32_t)(int64_t)number;
}
API(napi_get_value_int32, (napi_env env, napi_value value, int32_t *result), (env, value, result)) {
  double number;
  NEED(value && result);
  napi_status status = do_napi_get_value_double(env, value, &number);
  if (status == napi_ok) *result = (int32_t)wrapped(number);
  return status;
}
API(napi_get_value_uint32, (napi_env env, napi_value value, uint32_t *result), (env, value, result)) {
  double number;
  NEED(value && result);
  napi_status status = do_napi_get_value_double(env, value, &number);
  if (status == napi_ok) *result = wrapped(number);
  return status;
}
API(napi_get_value_int64, (napi_env env, napi_value value, int64_t *result), (env, value, result)) {
  double number;
  NEED(value && result);
  napi_status status = do_napi_get_value_double(env, value, &number);
  if (status == napi_ok) *result = !isfinite(number) ? 0 : number >= 0x1p63 ? INT64_MAX : number <= -0x1p63 ? INT64_MIN : (int64_t)number;
  return status;
}
API(napi_get_value_bool, (napi_env env, napi_value value, bool *result), (env, value, result)) {
  NEED(value && result);
  return ask_bool(env, (struct ask){.op = "bool", .values = 1, .args = {V(value)}}, result);
}
enum { UTF8, LATIN1, UTF16 };
static napi_status read_text(napi_env env, napi_value value, void *buffer, size_t room, size_t *result, int form) {
  NEED(value);
  struct ask q = {.op = "text", .want = WANT_TEXT, .values = 1, .args = {V(value)}};
  napi_status status = ask(env, &q);
  if (status) return status;
  if (!buffer) NEED(result);
  else if (!room) { if (result) *result = 0; return napi_ok; }
  const uint8_t *in = (const uint8_t *)q.reply;
  size_t count = 0, limit = buffer ? room - 1 : SIZE_MAX;
  for (size_t i = 0; i < q.length;) {
    size_t width = in[i] < 0x80 ? 1 : in[i] < 0xe0 ? 2 : in[i] < 0xf0 ? 3 : 4;
    uint32_t c = width == 1 ? in[i] : in[i] & (0x7f >> width);
    for (size_t j = 1; j < width; j++) c = c << 6 | (in[i + j] & 63);
    size_t units = form == UTF8 ? width : c > 0xffff ? 2 : 1;
    if (count + units > limit) {
      // Half a pair still fits. Half a UTF-8 sequence never does.
      if (form != UTF8 && count < limit) {
        c = 0xd800 + ((c - 0x10000) >> 10);
        if (form == UTF16) ((uint16_t *)buffer)[count++] = (uint16_t)c;
        else ((uint8_t *)buffer)[count++] = (uint8_t)c;
      }
      break;
    }
    if (!buffer) count += units;
    else if (form == UTF8) {
      if (c >= 0xd800 && c <= 0xdfff) memcpy((char *)buffer + count, "\xef\xbf\xbd", 3);
      else memcpy((char *)buffer + count, in + i, width);
      count += width;
    } else {
      uint32_t pair[2] = {c, 0};
      if (units == 2) { pair[0] = 0xd800 + ((c - 0x10000) >> 10); pair[1] = 0xdc00 + (c & 1023); }
      for (size_t j = 0; j < units; j++, count++) {
        if (form == UTF16) ((uint16_t *)buffer)[count] = (uint16_t)pair[j];
        else ((uint8_t *)buffer)[count] = (uint8_t)pair[j];
      }
    }
    i += width;
  }
  if (buffer && form == UTF16) ((uint16_t *)buffer)[count] = 0;
  else if (buffer) ((char *)buffer)[count] = 0;
  if (result) *result = count;
  return napi_ok;
}
API(napi_get_value_string_utf8, (napi_env env, napi_value value, char *buffer, size_t room, size_t *result), (env, value, buffer, room, result)) { return read_text(env, value, buffer, room, result, UTF8); }
API(napi_get_value_string_latin1, (napi_env env, napi_value value, char *buffer, size_t room, size_t *result), (env, value, buffer, room, result)) { return read_text(env, value, buffer, room, result, LATIN1); }
API(napi_get_value_string_utf16, (napi_env env, napi_value value, uint16_t *buffer, size_t room, size_t *result), (env, value, buffer, room, result)) { return read_text(env, value, buffer, room, result, UTF16); }

// Simple questions about one value, and conversions of it.
#define VALUE_TO(op_, name) API(name, (napi_env env, napi_value value, napi_value *result), (env, value, result)) { \
    JS(); NEED(value && result); \
    return ask_value(env, (struct ask){.op = op_, .values = 1, .args = {V(value)}}, result); \
  }
VALUE_TO("toBoolean", napi_coerce_to_bool)
VALUE_TO("toNumber", napi_coerce_to_number)
VALUE_TO("toObject", napi_coerce_to_object)
VALUE_TO("toString", napi_coerce_to_string)
VALUE_TO("prototype", napi_get_prototype)
VALUE_TO("names", napi_get_property_names)
VALUE_TO("script", napi_run_script)
#define IS(op_, name) API(name, (napi_env env, napi_value value, bool *result), (env, value, result)) { \
    NEED(value && result); \
    return ask_bool(env, (struct ask){.op = op_, .values = 1, .args = {V(value)}}, result); \
  }
IS("isArray", napi_is_array)
IS("isError", napi_is_error)
IS("isPromise", napi_is_promise)
IS("isDate", napi_is_date)
IS("isArrayBuffer", napi_is_arraybuffer)
IS("isDetached", napi_is_detached_arraybuffer)
IS("isTypedArray", napi_is_typedarray)
IS("isDataView", napi_is_dataview)
IS("isView", napi_is_buffer)
API(napi_strict_equals, (napi_env env, napi_value a, napi_value b, bool *result), (env, a, b, result)) {
  JS();
  NEED(a && b && result);
  return ask_bool(env, (struct ask){.op = "same", .values = 3, .args = {V(a), V(b)}}, result);
}
API(napi_get_array_length, (napi_env env, napi_value value, uint32_t *result), (env, value, result)) {
  NEED(value && result);
  double length;
  napi_status status = ask_number(env, (struct ask){.op = "length", .values = 1, .args = {V(value)}}, &length);
  if (status == napi_ok) *result = (uint32_t)length;
  return status;
}

// Properties. A key is a value, a name or an index.
API(napi_set_property, (napi_env env, napi_value object, napi_value key, napi_value value), (env, object, key, value)) {
  JS(); NEED(object && key && value);
  return tell(env, (struct ask){.op = "set", .values = 7, .args = {V(object), V(key), V(value)}});
}
API(napi_get_property, (napi_env env, napi_value object, napi_value key, napi_value *result), (env, object, key, result)) {
  JS(); NEED(object && key && result);
  return ask_value(env, (struct ask){.op = "get", .values = 3, .args = {V(object), V(key)}}, result);
}
#define KEY_IS(op_, name) API(name, (napi_env env, napi_value object, napi_value key, bool *result), (env, object, key, result)) { \
    JS(); NEED(object && key); \
    bool answer; \
    napi_status status = ask_bool(env, (struct ask){.op = op_, .values = 3, .args = {V(object), V(key)}}, &answer); \
    if (status == napi_ok && result) *result = answer; \
    return status; \
  }
KEY_IS("has", napi_has_property)
KEY_IS("hasOwn", napi_has_own_property)
KEY_IS("delete", napi_delete_property)
API(napi_set_named_property, (napi_env env, napi_value object, const char *name, napi_value value), (env, object, name, value)) {
  JS(); NEED(object && name && value);
  return tell(env, (struct ask){.op = "set", .values = 5, .args = {V(object), 0, V(value)}, .text = name, .size = strlen(name)});
}
API(napi_get_named_property, (napi_env env, napi_value object, const char *name, napi_value *result), (env, object, name, result)) {
  JS(); NEED(object && name && result);
  return ask_value(env, (struct ask){.op = "get", .values = 1, .args = {V(object)}, .text = name, .size = strlen(name)}, result);
}
API(napi_has_named_property, (napi_env env, napi_value object, const char *name, bool *result), (env, object, name, result)) {
  JS(); NEED(object && name && result);
  return ask_bool(env, (struct ask){.op = "has", .values = 1, .args = {V(object)}, .text = name, .size = strlen(name)}, result);
}
API(napi_set_element, (napi_env env, napi_value object, uint32_t index, napi_value value), (env, object, index, value)) {
  JS(); NEED(object && value);
  return tell(env, (struct ask){.op = "set", .values = 5, .args = {V(object), index, V(value)}});
}
API(napi_get_element, (napi_env env, napi_value object, uint32_t index, napi_value *result), (env, object, index, result)) {
  JS(); NEED(object && result);
  return ask_value(env, (struct ask){.op = "get", .values = 1, .args = {V(object), index}}, result);
}
API(napi_has_element, (napi_env env, napi_value object, uint32_t index, bool *result), (env, object, index, result)) {
  JS(); NEED(object && result);
  return ask_bool(env, (struct ask){.op = "has", .values = 1, .args = {V(object), index}}, result);
}
API(napi_delete_element, (napi_env env, napi_value object, uint32_t index, bool *result), (env, object, index, result)) {
  JS(); NEED(object);
  bool answer;
  napi_status status = ask_bool(env, (struct ask){.op = "delete", .values = 1, .args = {V(object), index}}, &answer);
  if (status == napi_ok && result) *result = answer;
  return status;
}
API(napi_get_all_property_names, (napi_env env, napi_value object, int mode, int filter, int conversion, napi_value *result), (env, object, mode, filter, conversion, result)) {
  JS(); NEED(object && result && mode >= 0 && mode <= 1 && conversion >= 0 && conversion <= 1);
  return ask_value(env, (struct ask){.op = "allNames", .values = 1, .args = {V(object), N(mode), N(filter), N(conversion)}}, result);
}
API(napi_object_freeze, (napi_env env, napi_value object), (env, object)) { JS(); NEED(object); return tell(env, (struct ask){.op = "freeze", .values = 1, .args = {V(object)}}); }
API(napi_object_seal, (napi_env env, napi_value object), (env, object)) { JS(); NEED(object); return tell(env, (struct ask){.op = "seal", .values = 1, .args = {V(object)}}); }
API(napi_type_tag_object, (napi_env env, napi_value object, const napi_type_tag *tag), (env, object, tag)) {
  JS(); NEED(object && tag);
  char text[40];
  int size = snprintf(text, sizeof text, "%llx:%llx", (unsigned long long)tag->upper, (unsigned long long)tag->lower);
  return tell(env, (struct ask){.op = "tag", .values = 1, .args = {V(object)}, .text = text, .size = (size_t)size});
}
API(napi_check_object_type_tag, (napi_env env, napi_value object, const napi_type_tag *tag, bool *result), (env, object, tag, result)) {
  JS(); NEED(object && tag && result);
  char text[40];
  int size = snprintf(text, sizeof text, "%llx:%llx", (unsigned long long)tag->upper, (unsigned long long)tag->lower);
  return ask_bool(env, (struct ask){.op = "hasTag", .values = 1, .args = {V(object)}, .text = text, .size = (size_t)size}, result);
}

// Functions and classes
static napi_status function_value(napi_env env, const char *op, napi_value name, napi_callback cb, void *data, napi_value owner, napi_value *result) {
  struct function *fn = must(calloc(1, sizeof *fn));
  *fn = (struct function){.env = env, .cb = cb, .data = data};
  list_add(&env->functions, &fn->link);
  return ask_value(env, (struct ask){.op = op, .values = 6, .args = {V(fn), name ? V(name) : SLOT_UNDEFINED, owner ? V(owner) : SLOT_UNDEFINED}}, result);
}
// Leaves only the result in the caller's scope.
static napi_status keep(napi_env env, uint64_t top, napi_status status, napi_value *result) {
  if (!alive(env)) return status;
  if (status == napi_ok && result) {
    if (slot_of(env->vm, *result) != top) {
      status = tell(env, (struct ask){.op = "store", .values = 2, .args = {top, V(*result)}});
      env->vm->stamps[top] = ++env->vm->stamp;
      *result = value_of(env->vm, top);
    }
    top++;
  }
  if (env->vm->top > top) set_top(env->vm, top);
  return status;
}
API(napi_create_function, (napi_env env, const char *name, size_t length, napi_callback cb, void *data, napi_value *result), (env, name, length, cb, data, result)) {
  JS(); NEED(cb && result);
  uint64_t top = env->vm->top;
  napi_value text = NULL;
  napi_status status = name ? text_value(env, name, length, &text) : napi_ok;
  if (!status) status = function_value(env, "function", text, cb, data, NULL, result);
  return keep(env, top, status, result);
}
static napi_status define(napi_env env, napi_value target, napi_value owner, const napi_property_descriptor *p) {
  uint64_t top = env->vm->top;
  napi_value key = p->name, value = p->value, getter = NULL, setter = NULL;
  napi_status status = napi_ok;
  if (p->utf8name) status = text_value(env, p->utf8name, AUTO_LENGTH, &key);
  else NEED(key);
  napi_value holder = p->attributes & napi_static ? NULL : owner;
  if (!status && p->getter) status = function_value(env, "function", NULL, p->getter, p->data, NULL, &getter);
  if (!status && p->setter) status = function_value(env, "function", NULL, p->setter, p->data, NULL, &setter);
  if (!status && !getter && !setter) {
    // Node only names the methods of a class and only checks their receiver.
    if (p->method) status = function_value(env, "function", holder ? key : NULL, p->method, p->data, holder, &value);
    else NEED(value);
  }
  if (!status) status = tell(env, (struct ask){.op = "define", .values = 0x3b, .args = {V(target), V(key),
    N(p->attributes) | (holder ? 1u << 16 : 0) | (getter || setter ? 1u << 17 : 0),
    value ? V(value) : SLOT_UNDEFINED, getter ? V(getter) : SLOT_UNDEFINED, setter ? V(setter) : SLOT_UNDEFINED}});
  return keep(env, top, status, NULL);
}
API(napi_define_properties, (napi_env env, napi_value object, size_t count, const napi_property_descriptor *properties), (env, object, count, properties)) {
  JS(); NEED(object && (!count || properties));
  napi_status status = tell(env, (struct ask){.op = "needObject", .values = 1, .args = {V(object)}});
  for (size_t i = 0; !status && i < count; i++) status = define(env, object, NULL, properties + i);
  return status;
}
API(napi_define_class, (napi_env env, const char *name, size_t length, napi_callback constructor, void *data, size_t count, const napi_property_descriptor *properties, napi_value *result),
    (env, name, length, constructor, data, count, properties, result)) {
  JS(); NEED(name && constructor && result && (!count || properties));
  uint64_t top = env->vm->top;
  napi_value text, type;
  napi_status status = text_value(env, name, length, &text);
  if (!status) status = function_value(env, "class", text, constructor, data, NULL, &type);
  for (size_t i = 0; !status && i < count; i++) status = define(env, type, type, properties + i);
  status = keep(env, top, status, status ? NULL : &type);
  if (!status) *result = type;
  return status;
}
API(napi_get_cb_info, (napi_env env, napi_callback_info info, size_t *argc, napi_value *argv, napi_value *self, void **data), (env, info, argc, argv, self, data)) {
  NEED(info);
  if (argv) {
    NEED(argc);
    for (size_t i = 0; i < *argc; i++) argv[i] = value_of(env->vm, i < info->argc ? info->base + 2 + i : SLOT_UNDEFINED);
  }
  if (argc) *argc = info->argc;
  if (self) *self = value_of(env->vm, info->base);
  if (data) *data = info->fn->data;
  return set(env, napi_ok);
}
API(napi_get_new_target, (napi_env env, napi_callback_info info, napi_value *result), (env, info, result)) {
  NEED(info && result);
  bool construct;
  napi_value target = value_of(env->vm, info->base + 1);
  napi_status status = ask_bool(env, (struct ask){.op = "defined", .values = 1, .args = {V(target)}}, &construct);
  if (status == napi_ok) *result = construct ? target : NULL;
  return status;
}
static napi_status invoke(napi_env env, const char *op, napi_value self, napi_value function, size_t argc, const napi_value *argv, napi_value *result) {
  NEED(function && (!argc || argv));
  uint64_t few[8], *slots = argc > 8 ? must(malloc(argc * 8)) : few;
  napi_status status = napi_ok;
  for (size_t i = 0; i < argc; i++) if (!(slots[i] = slot_of(env->vm, argv[i]))) status = set(env, napi_invalid_arg);
  if (!status) status = ask_value(env, (struct ask){.op = op, .values = 3, .args = {self ? V(self) : SLOT_UNDEFINED, V(function)}, .text = slots, .size = argc * 8}, result);
  if (slots != few) free(slots);
  return status;
}
API(napi_call_function, (napi_env env, napi_value self, napi_value function, size_t argc, const napi_value *argv, napi_value *result), (env, self, function, argc, argv, result)) {
  JS(); NEED(self);
  return invoke(env, "call", self, function, argc, argv, result);
}
API(napi_new_instance, (napi_env env, napi_value constructor, size_t argc, const napi_value *argv, napi_value *result), (env, constructor, argc, argv, result)) {
  JS(); NEED(result);
  return invoke(env, "new", NULL, constructor, argc, argv, result);
}
API(napi_instanceof, (napi_env env, napi_value object, napi_value constructor, bool *result), (env, object, constructor, result)) {
  NEED(object && result);
  *result = false;
  JS(); NEED(constructor);
  napi_status status = ask_bool(env, (struct ask){.op = "instanceof", .values = 3, .args = {V(object), V(constructor)}}, result);
  if (status != napi_function_expected) return status;
  throw_text(env, 1, "ERR_NAPI_CONS_FUNCTION", "Constructor must be a function");
  return set(env, napi_function_expected);
}
API(napi_async_init, (napi_env env, napi_value resource, napi_value name, napi_token *result), (env, resource, name, result)) {
  (void)resource;
  NEED(name && result);
  *result = must(malloc(1));
  return set(env, napi_ok);
}
API(napi_async_destroy, (napi_env env, napi_token context), (env, context)) { NEED(context); free(context); return set(env, napi_ok); }
API(napi_make_callback, (napi_env env, napi_token context, napi_value self, napi_value function, size_t argc, const napi_value *argv, napi_value *result), (env, context, self, function, argc, argv, result)) {
  (void)context;
  JS(); NEED(self);
  return invoke(env, "call", self, function, argc, argv, result);
}
// Ticks run once the VM is back in its event loop, as in a nested Node scope.
API(napi_open_callback_scope, (napi_env env, napi_value resource, napi_token context, napi_token *result), (env, resource, context, result)) {
  (void)resource; (void)context;
  NEED(result);
  env->callback_scopes++;
  *result = must(malloc(1));
  return set(env, napi_ok);
}
API(napi_close_callback_scope, (napi_env env, napi_token scope), (env, scope)) {
  NEED(scope);
  if (!env->callback_scopes) return set(env, napi_callback_scope_mismatch);
  env->callback_scopes--;
  free(scope);
  return set(env, napi_ok);
}

// Lifetimes
static napi_status scope_open(napi_env env, bool escapable, napi_handle_scope *result) {
  NEED(result);
  uint64_t slot = 0;
  if (escapable) {
    napi_value place;
    napi_status status = ask_value(env, (struct ask){.op = "array"}, &place);
    if (status) return status;
    slot = slot_of(env->vm, place);
  }
  struct scope *scope = must(malloc(sizeof *scope));
  *scope = (struct scope){.base = env->vm->top, .slot = slot};
  env->scopes++;
  *result = scope;
  return set(env, napi_ok);
}
static napi_status scope_close(napi_env env, napi_handle_scope scope) {
  NEED(scope);
  if (!env->scopes) return set(env, napi_handle_scope_mismatch);
  env->scopes--;
  if (scope->base < env->vm->top) set_top(env->vm, scope->base);
  free(scope);
  return set(env, napi_ok);
}
API(napi_open_handle_scope, (napi_env env, napi_handle_scope *result), (env, result)) { return scope_open(env, false, result); }
API(napi_close_handle_scope, (napi_env env, napi_handle_scope scope), (env, scope)) { return scope_close(env, scope); }
API(napi_open_escapable_handle_scope, (napi_env env, napi_handle_scope *result), (env, result)) { return scope_open(env, true, result); }
API(napi_close_escapable_handle_scope, (napi_env env, napi_handle_scope scope), (env, scope)) { return scope_close(env, scope); }
API(napi_escape_handle, (napi_env env, napi_handle_scope scope, napi_value value, napi_value *result), (env, scope, value, result)) {
  NEED(scope && value && result);
  if (scope->escaped) return set(env, napi_escape_called_twice);
  napi_status status = tell(env, (struct ask){.op = "store", .values = 2, .args = {scope->slot, V(value)}});
  if (status) return status;
  scope->escaped = true;
  *result = value_of(env->vm, scope->slot);
  return napi_ok;
}
static napi_status reference(napi_env env, napi_value value, uint32_t count, napi_ref *result) {
  struct ref *ref = must(calloc(1, sizeof *ref));
  *ref = (struct ref){.env = env, .count = count};
  napi_status status = tell(env, (struct ask){.op = "ref", .values = 1, .args = {V(value), V(ref), count > 0, env->level >= 10}});
  if (status) { free(ref); return status; }
  list_add(&env->refs, &ref->link);
  *result = ref;
  return napi_ok;
}
API(napi_create_reference, (napi_env env, napi_value value, uint32_t count, napi_ref *result), (env, value, count, result)) { NEED(value && result); return reference(env, value, count, result); }
API(napi_delete_reference, (napi_env env, napi_ref ref), (env, ref)) {
  NEED(ref);
  // A cleanup hook may do this while the VM is already gone.
  if (alive(env)) tell(env, (struct ask){.op = "unref", .args = {V(ref)}});
  list_drop(&ref->link);
  free(ref);
  return set(env, napi_ok);
}
API(napi_reference_ref, (napi_env env, napi_ref ref, uint32_t *result), (env, ref, result)) {
  NEED(ref);
  if (!ref->count) {
    napi_status status = tell(env, (struct ask){.op = "strong", .args = {V(ref)}});
    if (status == value_gone) { if (result) *result = 0; return set(env, napi_ok); }
    if (status) return status;
  }
  ref->count++;
  if (result) *result = ref->count;
  return set(env, napi_ok);
}
API(napi_reference_unref, (napi_env env, napi_ref ref, uint32_t *result), (env, ref, result)) {
  NEED(ref);
  if (!ref->count) return set(env, napi_generic_failure);
  if (ref->count == 1) {
    napi_status status = tell(env, (struct ask){.op = "weak", .args = {V(ref)}});
    if (status) return status;
  }
  ref->count--;
  if (result) *result = ref->count;
  return set(env, napi_ok);
}
API(napi_get_reference_value, (napi_env env, napi_ref ref, napi_value *result), (env, ref, result)) {
  NEED(ref && result);
  napi_status status = ask_value(env, (struct ask){.op = "deref", .args = {V(ref)}}, result);
  if (status != value_gone) return status;
  *result = NULL;
  return set(env, napi_ok);
}
static struct box *box_new(napi_env env, void *data, napi_finalize finalize, void *hint) {
  struct box *box = must(calloc(1, sizeof *box));
  *box = (struct box){.env = env, .data = data, .finalize = finalize, .hint = hint};
  list_add(&env->boxes, &box->link);
  return box;
}
static void box_free(struct box *box) { list_drop(&box->link); free(box); }
static void box_finalize(struct box *box) {
  napi_finalize finalize = box->finalize;
  napi_env env = box->env;
  void *data = box->data, *hint = box->hint;
  box_free(box);
  if (finalize) finalize(env, data, hint);
}
static napi_status box_value(napi_env env, const char *op, napi_value object, void *data, napi_finalize finalize, void *hint, napi_ref *result) {
  struct box *box = box_new(env, data, finalize, hint);
  napi_status status = tell(env, (struct ask){.op = op, .values = 1, .args = {V(object), V(box), finalize != NULL}});
  if (status) { box_free(box); return status; }
  return result ? reference(env, object, 0, result) : napi_ok;
}
API(napi_wrap, (napi_env env, napi_value object, void *data, napi_finalize finalize, void *hint, napi_ref *result), (env, object, data, finalize, hint, result)) {
  JS(); NEED(object);
  return box_value(env, "wrap", object, data, finalize, hint, result);
}
API(napi_add_finalizer, (napi_env env, napi_value object, void *data, napi_finalize finalize, void *hint, napi_ref *result), (env, object, data, finalize, hint, result)) {
  NEED(object && finalize);
  return box_value(env, "finalizer", object, data, finalize, hint, result);
}
static napi_status unwrap(napi_env env, napi_value object, void **result, bool remove) {
  JS(); NEED(object);
  if (!remove) NEED(result);
  double id;
  napi_status status = ask_number(env, (struct ask){.op = "unwrap", .values = 1, .args = {V(object), remove}}, &id);
  if (status) return status;
  struct box *box = (struct box *)(uintptr_t)id;
  if (result) *result = box->data;
  if (remove) box_free(box);
  return napi_ok;
}
API(napi_unwrap, (napi_env env, napi_value object, void **result), (env, object, result)) { return unwrap(env, object, result, false); }
API(napi_remove_wrap, (napi_env env, napi_value object, void **result), (env, object, result)) { return unwrap(env, object, result, true); }
API(napi_create_external, (napi_env env, void *data, napi_finalize finalize, void *hint, napi_value *result), (env, data, finalize, hint, result)) {
  JS(); NEED(result);
  struct box *box = box_new(env, data, finalize, hint);
  napi_status status = ask_value(env, (struct ask){.op = "external", .args = {V(box), finalize != NULL}}, result);
  if (status) box_free(box);
  return status;
}
API(napi_get_value_external, (napi_env env, napi_value value, void **result), (env, value, result)) {
  NEED(value && result);
  double id;
  napi_status status = ask_number(env, (struct ask){.op = "externalOf", .values = 1, .args = {V(value)}}, &id);
  if (status == napi_ok) *result = ((struct box *)(uintptr_t)id)->data;
  return status;
}
API(napi_set_instance_data, (napi_env env, void *data, napi_finalize finalize, void *hint), (env, data, finalize, hint)) {
  env->instance = (struct box){.env = env, .data = data, .finalize = finalize, .hint = hint};
  return set(env, napi_ok);
}
API(napi_get_instance_data, (napi_env env, void **data), (env, data)) { NEED(data); *data = env->instance.data; return set(env, napi_ok); }
API(napi_adjust_external_memory, (napi_env env, int64_t change, int64_t *result), (env, change, result)) {
  NEED(result);
  *result = env->external += change;
  return set(env, napi_ok);
}
API(napi_add_env_cleanup_hook, (napi_env env, napi_cleanup_hook run, void *arg), (env, run, arg)) {
  NEED(run);
  struct hook *hook = must(calloc(1, sizeof *hook));
  *hook = (struct hook){.run = run, .arg = arg};
  list_add(&env->hooks, &hook->link);
  return napi_ok;
}
API(napi_remove_env_cleanup_hook, (napi_env env, napi_cleanup_hook run, void *arg), (env, run, arg)) {
  NEED(run);
  for (struct list *at = env->hooks.next; at != &env->hooks; at = at->next) {
    struct hook *hook = (struct hook *)at;
    if (hook->run != run || hook->arg != arg) continue;
    list_drop(at);
    free(hook);
    break;
  }
  return napi_ok;
}

// Binary data. Native memory cannot become the storage of a BloodJS buffer.
// Node-API has a status for that, on which addons copy instead.
static napi_status make_buffer(napi_env env, const char *op, size_t size, const void *source, void **data, napi_value *result) {
  JS(); NEED(result && size <= 9007199254740991);
  napi_status status = ask_value(env, (struct ask){.op = op, .args = {size}}, result);
  void *memory = NULL;
  if (!status && (data || (source && size))) status = address(env, *result, &memory);
  if (status) return status;
  if (source && size) memcpy(memory, source, size);
  if (data) *data = memory;
  return napi_ok;
}
API(napi_create_arraybuffer, (napi_env env, size_t size, void **data, napi_value *result), (env, size, data, result)) { return make_buffer(env, "arrayBuffer", size, NULL, data, result); }
API(napi_create_buffer, (napi_env env, size_t size, void **data, napi_value *result), (env, size, data, result)) { return make_buffer(env, "buffer", size, NULL, data, result); }
API(napi_create_buffer_copy, (napi_env env, size_t size, const void *source, void **data, napi_value *result), (env, size, source, data, result)) { return make_buffer(env, "buffer", size, source, data, result); }
API(napi_create_external_arraybuffer, (napi_env env, void *data, size_t size, napi_finalize finalize, void *hint, napi_value *result), (env, data, size, finalize, hint, result)) {
  (void)data; (void)size; (void)finalize; (void)hint; (void)result;
  return set(env, napi_no_external_buffers_allowed);
}
API(napi_create_external_buffer, (napi_env env, size_t size, void *data, napi_finalize finalize, void *hint, napi_value *result), (env, size, data, finalize, hint, result)) {
  (void)data; (void)size; (void)finalize; (void)hint; (void)result;
  return set(env, napi_no_external_buffers_allowed);
}
API(node_api_create_buffer_from_arraybuffer, (napi_env env, napi_value buffer, size_t offset, size_t size, napi_value *result), (env, buffer, offset, size, result)) {
  JS(); NEED(buffer && result);
  return ask_value(env, (struct ask){.op = "bufferFrom", .values = 1, .args = {V(buffer), offset, size}}, result);
}
API(napi_create_typedarray, (napi_env env, int type, size_t length, napi_value buffer, size_t offset, napi_value *result), (env, type, length, buffer, offset, result)) {
  JS(); NEED(buffer && result);
  return ask_value(env, (struct ask){.op = "typedArray", .values = 1, .args = {V(buffer), N(type), length, offset}}, result);
}
API(napi_create_dataview, (napi_env env, size_t length, napi_value buffer, size_t offset, napi_value *result), (env, length, buffer, offset, result)) {
  JS(); NEED(buffer && result);
  return ask_value(env, (struct ask){.op = "dataView", .values = 1, .args = {V(buffer), length, offset}}, result);
}
// Field 0 is the element type, 1 the length, 2 the offset and 3 the bytes.
static napi_status view_info(napi_env env, napi_value view, const char *kind, int *type, size_t *length, size_t *bytes, void **data, napi_value *buffer, size_t *offset) {
  double number;
  napi_status status = tell(env, (struct ask){.op = kind, .values = 1, .args = {V(view)}});
#define FIELD(target, index) \
  if (!status && target) { \
    status = ask_number(env, (struct ask){.op = "viewField", .values = 1, .args = {V(view), index}}, &number); \
    if (!status) *target = (__typeof__(*target))number; \
  }
  FIELD(type, 0)
  FIELD(length, 1)
  FIELD(offset, 2)
  FIELD(bytes, 3)
#undef FIELD
  if (!status && data) status = address(env, view, data);
  if (!status && buffer) status = ask_value(env, (struct ask){.op = "viewBuffer", .values = 1, .args = {V(view)}}, buffer);
  return status;
}
API(napi_get_typedarray_info, (napi_env env, napi_value view, int *type, size_t *length, void **data, napi_value *buffer, size_t *offset), (env, view, type, length, data, buffer, offset)) {
  NEED(view);
  return view_info(env, view, "needTypedArray", type, length, NULL, data, buffer, offset);
}
API(napi_get_dataview_info, (napi_env env, napi_value view, size_t *length, void **data, napi_value *buffer, size_t *offset), (env, view, length, data, buffer, offset)) {
  NEED(view);
  return view_info(env, view, "needDataView", NULL, NULL, length, data, buffer, offset);
}
API(napi_get_buffer_info, (napi_env env, napi_value view, void **data, size_t *length), (env, view, data, length)) {
  NEED(view);
  return view_info(env, view, "needView", NULL, NULL, length, data, NULL, NULL);
}
API(napi_get_arraybuffer_info, (napi_env env, napi_value buffer, void **data, size_t *length), (env, buffer, data, length)) {
  NEED(buffer);
  return view_info(env, buffer, "needArrayBuffer", NULL, NULL, length, data, NULL, NULL);
}
API(napi_detach_arraybuffer, (napi_env env, napi_value buffer), (env, buffer)) { NEED(buffer); return tell(env, (struct ask){.op = "detach", .values = 1, .args = {V(buffer)}}); }

// Dates and big integers
API(napi_create_date, (napi_env env, double time, napi_value *result), (env, time, result)) {
  JS(); NEED(result);
  uint64_t top = env->vm->top;
  napi_value number;
  napi_status status = do_napi_create_double(env, time, &number);
  if (!status) status = ask_value(env, (struct ask){.op = "date", .values = 1, .args = {V(number)}}, result);
  return keep(env, top, status, result);
}
API(napi_get_date_value, (napi_env env, napi_value value, double *result), (env, value, result)) {
  JS(); NEED(value && result);
  return ask_number(env, (struct ask){.op = "dateValue", .values = 1, .args = {V(value)}}, result);
}
static napi_status bigint_value(napi_env env, bool negative, size_t count, const uint64_t *words, napi_value *result) {
  char *text = must(malloc(count * 16 + 4));
  size_t size = 0;
  text[size++] = '0'; text[size++] = 'x'; text[size++] = '0';
  while (count) size += (size_t)sprintf(text + size, "%016llx", (unsigned long long)words[--count]);
  napi_status status = ask_value(env, (struct ask){.op = "bigint", .args = {negative}, .text = text, .size = size}, result);
  free(text);
  return status;
}
API(napi_create_bigint_int64, (napi_env env, int64_t value, napi_value *result), (env, value, result)) {
  NEED(result);
  uint64_t word = value < 0 ? 0 - (uint64_t)value : (uint64_t)value;
  return bigint_value(env, value < 0, 1, &word, result);
}
API(napi_create_bigint_uint64, (napi_env env, uint64_t value, napi_value *result), (env, value, result)) { NEED(result); return bigint_value(env, false, 1, &value, result); }
API(napi_create_bigint_words, (napi_env env, int sign, size_t count, const uint64_t *words, napi_value *result), (env, sign, count, words, result)) {
  JS(); NEED(words && result && count <= INT_MAX);
  // V8 has the same limit of 2^30 bits.
  if (count > 1 << 24) { throw_text(env, 2, NULL, "Maximum BigInt size exceeded"); return set(env, napi_pending_exception); }
  return bigint_value(env, sign != 0, count, words, result);
}
// Hexadecimal digits of the magnitude, after a minus sign.
static napi_status bigint_text(napi_env env, napi_value value, bool *negative, const char **digits, size_t *count) {
  struct ask q = {.op = "bigintText", .want = WANT_TEXT, .values = 1, .args = {V(value)}};
  napi_status status = ask(env, &q);
  if (status) return status;
  *negative = q.length && q.reply[0] == '-';
  *digits = q.reply + *negative;
  *count = q.length - *negative;
  return napi_ok;
}
static uint64_t bigint_word(const char *digits, size_t count, size_t index) {
  uint64_t word = 0;
  size_t end = count - index * 16, start = end > 16 ? end - 16 : 0;
  for (size_t i = start; i < end; i++) word = word << 4 | (uint64_t)(digits[i] <= '9' ? digits[i] - '0' : digits[i] - 'a' + 10);
  return word;
}
API(napi_get_value_bigint_int64, (napi_env env, napi_value value, int64_t *result, bool *lossless), (env, value, result, lossless)) {
  NEED(value && result && lossless);
  bool negative; const char *digits; size_t count;
  napi_status status = bigint_text(env, value, &negative, &digits, &count);
  if (status) return status;
  uint64_t word = bigint_word(digits, count, 0);
  *lossless = count <= 16 && word <= (uint64_t)INT64_MAX + negative;
  *result = (int64_t)(negative ? 0 - word : word);
  return napi_ok;
}
API(napi_get_value_bigint_uint64, (napi_env env, napi_value value, uint64_t *result, bool *lossless), (env, value, result, lossless)) {
  NEED(value && result && lossless);
  bool negative; const char *digits; size_t count;
  napi_status status = bigint_text(env, value, &negative, &digits, &count);
  if (status) return status;
  uint64_t word = bigint_word(digits, count, 0);
  *lossless = count <= 16 && !negative;
  *result = negative ? 0 - word : word;
  return napi_ok;
}
API(napi_get_value_bigint_words, (napi_env env, napi_value value, int *sign, size_t *room, uint64_t *words), (env, value, sign, room, words)) {
  NEED(value && room);
  if (sign || words) NEED(sign && words);
  bool negative; const char *digits; size_t count;
  napi_status status = bigint_text(env, value, &negative, &digits, &count);
  if (status) return status;
  size_t needed = count == 1 && digits[0] == '0' ? 0 : (count + 15) / 16;
  if (words) {
    *sign = negative;
    for (size_t i = 0; i < needed && i < *room; i++) words[i] = bigint_word(digits, count, i);
  }
  *room = needed;
  return napi_ok;
}

API(napi_create_promise, (napi_env env, napi_deferred *deferred, napi_value *promise), (env, deferred, promise)) {
  JS(); NEED(deferred && promise);
  struct deferred *own = must(calloc(1, sizeof *own));
  napi_status status = ask_value(env, (struct ask){.op = "promise", .args = {V(own)}}, promise);
  if (status) { free(own); return status; }
  list_add(&env->deferreds, &own->link);
  *deferred = own;
  return napi_ok;
}
static napi_status settle(napi_env env, napi_deferred deferred, napi_value value, bool rejected) {
  JS(); NEED(deferred && value);
  napi_status status = tell(env, (struct ask){.op = "settle", .values = 2, .args = {V(deferred), V(value), rejected}});
  if (status) return status;
  list_drop(&deferred->link);
  free(deferred);
  return napi_ok;
}
API(napi_resolve_deferred, (napi_env env, napi_deferred deferred, napi_value value), (env, deferred, value)) { return settle(env, deferred, value, false); }
API(napi_reject_deferred, (napi_env env, napi_deferred deferred, napi_value value), (env, deferred, value)) { return settle(env, deferred, value, true); }

API(napi_get_version, (napi_env env, uint32_t *result), (env, result)) { NEED(result); *result = NAPI_LEVEL; return set(env, napi_ok); }
API(napi_get_node_version, (napi_env env, const napi_node_version **result), (env, result)) { NEED(result); *result = &node_version; return set(env, napi_ok); }
API(node_api_get_module_file_name, (napi_env env, const char **result), (env, result)) { NEED(result); *result = env->url; return set(env, napi_ok); }
API(napi_get_uv_event_loop, (napi_env env, void **result), (env, result)) { (void)result; return refuse(env, "BloodJS has no libuv event loop"); }
API(napi_add_async_cleanup_hook, (napi_env env, void *hook, void *arg, void **result), (env, hook, arg, result)) {
  (void)hook; (void)arg; (void)result;
  return refuse(env, "Asynchronous cleanup hooks are unsupported in BloodJS");
}
EXPORT napi_status napi_remove_async_cleanup_hook(void *handle) { (void)handle; return napi_generic_failure; }

// Work of other threads. All of it is guarded by queue_lock.

static void post(struct vm *vm, int kind, void *target, void *data) {
  struct event *event = must(malloc(sizeof *event));
  *event = (struct event){.kind = kind, .target = target, .data = data};
  if (vm->last) vm->last->next = event; else vm->first = event;
  vm->last = event;
  if (vm->signalled) return;
  vm->signalled = true;
  while (write(vm->wake[1], "", 1) < 0 && errno == EINTR) {}
}
// The VM watches this pipe from its event loop.
static bool ensure_wake(struct vm *vm) {
  if (vm->wake[0] >= 0) return true;
  if (pipe(vm->wake)) { vm->wake[0] = vm->wake[1] = -1; return false; }
  for (int i = 0; i < 2; i++) { fcntl(vm->wake[i], F_SETFD, FD_CLOEXEC); fcntl(vm->wake[i], F_SETFL, O_NONBLOCK); }
  return true;
}

static void *work_thread(void *unused) {
  (void)unused;
  pthread_mutex_lock(&queue_lock);
  for (;;) {
    while (!work_first) { workers_idle++; pthread_cond_wait(&work_ready, &queue_lock); workers_idle--; }
    struct work *work = work_first;
    work_first = work->next;
    if (!work_first) work_last = NULL;
    work->state = WORK_RUNNING;
    if (work->vm) work->vm->running++;
    pthread_mutex_unlock(&queue_lock);
    work->execute(work->env, work->data);
    pthread_mutex_lock(&queue_lock);
    work->state = WORK_DONE;
    // Without a VM nobody waits for this any more.
    if (work->vm) { work->vm->running--; post(work->vm, EVENT_WORK, work, NULL); }
    pthread_cond_broadcast(&work_done);
  }
  return NULL;
}
API(napi_create_async_work, (napi_env env, napi_value resource, napi_value name, napi_execute execute, napi_complete complete, void *data, napi_async_work *result),
    (env, resource, name, execute, complete, data, result)) {
  (void)resource;
  NEED(execute && result && name);
  struct work *work = must(calloc(1, sizeof *work));
  *work = (struct work){.env = env, .vm = env->vm, .execute = execute, .complete = complete, .data = data};
  *result = work;
  return set(env, napi_ok);
}
API(napi_delete_async_work, (napi_env env, napi_async_work work), (env, work)) {
  NEED(work);
  pthread_mutex_lock(&queue_lock);
  bool busy = work->state != WORK_IDLE;
  if (busy) work->deleted = true;
  pthread_mutex_unlock(&queue_lock);
  if (!busy) free(work);
  return set(env, napi_ok);
}
API(napi_queue_async_work, (napi_env env, napi_async_work work), (env, work)) {
  NEED(work);
  pthread_mutex_lock(&queue_lock);
  bool ready = work->state == WORK_IDLE && ensure_wake(env->vm);
  if (ready) {
    if (!workers_idle && workers < 4) {
      pthread_attr_t attr;
      pthread_t thread;
      pthread_attr_init(&attr);
      pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
      pthread_attr_setstacksize(&attr, 8 << 20);
      if (!pthread_create(&thread, &attr, work_thread, NULL)) workers++;
      pthread_attr_destroy(&attr);
    }
    ready = workers > 0;
  }
  if (ready) {
    work->state = WORK_QUEUED;
    work->next = NULL;
    if (work_last) work_last->next = work; else work_first = work;
    work_last = work;
    env->vm->open++;
    env->vm->held++;
    pthread_cond_signal(&work_ready);
  }
  pthread_mutex_unlock(&queue_lock);
  return ready ? set(env, napi_ok) : refuse(env, "The async work is already queued, or no thread could be started");
}
static bool unqueue(struct work *work) {
  struct work *before = NULL;
  for (struct work *at = work_first; at; before = at, at = at->next) {
    if (at != work) continue;
    if (before) before->next = at->next; else work_first = at->next;
    if (work_last == at) work_last = before;
    return true;
  }
  return false;
}
API(napi_cancel_async_work, (napi_env env, napi_async_work work), (env, work)) {
  NEED(work);
  pthread_mutex_lock(&queue_lock);
  bool found = unqueue(work);
  if (found) { work->state = WORK_CANCELLED; post(env->vm, EVENT_WORK, work, NULL); }
  pthread_mutex_unlock(&queue_lock);
  return found ? set(env, napi_ok) : refuse(env, "The async work has already started or was never queued");
}

API(napi_create_threadsafe_function, (napi_env env, napi_value function, napi_value resource, napi_value name, size_t limit, size_t threads, void *finalize_data, napi_finalize finalize, void *context, napi_call_js call, napi_threadsafe_function *result),
    (env, function, resource, name, limit, threads, finalize_data, finalize, context, call, result)) {
  (void)resource;
  NEED(name && threads > 0 && result && (function || call));
  struct tsfn *own = must(calloc(1, sizeof *own));
  if (function) {
    napi_status status = tell(env, (struct ask){.op = "keepFunction", .values = 1, .args = {V(function), V(own)}});
    if (status) { free(own); return status; }
  }
  *own = (struct tsfn){.env = env, .vm = env->vm, .limit = limit, .threads = threads, .context = context,
    .finalize_data = finalize_data, .finalize = finalize, .call = call, .function = function != NULL, .held = true};
  pthread_cond_init(&own->space, NULL);
  pthread_mutex_lock(&queue_lock);
  bool ready = ensure_wake(env->vm);
  if (ready) { own->next = tsfns; tsfns = own; env->vm->open++; env->vm->held++; }
  pthread_mutex_unlock(&queue_lock);
  if (!ready) return refuse(env, "Cannot open the pipe of a thread-safe function");
  *result = own;
  return set(env, napi_ok);
}
static void tsfn_free(struct tsfn *own) {
  for (struct tsfn **at = &tsfns; *at; at = &(*at)->next) if (*at == own) { *at = own->next; break; }
  pthread_cond_destroy(&own->space);
  free(own);
}
EXPORT napi_status napi_get_threadsafe_function_context(napi_threadsafe_function own, void **result) {
  if (!own || !result) return napi_invalid_arg;
  *result = own->context;
  return napi_ok;
}
// A thread that hears napi_closing has thereby given up its share.
static napi_status tsfn_closed(struct tsfn *own) {
  if (!own->threads) return napi_invalid_arg;
  own->threads--;
  if (!own->threads && own->finished) tsfn_free(own);
  return napi_closing;
}
EXPORT napi_status napi_call_threadsafe_function(napi_threadsafe_function own, void *data, int blocking) {
  if (!own) return napi_invalid_arg;
  pthread_mutex_lock(&queue_lock);
  napi_status status = napi_ok;
  while (!own->closing && own->limit && own->count >= own->limit && blocking) pthread_cond_wait(&own->space, &queue_lock);
  if (own->closing) status = tsfn_closed(own);
  else if (own->limit && own->count >= own->limit) status = napi_queue_full;
  else { own->count++; post(own->vm, EVENT_CALL, own, data); }
  pthread_mutex_unlock(&queue_lock);
  return status;
}
EXPORT napi_status napi_acquire_threadsafe_function(napi_threadsafe_function own) {
  if (!own) return napi_invalid_arg;
  pthread_mutex_lock(&queue_lock);
  napi_status status = own->closing ? napi_closing : napi_ok;
  if (!status) own->threads++;
  pthread_mutex_unlock(&queue_lock);
  return status;
}
EXPORT napi_status napi_release_threadsafe_function(napi_threadsafe_function own, int abort_mode) {
  if (!own) return napi_invalid_arg;
  pthread_mutex_lock(&queue_lock);
  napi_status status = napi_ok;
  if (!own->threads) status = napi_invalid_arg;
  else {
    own->threads--;
    if ((!own->threads || abort_mode) && !own->closing) {
      // Calls that are already queued still arrive, unless this aborts.
      if (abort_mode) { own->closing = true; pthread_cond_broadcast(&own->space); }
      post(own->vm, EVENT_FINAL, own, NULL);
    } else if (!own->threads && own->finished) tsfn_free(own);
  }
  pthread_mutex_unlock(&queue_lock);
  return status;
}
static napi_status tsfn_hold(napi_env env, struct tsfn *own, bool held) {
  NEED(own);
  pthread_mutex_lock(&queue_lock);
  if (own->held != held && !own->finished) { own->held = held; if (held) env->vm->held++; else env->vm->held--; }
  pthread_mutex_unlock(&queue_lock);
  return set(env, napi_ok);
}
API(napi_ref_threadsafe_function, (napi_env env, napi_threadsafe_function own), (env, own)) { return tsfn_hold(env, own, true); }
API(napi_unref_threadsafe_function, (napi_env env, napi_threadsafe_function own), (env, own)) { return tsfn_hold(env, own, false); }

// The VM's side

static void run_event(struct vm *vm, struct event *event) {
  if (event->kind == EVENT_WORK) {
    struct work *work = event->target;
    pthread_mutex_lock(&queue_lock);
    napi_status status = work->state == WORK_CANCELLED ? napi_cancelled : napi_ok;
    bool deleted = work->deleted;
    work->state = WORK_IDLE;
    vm->open--;
    vm->held--;
    pthread_mutex_unlock(&queue_lock);
    if (deleted) free(work);
    else if (work->complete) work->complete(work->env, status, work->data);
    return;
  }
  struct tsfn *own = event->target;
  napi_env env = own->env;
  if (event->kind == EVENT_CALL) {
    pthread_mutex_lock(&queue_lock);
    own->count--;
    bool closing = own->closing;
    pthread_cond_signal(&own->space);
    pthread_mutex_unlock(&queue_lock);
    napi_value function = NULL, self;
    if (closing) { if (own->call) own->call(NULL, NULL, own->context, event->data); return; }
    if (own->function && ask_value(env, (struct ask){.op = "deref", .args = {V(own)}}, &function)) function = NULL;
    if (own->call) own->call(env, function, own->context, event->data);
    else if (function && !fixed(env, SLOT_UNDEFINED, &self)) invoke(env, "call", self, function, 0, NULL, NULL);
    return;
  }
  void *context = own->context, *data = own->finalize_data;
  napi_finalize finalize = own->finalize;
  if (own->function) tell(env, (struct ask){.op = "unref", .args = {V(own)}});
  pthread_mutex_lock(&queue_lock);
  // From here on the last thread to let go frees it, so nothing may read it below.
  own->closing = own->finished = true;
  vm->open--;
  if (own->held) vm->held--;
  pthread_cond_broadcast(&own->space);
  if (!own->threads) tsfn_free(own);
  pthread_mutex_unlock(&queue_lock);
  if (finalize) finalize(env, data, context);
}

static void run_job(struct fiber *fiber, struct vm *vm) {
  struct job *job = &fiber->job;
  switch (job->kind) {
  case JOB_INIT:
    fiber->result = job->env->init(job->env, value_of(vm, job->info.base));
    break;
  case JOB_CALL:
    fiber->result = job->info.fn->cb(job->env, &job->info);
    break;
  case JOB_FINALIZE:
    box_finalize(job->box);
    break;
  case JOB_TURN:
    run_event(vm, job->event);
    break;
  case JOB_CLOSE:
    for (napi_env env = vm->envs; env; env = env->next) {
      while (env->hooks.next != &env->hooks) {
        struct hook *hook = (struct hook *)env->hooks.next;
        list_drop(&hook->link);
        hook->run(hook->arg);
        free(hook);
      }
    }
    // Other threads may still call. From here on they hear napi_closing, but
    // what was accepted before still gets its cleanup call.
    pthread_mutex_lock(&queue_lock);
    for (struct tsfn *own = tsfns; own; own = own->next) {
      if (own->vm != vm) continue;
      own->closing = true;
      pthread_cond_broadcast(&own->space);
    }
    for (;;) {
      struct event *event = vm->first, final = {.kind = EVENT_FINAL};
      if (event) {
        vm->first = event->next;
        if (!vm->first) vm->last = NULL;
        if (event->kind == EVENT_WORK) ((struct work *)event->target)->state = WORK_CANCELLED;
      } else {
        struct tsfn *own = tsfns;
        while (own && (own->vm != vm || own->finished)) own = own->next;
        if (!own) break;
        final.target = own;
      }
      pthread_mutex_unlock(&queue_lock);
      run_event(vm, event ? event : &final);
      free(event);
      pthread_mutex_lock(&queue_lock);
    }
    pthread_mutex_unlock(&queue_lock);
    for (napi_env env = vm->envs; env; env = env->next) {
      while (env->boxes.next != &env->boxes) box_finalize((struct box *)env->boxes.next);
      struct box data = env->instance;
      if (data.finalize) data.finalize(env, data.data, data.hint);
    }
    break;
  }
}

// Switch to the active stack until it asks something or is done.
static void resume(struct vm *vm) {
  struct fiber *fiber = vm->active;
  vm->thread = pthread_self();
  bn_switch(&fiber->back, fiber->sp);
  if (!fiber->finished) return;
  napi_env env = fiber->job.env;
  uint64_t slot = fiber->result && !fiber->dead ? slot_of(vm, fiber->result) : 0;
  if (fiber->job.info.base >= SLOT_FIRST) set_top(vm, fiber->job.info.base);
  vm->active = fiber->outer;
  // The VM reads the result before it cuts the slots back to this top.
  uint64_t *out = say(vm, KIND_DONE, 0);
  out[OUT_TOP] = fiber->job.info.base;
  out[OUT_A] = slot;
  if (env) {
    out[OUT_B] = env->pending;
    env->pending = false;
  }
  fiber->outer = vm->idle;
  vm->idle = fiber;
}
static bool begin(struct vm *vm, struct job job) {
  struct fiber *fiber = fiber_new(vm);
  if (!fiber) return false;
  fiber->job = job;
  fiber->result = NULL;
  fiber->finished = fiber->dead = false;
  fiber->outer = vm->active;
  vm->active = fiber;
  return true;
}
static void fail(struct vm *vm, const char *message) {
  size_t size = strlen(message);
  memcpy(say(vm, KIND_ERROR, size) + OUT_WORDS, message, size);
}

#ifdef __linux__
#include <elf.h>
// Blood cannot link a program with -rdynamic, so an addon would not find the
// functions above. This library in memory has nothing but their addresses.
#define NAMES(X) \
  X(napi_get_last_error_info) X(napi_get_undefined) X(napi_get_null) X(napi_get_global) X(napi_get_boolean) X(napi_create_object) \
  X(napi_create_array) X(napi_create_array_with_length) X(napi_create_double) X(napi_create_int32) X(napi_create_uint32) \
  X(napi_create_int64) X(napi_create_string_latin1) X(napi_create_string_utf8) X(napi_create_string_utf16) \
  X(node_api_create_external_string_latin1) X(node_api_create_external_string_utf16) X(node_api_create_property_key_latin1) \
  X(node_api_create_property_key_utf8) X(node_api_create_property_key_utf16) X(napi_create_symbol) X(node_api_symbol_for) \
  X(napi_create_function) X(napi_create_error) X(napi_create_type_error) X(napi_create_range_error) X(node_api_create_syntax_error) \
  X(napi_typeof) X(napi_get_value_double) X(napi_get_value_int32) X(napi_get_value_uint32) X(napi_get_value_int64) \
  X(napi_get_value_bool) X(napi_get_value_string_latin1) X(napi_get_value_string_utf8) X(napi_get_value_string_utf16) \
  X(napi_coerce_to_bool) X(napi_coerce_to_number) X(napi_coerce_to_object) X(napi_coerce_to_string) X(napi_get_prototype) \
  X(napi_get_property_names) X(napi_set_property) X(napi_has_property) X(napi_get_property) X(napi_delete_property) \
  X(napi_has_own_property) X(napi_set_named_property) X(napi_has_named_property) X(napi_get_named_property) X(napi_set_element) \
  X(napi_has_element) X(napi_get_element) X(napi_delete_element) X(napi_define_properties) X(napi_is_array) \
  X(napi_get_array_length) X(napi_strict_equals) X(napi_call_function) X(napi_new_instance) X(napi_instanceof) X(napi_get_cb_info) \
  X(napi_get_new_target) X(napi_define_class) X(napi_wrap) X(napi_unwrap) X(napi_remove_wrap) X(napi_create_external) \
  X(napi_get_value_external) X(napi_create_reference) X(napi_delete_reference) X(napi_reference_ref) X(napi_reference_unref) \
  X(napi_get_reference_value) X(napi_open_handle_scope) X(napi_close_handle_scope) X(napi_open_escapable_handle_scope) \
  X(napi_close_escapable_handle_scope) X(napi_escape_handle) X(napi_throw) X(napi_throw_error) X(napi_throw_type_error) \
  X(napi_throw_range_error) X(node_api_throw_syntax_error) X(napi_is_error) X(napi_is_exception_pending) \
  X(napi_get_and_clear_last_exception) X(napi_is_arraybuffer) X(napi_create_arraybuffer) X(napi_create_external_arraybuffer) \
  X(napi_get_arraybuffer_info) X(napi_is_typedarray) X(napi_create_typedarray) X(napi_get_typedarray_info) X(napi_create_dataview) \
  X(napi_is_dataview) X(napi_get_dataview_info) X(napi_get_version) X(napi_create_promise) X(napi_resolve_deferred) \
  X(napi_reject_deferred) X(napi_is_promise) X(napi_run_script) X(napi_adjust_external_memory) X(napi_create_date) X(napi_is_date) \
  X(napi_get_date_value) X(napi_add_finalizer) X(napi_create_bigint_int64) X(napi_create_bigint_uint64) \
  X(napi_create_bigint_words) X(napi_get_value_bigint_int64) X(napi_get_value_bigint_uint64) X(napi_get_value_bigint_words) \
  X(napi_get_all_property_names) X(napi_set_instance_data) X(napi_get_instance_data) X(napi_detach_arraybuffer) \
  X(napi_is_detached_arraybuffer) X(napi_type_tag_object) X(napi_check_object_type_tag) X(napi_object_freeze) X(napi_object_seal) \
  X(napi_module_register) X(napi_fatal_error) X(napi_async_init) X(napi_async_destroy) X(napi_make_callback) X(napi_create_buffer) \
  X(napi_create_external_buffer) X(node_api_create_buffer_from_arraybuffer) X(napi_create_buffer_copy) X(napi_is_buffer) \
  X(napi_get_buffer_info) X(napi_create_async_work) X(napi_delete_async_work) X(napi_queue_async_work) X(napi_cancel_async_work) \
  X(napi_get_node_version) X(napi_get_uv_event_loop) X(napi_fatal_exception) X(napi_add_env_cleanup_hook) \
  X(napi_remove_env_cleanup_hook) X(napi_open_callback_scope) X(napi_close_callback_scope) X(napi_create_threadsafe_function) \
  X(napi_get_threadsafe_function_context) X(napi_call_threadsafe_function) X(napi_acquire_threadsafe_function) \
  X(napi_release_threadsafe_function) X(napi_unref_threadsafe_function) X(napi_ref_threadsafe_function) \
  X(napi_add_async_cleanup_hook) X(napi_remove_async_cleanup_hook) X(node_api_get_module_file_name)
EXPORT void napi_module_register(napi_module *module);

static void export_symbols(void) {
  if (dlsym(RTLD_DEFAULT, "napi_create_function") == (void *)napi_create_function) return;
#define ENTRY(name) {#name, (void *)name},
  static const struct { const char *name; void *address; } entries[] = {NAMES(ENTRY)};
  enum { COUNT = sizeof entries / sizeof *entries };
  struct image {
    Elf64_Ehdr head;
    Elf64_Phdr parts[3];
    Elf64_Dyn dynamic[6];
    Elf64_Sym symbols[COUNT + 1];
    uint32_t hash[3 + COUNT + 1];
    char names[COUNT * 48];
  } *image = must(calloc(1, sizeof *image));
  memcpy(image->head.e_ident, "\x7f" "ELF\2\1\1", 7);
  image->head.e_type = ET_DYN;
#ifdef __x86_64__
  image->head.e_machine = EM_X86_64;
#else
  image->head.e_machine = EM_AARCH64;
#endif
  image->head.e_version = 1;
  image->head.e_phoff = offsetof(struct image, parts);
  image->head.e_ehsize = sizeof(Elf64_Ehdr);
  image->head.e_phentsize = sizeof(Elf64_Phdr);
  image->head.e_phnum = 3;
  image->parts[0] = (Elf64_Phdr){.p_type = PT_LOAD, .p_flags = PF_R | PF_W, .p_filesz = sizeof *image, .p_memsz = sizeof *image, .p_align = 0x10000};
  size_t at = offsetof(struct image, dynamic);
  image->parts[1] = (Elf64_Phdr){.p_type = PT_DYNAMIC, .p_flags = PF_R | PF_W, .p_offset = at, .p_vaddr = at, .p_paddr = at,
    .p_filesz = sizeof image->dynamic, .p_memsz = sizeof image->dynamic, .p_align = 8};
  image->parts[2] = (Elf64_Phdr){.p_type = PT_GNU_STACK, .p_flags = PF_R | PF_W, .p_align = 16};
  // One bucket whose chain holds every symbol in order.
  image->hash[0] = 1;
  image->hash[1] = COUNT + 1;
  image->hash[2] = 1;
  size_t used = 1;
  for (int i = 0; i < COUNT; i++) {
    size_t size = strlen(entries[i].name) + 1;
    image->symbols[i + 1] = (Elf64_Sym){.st_name = (Elf64_Word)used, .st_info = ELF64_ST_INFO(STB_GLOBAL, STT_NOTYPE), .st_shndx = SHN_ABS, .st_value = (uintptr_t)entries[i].address};
    image->hash[3 + i + 1] = i + 1 < COUNT ? (uint32_t)i + 2 : 0;
    memcpy(image->names + used, entries[i].name, size);
    used += size;
  }
  image->dynamic[0] = (Elf64_Dyn){DT_HASH, {offsetof(struct image, hash)}};
  image->dynamic[1] = (Elf64_Dyn){DT_SYMTAB, {offsetof(struct image, symbols)}};
  image->dynamic[2] = (Elf64_Dyn){DT_STRTAB, {offsetof(struct image, names)}};
  image->dynamic[3] = (Elf64_Dyn){DT_STRSZ, {used}};
  image->dynamic[4] = (Elf64_Dyn){DT_SYMENT, {sizeof(Elf64_Sym)}};
  int fd = memfd_create("bloodjs-napi", MFD_CLOEXEC);
  if (fd >= 0 && write(fd, image, sizeof *image) == (ssize_t)sizeof *image) {
    char path[40];
    snprintf(path, sizeof path, "/proc/self/fd/%d", fd);
    // An addon that then misses its symbols reports that itself.
    dlopen(path, RTLD_NOW | RTLD_GLOBAL);
  }
  if (fd >= 0) close(fd);
  free(image);
}
#else
static void export_symbols(void) {}
#endif
// The sharp bridge must come second, so that foreign environments pass here.
void bn_export(void) {
  static pthread_once_t once = PTHREAD_ONCE_INIT;
  pthread_once(&once, export_symbols);
}

// An older addon registers itself from a constructor, once per process.
static pthread_mutex_t load_lock = PTHREAD_MUTEX_INITIALIZER;
static _Thread_local napi_module *registering;
static struct loaded { struct loaded *next; void *library; napi_module *module; } *loaded;
EXPORT void napi_module_register(napi_module *module) { registering = module; }

// url, version, path
static void open_addon(struct vm *vm, int flags, const char *text, size_t size) {
  char *copy = must(malloc(size + 1));
  memcpy(copy, text, size);
  copy[size] = 0;
  const char *url = copy, *version = url + strlen(url) + 1, *path = version + strlen(version) + 1;
  bn_export();
  pthread_mutex_lock(&load_lock);
  sscanf(version, "%u.%u.%u", &node_version.major, &node_version.minor, &node_version.patch);
  registering = NULL;
  void *library = dlopen(path, flags);
  char *problem = library ? NULL : strdup(dlerror());
  napi_module *module = NULL;
  if (library) {
    for (struct loaded *at = loaded; at; at = at->next) if (at->library == library) module = at->module;
    if (registering) {
      struct loaded *own = must(malloc(sizeof *own));
      *own = (struct loaded){loaded, library, module = registering};
      loaded = own;
    }
  }
  pthread_mutex_unlock(&load_lock);
  if (!library) { fail(vm, problem ? problem : "Unknown dlopen failure"); free(problem); free(copy); return; }
  napi_init init = (napi_init)dlsym(library, "napi_register_module_v1");
  if (!init && module) init = module->nm_register_func;
  if (!init) {
    char message[PATH_MAX + 64];
    snprintf(message, sizeof message, "Module did not self-register: '%s'.", path);
    fail(vm, message);
    free(copy);
    return;
  }
  int32_t (*level)(void) = (int32_t (*)(void))dlsym(library, "node_api_module_get_api_version_v1");
  napi_env env = must(calloc(1, sizeof *env));
  *env = (struct env){.magic = MAGIC, .next = vm->envs, .vm = vm, .init = init, .level = level ? level() : 8, .url = strdup(url)};
  struct list *lists[] = {&env->functions, &env->boxes, &env->refs, &env->hooks, &env->deferreds};
  for (int i = 0; i < 5; i++) list_open(lists[i]);
  vm->envs = env;
  free(copy);
  say(vm, KIND_NONE, 0)[OUT_A] = (uintptr_t)env;
}

static void close_vm(struct vm *vm) {
  struct timespec end;
  clock_gettime(CLOCK_REALTIME, &end);
  end.tv_sec += 5;
  pthread_mutex_lock(&queue_lock);
  for (struct work *at = work_first, *next; at; at = next) {
    next = at->next;
    if (at->vm == vm && unqueue(at)) { at->state = WORK_CANCELLED; post(vm, EVENT_WORK, at, NULL); }
  }
  while (vm->running && !pthread_cond_timedwait(&work_done, &queue_lock, &end)) {}
  bool stuck = vm->running > 0;
  pthread_mutex_unlock(&queue_lock);
  // A thread that never ends still uses this memory. Leave all of it alone.
  if (stuck) { fputs("BloodJS: a native addon did not finish its work, so its cleanup was skipped\n", stderr); return; }
  if (vm->envs && begin(vm, (struct job){.kind = JOB_CLOSE})) {
    vm->active->dead = true;
    resume(vm);
  }
  pthread_mutex_lock(&queue_lock);
  for (struct tsfn *own = tsfns; own; own = own->next) if (own->vm == vm) { own->vm = NULL; own->env = NULL; }
  for (int i = 0; i < 2; i++) if (vm->wake[i] >= 0) close(vm->wake[i]);
  pthread_mutex_unlock(&queue_lock);
  while (vm->envs) {
    napi_env env = vm->envs;
    struct list *lists[] = {&env->functions, &env->refs, &env->deferreds};
    for (int i = 0; i < 3; i++) while (lists[i]->next != lists[i]) { struct list *item = lists[i]->next; list_drop(item); free(item); }
    vm->envs = env->next;
    env->magic = 0;
    free(env->url);
    free(env);
  }
  while (vm->idle) { struct fiber *fiber = vm->idle; vm->idle = fiber->outer; fiber_free(fiber); }
  free(vm->stamps);
  free(vm->out);
  free(vm);
}

// Called by the VM. The answer is the size of the message for bn_take.
int64_t bn_step(const uint8_t *data, size_t size) {
  const uint64_t *in = (const uint64_t *)data;
  uint64_t words[IN_WORDS];
  memcpy(words, data, sizeof words);
  struct vm *vm = (struct vm *)(uintptr_t)words[IN_VM];
  if (!vm) {
    vm = must(calloc(1, sizeof *vm));
    vm->wake[0] = vm->wake[1] = -1;
    set_top(vm, SLOT_FIRST);
  }
  vm->in = in;
  vm->in_size = size;
  struct event *event = NULL;
  switch (words[IN_VERB]) {
  case VERB_OPEN:
    open_addon(vm, (int)words[IN_A], (const char *)(in + IN_WORDS), size - IN_WORDS * 8);
    break;
  case VERB_INIT: case VERB_CALL: case VERB_FINALIZE: case VERB_TURN: {
    // Slots from A on are new. B is what the job is about.
    struct job job = {.info.base = words[IN_A]};
    void *target = (void *)(uintptr_t)words[IN_B];
    set_top(vm, words[IN_C]);
    if (words[IN_VERB] == VERB_INIT) { job.kind = JOB_INIT; job.env = target; }
    else if (words[IN_VERB] == VERB_CALL) {
      job.kind = JOB_CALL;
      job.info.fn = target;
      job.info.argc = words[IN_C] - words[IN_A] - 2;
      job.env = job.info.fn->env;
    } else if (words[IN_VERB] == VERB_FINALIZE) { job.kind = JOB_FINALIZE; job.box = target; job.env = job.box->env; }
    else {
      pthread_mutex_lock(&queue_lock);
      event = vm->first;
      if (event) vm->first = event->next;
      if (!vm->first) { vm->last = NULL; vm->signalled = false; }
      pthread_mutex_unlock(&queue_lock);
      if (!event) { say(vm, KIND_NONE, 0); break; }
      job.kind = JOB_TURN;
      job.event = event;
      job.env = event->kind == EVENT_WORK ? ((struct work *)event->target)->env : ((struct tsfn *)event->target)->env;
    }
    if (!begin(vm, job)) { fail(vm, "Cannot reserve a stack for a native addon"); free(event); break; }
    resume(vm);
    break;
  }
  case VERB_KILL:
    vm->active->dead = true;
    // Fall through.
  case VERB_REPLY:
    resume(vm);
    break;
  case VERB_WAKE:
    say(vm, KIND_NONE, 0)[OUT_A] = (uint64_t)(int64_t)vm->wake[0];
    break;
  case VERB_CLOSE:
    close_vm(vm);
    return 0;
  }
  if (vm->out[OUT_KIND] == KIND_DONE && vm->idle && vm->idle->job.kind == JOB_TURN) free(vm->idle->job.event), vm->idle->job.event = NULL;
  pthread_mutex_lock(&queue_lock);
  vm->out[OUT_FLAGS] = (vm->held ? FLAG_HELD : 0) | (vm->open ? FLAG_OPEN : 0) | (vm->first ? FLAG_MORE : 0);
  pthread_mutex_unlock(&queue_lock);
  if (words[IN_VERB] == VERB_OPEN) vm->out[OUT_B] = (uintptr_t)vm;
  spoke = vm;
  return (int64_t)vm->out_size;
}
void bn_take(uint8_t *out, size_t size) { memcpy(out, spoke->out, size); }
// The storage of a buffer, right before the VM answers "address".
void bn_note(const uint8_t *data, size_t size) { noted = size ? data : NULL; }

// A background job on macOS, such as a CI runner, sleeps up to ten times as
// long as it asks for. Only a critical timer still ends on time there.
void bn_sleep(uint64_t ns) {
#ifdef __APPLE__
  int queue = kqueue();
  if (queue >= 0) {
    struct kevent timer, done;
    EV_SET(&timer, 1, EVFILT_TIMER, EV_ADD | EV_ONESHOT, NOTE_NSECONDS | NOTE_CRITICAL, (int64_t)ns, NULL);
    int count = kevent(queue, &timer, 1, &done, 1, NULL);
    close(queue);
    if (count == 1 && !(done.flags & EV_ERROR))
      return;
  }
#endif
  struct timespec pause = {(time_t)(ns / 1000000000), (long)(ns % 1000000000)};
  nanosleep(&pause, NULL);
}

// Gives freed memory back to the system. The allocator keeps it otherwise.
void bn_trim(void) {
#ifdef __APPLE__
  malloc_zone_pressure_relief(NULL, 0);
#elif defined(__GLIBC__)
  malloc_trim(0);
#endif
}
