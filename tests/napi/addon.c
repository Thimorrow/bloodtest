// An addon that calls every group of Node-API functions. The test compiles it
// against Node's own node_api.h, or against the declarations in napi.c.
#ifdef DECLARATIONS
#include DECLARATIONS
typedef int napi_valuetype, napi_typedarray_type;
typedef napi_token napi_async_context, napi_callback_scope;
typedef napi_handle_scope napi_escapable_handle_scope;
typedef uint16_t char16_t;
enum { napi_function = 7, napi_uint8_array = 1, napi_int32_array = 5, napi_default = 0, napi_writable = 1, napi_enumerable = 2, napi_configurable = 4, napi_default_method = 5, napi_default_jsproperty = 7 };
enum { napi_key_own_only = 1, napi_key_enumerable = 2, napi_key_keep_numbers = 0 };
enum { napi_tsfn_nonblocking, napi_tsfn_blocking };
enum { napi_tsfn_release, napi_tsfn_abort };
#define NAPI_AUTO_LENGTH SIZE_MAX
#define NAPI_MODULE_INIT() \
  __attribute__((visibility("default"))) int32_t node_api_module_get_api_version_v1(void) { return 10; } \
  __attribute__((visibility("default"))) napi_value napi_register_module_v1(napi_env env, napi_value exports)
#else
#include <node_api.h>
#endif
#include <dlfcn.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define COUNT(a) (sizeof(a) / sizeof *(a))
#define ARGS(n) napi_value argv[n], self; size_t argc = n; void *data; napi_get_cb_info(env, info, &argc, argv, &self, &data)
#define FN(name) static napi_value name(napi_env env, napi_callback_info info)
#define TRY(call) do { napi_status status_ = call; if (status_) return failed(env, status_, #call); } while (0)

static int finalized;
struct state { int calls; const char *label; };

static napi_value failed(napi_env env, napi_status status, const char *call) {
  bool pending;
  napi_is_exception_pending(env, &pending);
  char text[300];
  snprintf(text, sizeof text, "status %d in %.200s", status, call);
  if (!pending) napi_throw_error(env, "ADDON", text);
  return NULL;
}
static napi_value num(napi_env env, double n) { napi_value v; napi_create_double(env, n, &v); return v; }
static napi_value str(napi_env env, const char *s) { napi_value v; napi_create_string_utf8(env, s, NAPI_AUTO_LENGTH, &v); return v; }
static napi_value flag(napi_env env, bool b) { napi_value v; napi_get_boolean(env, b, &v); return v; }
static napi_value undef(napi_env env) { napi_value v; napi_get_undefined(env, &v); return v; }
static napi_value list(napi_env env) { napi_value v; napi_create_array(env, &v); return v; }
static void push(napi_env env, napi_value to, napi_value v) { uint32_t n; napi_get_array_length(env, to, &n); napi_set_element(env, to, n, v); }
static void done(napi_env env, void *data, void *hint) { finalized++; free(data); (void)env; (void)hint; }

// Everything that can be read from one value, with every status.
FN(inspect) {
  ARGS(1);
  napi_value out = list(env);
  napi_valuetype type;
  double d = -1; int32_t i = -1; uint32_t u = 1; int64_t l = -1; bool b = false; size_t n = 0;
  TRY(napi_typeof(env, argv[0], &type));
  push(env, out, num(env, type));
  napi_status s = napi_get_value_double(env, argv[0], &d); push(env, out, num(env, s)); push(env, out, num(env, d));
  s = napi_get_value_int32(env, argv[0], &i); push(env, out, num(env, s)); push(env, out, num(env, i));
  s = napi_get_value_uint32(env, argv[0], &u); push(env, out, num(env, s)); push(env, out, num(env, u));
  s = napi_get_value_int64(env, argv[0], &l); push(env, out, num(env, s)); push(env, out, num(env, (double)l));
  s = napi_get_value_bool(env, argv[0], &b); push(env, out, num(env, s)); push(env, out, flag(env, b));
  s = napi_get_value_string_utf8(env, argv[0], NULL, 0, &n); push(env, out, num(env, s)); push(env, out, num(env, n));
#define ASK(call) s = call(env, argv[0], &b); push(env, out, num(env, s)); push(env, out, flag(env, b))
  ASK(napi_is_array); ASK(napi_is_error); ASK(napi_is_promise); ASK(napi_is_date); ASK(napi_is_arraybuffer);
  ASK(napi_is_typedarray); ASK(napi_is_dataview); ASK(napi_is_buffer); ASK(napi_is_detached_arraybuffer);
  return out;
}
// Text in the three encodings, cut to the given number of units.
FN(text) {
  ARGS(2);
  uint32_t room; size_t n; napi_value out = list(env), copy;
  char narrow[256]; char16_t wide[256];
  TRY(napi_get_value_uint32(env, argv[1], &room));
  TRY(napi_get_value_string_utf8(env, argv[0], NULL, 0, &n)); push(env, out, num(env, n));
  TRY(napi_get_value_string_latin1(env, argv[0], NULL, 0, &n)); push(env, out, num(env, n));
  TRY(napi_get_value_string_utf16(env, argv[0], NULL, 0, &n)); push(env, out, num(env, n));
  TRY(napi_get_value_string_utf8(env, argv[0], narrow, room, &n)); push(env, out, num(env, n));
  TRY(napi_create_buffer_copy(env, n + 1, narrow, NULL, &copy)); push(env, out, copy);
  TRY(napi_get_value_string_latin1(env, argv[0], narrow, room, &n)); push(env, out, num(env, n));
  TRY(napi_create_buffer_copy(env, n + 1, narrow, NULL, &copy)); push(env, out, copy);
  TRY(napi_get_value_string_utf16(env, argv[0], wide, room, &n)); push(env, out, num(env, n));
  TRY(napi_create_buffer_copy(env, 2 * n + 2, wide, NULL, &copy)); push(env, out, copy);
  return out;
}
static void release(napi_env env, void *data, void *hint) { (void)env; (void)data; ++*(int *)hint; }
FN(make) {
  napi_value out = list(env), v, w;
  static char16_t wide[] = {0x61, 0xd83d, 0xde00, 0xd800, 0x20ac, 0xfdd0, 0};
  static char outside[] = "ext\xe9rn";
  static int released;
  bool copied;
#define ADD(call) TRY(call); push(env, out, v)
  ADD(napi_create_double(env, -0.0, &v)); ADD(napi_create_double(env, 0.1, &v));
  ADD(napi_create_int32(env, -5, &v)); ADD(napi_create_uint32(env, 4294967295u, &v)); ADD(napi_create_int64(env, -9007199254740993, &v));
  ADD(napi_create_string_utf8(env, "gr\xc3\xbc\xc3\x9f \xf0\x9f\x98\x80 \xff\xe2\x82 \xef\xb7\x90", NAPI_AUTO_LENGTH, &v));
  ADD(napi_create_string_utf8(env, "abcdef", 3, &v)); ADD(napi_create_string_utf8(env, NULL, 0, &v));
  ADD(napi_create_string_latin1(env, "caf\xe9", NAPI_AUTO_LENGTH, &v)); ADD(napi_create_string_utf16(env, wide, NAPI_AUTO_LENGTH, &v));
  ADD(node_api_create_property_key_utf16(env, wide, 3, &v)); ADD(node_api_create_property_key_utf8(env, "key", 3, &v)); ADD(node_api_create_property_key_latin1(env, "\xe4", 1, &v));
  released = 0;
  ADD(node_api_create_external_string_latin1(env, outside, NAPI_AUTO_LENGTH, release, &released, &v, &copied));
  ADD(node_api_create_external_string_utf16(env, wide, 3, NULL, NULL, &v, NULL));
  ADD(napi_get_null(env, &v)); ADD(napi_get_undefined(env, &v)); ADD(napi_get_boolean(env, true, &v)); ADD(napi_get_global(env, &v));
  TRY(napi_create_string_utf8(env, "mark", 4, &w)); ADD(napi_create_symbol(env, w, &v)); ADD(napi_create_symbol(env, NULL, &v));
  ADD(node_api_symbol_for(env, "shared", NAPI_AUTO_LENGTH, &v)); ADD(napi_create_array_with_length(env, 3, &v)); ADD(napi_create_object(env, &v));
  push(env, out, num(env, napi_create_symbol(env, num(env, 1), &v)));
  ADD(napi_create_date(env, 1e12, &v)); double time; TRY(napi_get_date_value(env, v, &time)); push(env, out, num(env, time));
  push(env, out, num(env, napi_get_date_value(env, num(env, 1), &time)));
  return out;
}
FN(props) {
  ARGS(2);
  napi_value o = argv[0], out = list(env), v; bool b = false; napi_status s;
#define STEP(call, value) s = call; push(env, out, num(env, s)); if (!s) push(env, out, value)
  STEP(napi_set_property(env, o, str(env, "a"), num(env, 1)), undef(env));
  STEP(napi_set_named_property(env, o, "b\xc3\xa4", argv[1]), undef(env));
  STEP(napi_set_element(env, o, 7, str(env, "seven")), undef(env));
  STEP(napi_get_property(env, o, str(env, "a"), &v), v);
  STEP(napi_get_named_property(env, o, "b\xc3\xa4", &v), v);
  STEP(napi_get_element(env, o, 7, &v), v);
  STEP(napi_get_named_property(env, o, "missing", &v), v);
  STEP(napi_has_property(env, o, str(env, "toString"), &b), flag(env, b));
  STEP(napi_has_own_property(env, o, str(env, "toString"), &b), flag(env, b));
  STEP(napi_has_own_property(env, o, num(env, 7), &b), flag(env, b));
  STEP(napi_has_named_property(env, o, "a", &b), flag(env, b));
  STEP(napi_has_element(env, o, 7, &b), flag(env, b));
  STEP(napi_delete_property(env, o, str(env, "a"), &b), flag(env, b));
  STEP(napi_delete_element(env, o, 7, &b), flag(env, b));
  STEP(napi_get_property_names(env, o, &v), v);
  STEP(napi_get_prototype(env, o, &v), v);
  return out;
}
FN(names) {
  ARGS(4);
  uint32_t mode, filter, conversion; napi_value v;
  napi_get_value_uint32(env, argv[1], &mode); napi_get_value_uint32(env, argv[2], &filter); napi_get_value_uint32(env, argv[3], &conversion);
  TRY(napi_get_all_property_names(env, argv[0], mode, filter, conversion, &v));
  return v;
}
// The status of every operation on a value that makes it fail, and whether an exception waits.
FN(statuses) {
  ARGS(3);
  napi_value out = list(env), v, key = str(env, "key"); bool b; napi_value none[1] = {argv[0]};
  napi_property_descriptor one = {"made", 0, 0, 0, 0, key, napi_default, 0};
#define STATUS(call) do { napi_status s_ = call; bool waits_ = false; napi_is_exception_pending(env, &waits_); if (waits_) napi_get_and_clear_last_exception(env, &v); push(env, out, num(env, s_ * 10 + waits_)); } while (0)
  STATUS(napi_set_property(env, argv[0], key, key)); STATUS(napi_get_property(env, argv[0], key, &v)); STATUS(napi_has_property(env, argv[0], key, &b));
  STATUS(napi_has_own_property(env, argv[0], key, &b)); STATUS(napi_delete_property(env, argv[0], key, &b));
  STATUS(napi_set_named_property(env, argv[0], "key", key)); STATUS(napi_get_named_property(env, argv[0], "key", &v)); STATUS(napi_has_named_property(env, argv[0], "key", &b));
  STATUS(napi_set_element(env, argv[0], 1, key)); STATUS(napi_get_element(env, argv[0], 1, &v)); STATUS(napi_has_element(env, argv[0], 1, &b)); STATUS(napi_delete_element(env, argv[0], 1, &b));
  STATUS(napi_get_property_names(env, argv[0], &v)); STATUS(napi_get_all_property_names(env, argv[0], napi_key_own_only, napi_key_enumerable, napi_key_keep_numbers, &v));
  STATUS(napi_get_prototype(env, argv[0], &v)); STATUS(napi_object_freeze(env, argv[0])); STATUS(napi_object_seal(env, argv[0])); STATUS(napi_define_properties(env, argv[0], 1, &one));
  STATUS(napi_type_tag_object(env, argv[0], &(napi_type_tag){1, 2})); STATUS(napi_check_object_type_tag(env, argv[0], &(napi_type_tag){1, 2}, &b));
  STATUS(napi_instanceof(env, argv[0], argv[1], &b)); STATUS(napi_instanceof(env, key, argv[0], &b)); STATUS(napi_strict_equals(env, argv[0], argv[0], &b));
  STATUS(napi_call_function(env, NULL, argv[1], 1, none, &v)); STATUS(napi_call_function(env, argv[0], argv[0], 0, NULL, &v)); STATUS(napi_new_instance(env, argv[1], 1, none, &v)); STATUS(napi_new_instance(env, argv[0], 0, NULL, &v));
  STATUS(napi_coerce_to_bool(env, argv[0], &v)); STATUS(napi_coerce_to_number(env, argv[0], &v)); STATUS(napi_coerce_to_string(env, argv[0], &v)); STATUS(napi_coerce_to_object(env, argv[0], &v));
  STATUS(napi_get_array_length(env, argv[0], &(uint32_t){0})); STATUS(napi_wrap(env, argv[0], &one, NULL, NULL, NULL)); STATUS(napi_unwrap(env, argv[0], (void **)&v)); STATUS(napi_remove_wrap(env, argv[0], (void **)&v));
  STATUS(napi_get_value_external(env, argv[0], (void **)&v)); STATUS(napi_add_finalizer(env, argv[0], &one, NULL, NULL, NULL)); STATUS(napi_throw(env, argv[0])); STATUS(napi_run_script(env, argv[2], &v));
  STATUS(napi_get_typedarray_info(env, argv[0], NULL, NULL, NULL, NULL, NULL)); STATUS(napi_get_dataview_info(env, argv[0], NULL, NULL, NULL, NULL)); STATUS(napi_get_arraybuffer_info(env, argv[0], NULL, NULL)); STATUS(napi_get_buffer_info(env, argv[0], NULL, NULL)); STATUS(napi_detach_arraybuffer(env, argv[0])); STATUS(napi_get_date_value(env, argv[0], &(double){0}));
  STATUS(napi_create_typedarray(env, napi_uint8_array, 1, argv[0], 0, &v)); STATUS(napi_create_dataview(env, 1, argv[0], 0, &v)); STATUS(napi_create_symbol(env, argv[0], &v)); STATUS(napi_create_error(env, NULL, argv[0], &v)); STATUS(napi_get_value_bigint_int64(env, argv[0], &(int64_t){0}, &b)); STATUS(napi_create_date(env, 1, &v));
  return out;
}
FN(coerce) {
  ARGS(1);
  napi_value out = list(env), v, error;
#define TURN(call) do { napi_status s_ = call(env, argv[0], &v); push(env, out, num(env, s_)); if (s_ == napi_pending_exception) { napi_get_and_clear_last_exception(env, &error); push(env, out, error); } else if (!s_) push(env, out, v); } while (0)
  napi_status s = napi_coerce_to_bool(env, argv[0], &v); push(env, out, num(env, s)); push(env, out, v);
  s = napi_coerce_to_number(env, argv[0], &v); if (s == napi_pending_exception) napi_get_and_clear_last_exception(env, &v); push(env, out, num(env, s)); push(env, out, v);
  s = napi_coerce_to_string(env, argv[0], &v); if (s == napi_pending_exception) napi_get_and_clear_last_exception(env, &v); push(env, out, num(env, s)); push(env, out, v);
  s = napi_coerce_to_object(env, argv[0], &v); push(env, out, num(env, s)); if (!s) push(env, out, v);
  return out;
}
// The next call overwrites what napi_get_last_error_info points at.
static void report(napi_env env, napi_value out, const napi_extended_error_info *last) {
  napi_status code = last->error_code; const char *message = last->error_message;
  push(env, out, num(env, code)); push(env, out, str(env, message));
}
FN(errors) {
  ARGS(1);
  napi_value out = list(env), v; const napi_extended_error_info *last;
  ADD(napi_create_error(env, str(env, "E_CODE"), str(env, "plain"), &v)); ADD(napi_create_error(env, NULL, str(env, "bare"), &v));
  ADD(napi_create_type_error(env, str(env, "E_TYPE"), str(env, "type"), &v)); ADD(napi_create_range_error(env, NULL, str(env, "range"), &v));
  ADD(node_api_create_syntax_error(env, NULL, str(env, "syntax"), &v));
  push(env, out, num(env, napi_create_error(env, NULL, num(env, 1), &v)));
  double d;
  napi_get_value_double(env, str(env, "x"), &d); napi_get_last_error_info(env, &last);
  report(env, out, last);
  napi_get_value_double(env, NULL, &d); napi_get_last_error_info(env, &last);
  report(env, out, last);
  napi_get_undefined(env, &v); napi_get_last_error_info(env, &last);
  napi_status code = last->error_code; bool none = last->error_message == NULL;
  push(env, out, num(env, code)); push(env, out, flag(env, none));
  return out;
}
FN(throws) {
  ARGS(2);
  int32_t kind; napi_get_value_int32(env, argv[0], &kind);
  if (kind == 0) napi_throw(env, argv[1]);
  if (kind == 1) napi_throw_error(env, "E_ONE", "one");
  if (kind == 2) napi_throw_type_error(env, NULL, "two");
  if (kind == 3) napi_throw_range_error(env, "E_THREE", "three");
  if (kind == 4) node_api_throw_syntax_error(env, "E_FOUR", "four");
  return num(env, 99);
}
// Call a function and look at the exception, or let it pass.
FN(attempt) {
  ARGS(3);
  napi_value v, out = list(env), rest = argv[2]; bool b; double d;
  napi_status s = napi_call_function(env, self, argv[0], argc > 2 ? 1 : 0, &rest, &v);
  napi_is_exception_pending(env, &b);
  napi_status during = napi_get_named_property(env, argv[0], "name", &v), reading = napi_get_value_double(env, num(env, 4), &d), object;
  napi_value made; object = napi_create_object(env, &made);
  bool pass; napi_get_value_bool(env, argv[1], &pass);
  if (pass) return NULL;
  napi_value error; napi_get_and_clear_last_exception(env, &error);
  push(env, out, num(env, s)); push(env, out, flag(env, b)); push(env, out, num(env, during)); push(env, out, num(env, reading)); push(env, out, num(env, object)); push(env, out, error);
  napi_get_and_clear_last_exception(env, &error); push(env, out, error);
  return out;
}
FN(invoke) {
  napi_value argv[12], self, v, out = list(env); size_t argc = 12;
  napi_get_cb_info(env, info, &argc, argv, &self, NULL);
  size_t given = argc; if (argc > 12) argc = 12;
  TRY(napi_call_function(env, argv[0], argv[1], argc - 2, argv + 2, &v));
  push(env, out, v); push(env, out, self); push(env, out, num(env, given));
  return out;
}
FN(construct) {
  napi_value argv[6], v; size_t argc = 6;
  napi_get_cb_info(env, info, &argc, argv, NULL, NULL);
  TRY(napi_new_instance(env, argv[0], argc - 1, argv + 1, &v));
  return v;
}
FN(target) { napi_value v; TRY(napi_get_new_target(env, info, &v)); return v ? v : str(env, "none"); }
FN(is) {
  ARGS(2);
  bool a = false, b = false; napi_value out = list(env);
  TRY(napi_strict_equals(env, argv[0], argv[1], &a));
  TRY(napi_instanceof(env, argv[0], argv[1], &b));
  push(env, out, flag(env, a)); push(env, out, flag(env, b));
  return out;
}
// A wrapped class
struct point { double x, y; };
FN(point_new) {
  ARGS(2);
  struct point *p = calloc(1, sizeof *p);
  napi_get_value_double(env, argv[0], &p->x); napi_get_value_double(env, argv[1], &p->y);
  TRY(napi_wrap(env, self, p, done, NULL, NULL));
  return self;
}
#define POINT ARGS(1); struct point *p; TRY(napi_unwrap(env, self, (void **)&p))
FN(point_x) { POINT; return num(env, p->x); }
FN(point_set) { POINT; napi_get_value_double(env, argv[0], &p->x); return NULL; }
FN(point_sum) { POINT; return num(env, p->x + p->y); }
FN(point_data) { ARGS(1); return str(env, data ? data : "nothing"); }
FN(unwrap) {
  ARGS(1);
  struct point *p; napi_value out = list(env); int other;
  napi_status fresh = napi_wrap(env, argv[0], &other, NULL, NULL, NULL); push(env, out, num(env, fresh));
  TRY(napi_remove_wrap(env, argv[0], (void **)&p)); if (fresh) { push(env, out, num(env, p->x)); free(p); }
  push(env, out, num(env, napi_unwrap(env, argv[0], (void **)&p))); push(env, out, num(env, napi_unwrap(env, num(env, 1), (void **)&p)));
  return out;
}
FN(define) {
  ARGS(1);
  napi_property_descriptor all[] = {
    {"plain", 0, 0, 0, 0, num(env, 5), napi_default, 0}, {"shown", 0, 0, 0, 0, num(env, 6), napi_enumerable | napi_writable | napi_configurable, 0},
    {"method", 0, target, 0, 0, 0, napi_default_method, 0}, {NULL, str(env, "keyed"), 0, point_data, point_data, 0, napi_enumerable, "getter"},
  };
  TRY(napi_define_properties(env, argv[0], COUNT(all), all));
  return argv[0];
}
FN(tags) {
  ARGS(1);
  static const napi_type_tag one = {0x1111222233334444, 0x5555666677778888}, two = {1, 2}; bool b; napi_value out = list(env);
  TRY(napi_type_tag_object(env, argv[0], &one)); push(env, out, num(env, napi_type_tag_object(env, argv[0], &two)));
  TRY(napi_check_object_type_tag(env, argv[0], &one, &b)); push(env, out, flag(env, b));
  TRY(napi_check_object_type_tag(env, argv[0], &two, &b)); push(env, out, flag(env, b));
  return out;
}
FN(freeze) { ARGS(2); TRY(napi_object_freeze(env, argv[0])); TRY(napi_object_seal(env, argv[1])); return NULL; }
FN(external) { napi_value v; int *n = malloc(sizeof *n); *n = 42; TRY(napi_create_external(env, n, done, NULL, &v)); return v; }
FN(external_get) {
  ARGS(1);
  int *n; napi_valuetype type; napi_value out = list(env);
  napi_status s = napi_get_value_external(env, argv[0], (void **)&n);
  napi_typeof(env, argv[0], &type); push(env, out, num(env, s)); push(env, out, num(env, type)); if (!s) push(env, out, num(env, *n));
  return out;
}
FN(watch) { ARGS(1); TRY(napi_add_finalizer(env, argv[0], malloc(1), done, NULL, NULL)); return NULL; }
FN(finals) { return num(env, finalized); }
// References
static napi_ref refs[64];
FN(ref_new) { ARGS(3); uint32_t i, n; napi_get_value_uint32(env, argv[0], &i); napi_get_value_uint32(env, argv[2], &n); TRY(napi_create_reference(env, argv[1], n, refs + i)); return NULL; }
FN(ref_get) { ARGS(1); uint32_t i; napi_get_value_uint32(env, argv[0], &i); napi_value v; TRY(napi_get_reference_value(env, refs[i], &v)); return v ? v : str(env, "gone"); }
FN(ref_up) { ARGS(1); uint32_t i, n; napi_get_value_uint32(env, argv[0], &i); TRY(napi_reference_ref(env, refs[i], &n)); return num(env, n); }
FN(ref_down) { ARGS(1); uint32_t i, n; napi_get_value_uint32(env, argv[0], &i); TRY(napi_reference_unref(env, refs[i], &n)); return num(env, n); }
FN(ref_drop) { ARGS(1); uint32_t i; napi_get_value_uint32(env, argv[0], &i); TRY(napi_delete_reference(env, refs[i])); return NULL; }
FN(scopes) {
  ARGS(1);
  double sum = 0; uint32_t n; napi_get_value_uint32(env, argv[0], &n);
  napi_value out = list(env), kept, inner, again;
  for (uint32_t i = 0; i < n; i++) {
    napi_handle_scope scope; napi_value v; double d;
    TRY(napi_open_handle_scope(env, &scope)); TRY(napi_create_double(env, i, &v)); TRY(napi_get_value_double(env, v, &d)); sum += d;
    TRY(napi_close_handle_scope(env, scope));
  }
  napi_escapable_handle_scope scope;
  TRY(napi_open_escapable_handle_scope(env, &scope)); inner = str(env, "escaped"); str(env, "lost");
  TRY(napi_escape_handle(env, scope, inner, &kept)); push(env, out, num(env, napi_escape_handle(env, scope, inner, &again)));
  TRY(napi_close_escapable_handle_scope(env, scope));
  for (int i = 0; i < 100; i++) num(env, i);
  push(env, out, num(env, sum)); push(env, out, kept);
  return out;
}
// Only for BloodJS: Node does not check handles.
static napi_value stale;
FN(keep_handle) { ARGS(1); stale = argv[0]; return NULL; }
FN(use_handle) { ARGS(1); double d; return num(env, napi_get_value_double(env, stale, &d)); }
// Binary data
FN(views) {
  ARGS(1);
  napi_typedarray_type type; size_t n, offset; void *bytes; napi_value out = list(env), store; bool typed;
  napi_is_typedarray(env, argv[0], &typed);
  if (typed) { TRY(napi_get_typedarray_info(env, argv[0], &type, &n, &bytes, &store, &offset)); push(env, out, num(env, type)); }
  else TRY(napi_get_dataview_info(env, argv[0], &n, &bytes, &store, &offset));
  push(env, out, num(env, n)); push(env, out, num(env, offset)); push(env, out, store);
  if (n) ((unsigned char *)bytes)[0] ^= 255;
  TRY(napi_get_buffer_info(env, argv[0], &bytes, &n)); push(env, out, num(env, n));
  int sum = 0; for (size_t i = 0; i < n; i++) sum += ((unsigned char *)bytes)[i];
  push(env, out, num(env, sum));
  return out;
}
static unsigned char *held;
FN(buffers) {
  napi_value out = list(env), v, store; void *bytes; size_t n;
  TRY(napi_create_buffer(env, 4, &bytes, &v)); memcpy(bytes, "abcd", 4); push(env, out, v);
  TRY(napi_create_buffer_copy(env, 3, "xyz", &bytes, &v)); ((char *)bytes)[0] = 'X'; push(env, out, v);
  TRY(napi_create_arraybuffer(env, 16, &bytes, &store)); for (int i = 0; i < 16; i++) ((char *)bytes)[i] = i; push(env, out, store); held = bytes;
  TRY(napi_get_arraybuffer_info(env, store, &bytes, &n)); push(env, out, num(env, n)); push(env, out, flag(env, bytes == held));
  for (int type = 0; type < 11; type++) { TRY(napi_create_typedarray(env, type, 1, store, 8, &v)); push(env, out, v); }
  TRY(napi_create_dataview(env, 4, store, 2, &v)); push(env, out, v);
  TRY(node_api_create_buffer_from_arraybuffer(env, store, 1, 3, &v)); push(env, out, v);
#define WRONG(call) push(env, out, num(env, call)); napi_get_and_clear_last_exception(env, &v); push(env, out, v)
  WRONG(napi_create_typedarray(env, napi_int32_array, 1, store, 1, &v)); WRONG(napi_create_typedarray(env, napi_int32_array, 9, store, 0, &v)); WRONG(napi_create_dataview(env, 20, store, 0, &v));
  TRY(napi_create_buffer(env, 0, &bytes, &v)); push(env, out, v);
  return out;
}
FN(poke) { ARGS(1); uint32_t n; napi_get_value_uint32(env, argv[0], &n); held[n]++; return num(env, held[n]); }
FN(detach) { ARGS(1); bool b; TRY(napi_detach_arraybuffer(env, argv[0])); TRY(napi_is_detached_arraybuffer(env, argv[0], &b)); return flag(env, b); }
FN(bigints) {
  ARGS(1);
  napi_value out = list(env), v; int64_t i; uint64_t u, words[4] = {0}, some[] = {1, 0, 0xffffffffffffffff}; bool lossless; int sign; size_t n = 4;
  napi_status s = napi_get_value_bigint_int64(env, argv[0], &i, &lossless); push(env, out, num(env, s)); if (s) return out;
  TRY(napi_create_bigint_int64(env, i, &v)); push(env, out, v); push(env, out, flag(env, lossless));
  TRY(napi_get_value_bigint_uint64(env, argv[0], &u, &lossless)); TRY(napi_create_bigint_uint64(env, u, &v)); push(env, out, v); push(env, out, flag(env, lossless));
  TRY(napi_get_value_bigint_words(env, argv[0], NULL, &n, NULL)); push(env, out, num(env, n)); n = 4;
  TRY(napi_get_value_bigint_words(env, argv[0], &sign, &n, words)); push(env, out, num(env, sign)); push(env, out, num(env, n)); if (n > 4) n = 4;
  TRY(napi_create_bigint_words(env, sign, n, words, &v)); push(env, out, v);
  TRY(napi_create_bigint_words(env, 1, 3, some, &v)); push(env, out, v);
  return out;
}
FN(script) { ARGS(1); napi_value v; TRY(napi_run_script(env, argv[0], &v)); return v; }
FN(promise) {
  ARGS(2);
  napi_deferred d; napi_value v; bool reject = false; napi_get_value_bool(env, argv[1], &reject);
  TRY(napi_create_promise(env, &d, &v));
  if (reject) TRY(napi_reject_deferred(env, d, argv[0])); else TRY(napi_resolve_deferred(env, d, argv[0]));
  return v;
}
FN(callback_scope) {
  ARGS(1);
  napi_async_context context; napi_callback_scope scope; napi_value v, name = str(env, "test"), resource;
  napi_create_object(env, &resource);
  TRY(napi_async_init(env, resource, name, &context)); TRY(napi_open_callback_scope(env, resource, context, &scope));
  TRY(napi_make_callback(env, context, self, argv[0], 0, NULL, &v)); TRY(napi_close_callback_scope(env, scope)); TRY(napi_async_destroy(env, context));
  return v;
}
FN(environment) {
  struct state *state; napi_value out = list(env); uint32_t version; const napi_node_version *node; const char *file; int64_t memory;
  TRY(napi_get_instance_data(env, (void **)&state)); push(env, out, num(env, ++state->calls)); push(env, out, str(env, state->label));
  TRY(napi_get_version(env, &version)); push(env, out, flag(env, version >= 10));
  TRY(napi_get_node_version(env, &node)); push(env, out, flag(env, node->major >= 20 && !strcmp(node->release, "node")));
  TRY(node_api_get_module_file_name(env, &file)); push(env, out, str(env, file));
  TRY(napi_adjust_external_memory(env, 1000, &memory)); TRY(napi_adjust_external_memory(env, -1000, &memory));
  // Some addons look every function up while they run.
  void *(*found)(void) = (void *(*)(void))dlsym(dlopen(NULL, RTLD_LAZY), "napi_create_object"); push(env, out, flag(env, found == (void *(*)(void))napi_create_object));
  return out;
}
// Async work
struct task { napi_async_work work; napi_deferred deferred; int input, output, pause; pthread_t thread; };
static void task_run(napi_env env, void *data) { struct task *t = data; (void)env; if (t->pause) usleep(t->pause * 1000); t->output = t->input * 2; t->thread = pthread_self(); }
static void task_done(napi_env env, napi_status status, void *data) {
  struct task *t = data; napi_value v = status == napi_cancelled ? str(env, "cancelled") : num(env, t->output);
  if (status == napi_ok && pthread_equal(t->thread, pthread_self())) v = str(env, "same thread");
  if (t->input == 13) napi_reject_deferred(env, t->deferred, v); else napi_resolve_deferred(env, t->deferred, v);
  napi_delete_async_work(env, t->work); free(t);
}
static struct task *last;
FN(work) {
  ARGS(2);
  struct task *t = calloc(1, sizeof *t); napi_value v;
  napi_get_value_int32(env, argv[0], &t->input); napi_get_value_int32(env, argv[1], &t->pause);
  TRY(napi_create_promise(env, &t->deferred, &v)); TRY(napi_create_async_work(env, NULL, str(env, "work"), task_run, task_done, t, &t->work)); TRY(napi_queue_async_work(env, t->work));
  last = t;
  return v;
}
FN(cancel) { return num(env, napi_cancel_async_work(env, last->work)); }
// Thread-safe functions
struct crowd { napi_threadsafe_function fn; int count, abort; pthread_t threads[8]; int threads_count; napi_ref after; long sum; };
struct crew { struct crowd *crowd; int id; };
static void crowd_call(napi_env env, napi_value fn, void *context, void *data) {
  struct crowd *c = context; long n = (long)data; c->sum += n;
  if (!env || !fn) return;
  napi_value argv[1] = {num(env, n)};
  napi_call_function(env, undef(env), fn, 1, argv, NULL);
}
static void *crowd_run(void *data) {
  struct crew *w = data; struct crowd *c = w->crowd;
  for (int i = 0; i < c->count; i++) if (napi_call_threadsafe_function(c->fn, (void *)(long)(w->id * 1000 + i), napi_tsfn_blocking)) { free(w); return NULL; }
  napi_release_threadsafe_function(c->fn, napi_tsfn_release); free(w);
  return NULL;
}
static void crowd_end(napi_env env, void *data, void *context) {
  struct crowd *c = context; napi_value fn, argv[1]; (void)data;
  for (int i = 0; i < c->threads_count; i++) pthread_join(c->threads[i], NULL);
  if (!napi_get_reference_value(env, c->after, &fn) && fn) { argv[0] = num(env, c->sum); napi_call_function(env, undef(env), fn, 1, argv, NULL); napi_delete_reference(env, c->after); }
  free(c);
}
FN(crowd) {
  ARGS(5);
  struct crowd *c = calloc(1, sizeof *c); uint32_t limit; void *context;
  napi_get_value_int32(env, argv[0], &c->threads_count); napi_get_value_int32(env, argv[1], &c->count); napi_get_value_uint32(env, argv[2], &limit);
  TRY(napi_create_reference(env, argv[4], 1, &c->after));
  napi_valuetype type; napi_typeof(env, argv[3], &type);
  TRY(napi_create_threadsafe_function(env, type == napi_function ? argv[3] : NULL, NULL, str(env, "crowd"), limit, c->threads_count, NULL, crowd_end, c, crowd_call, &c->fn));
  TRY(napi_get_threadsafe_function_context(c->fn, &context)); if (context != c) return str(env, "wrong context");
  for (int i = 0; i < c->threads_count; i++) { struct crew *w = malloc(sizeof *w); *w = (struct crew){c, i + 1}; pthread_create(c->threads + i, NULL, crowd_run, w); }
  return NULL;
}
static napi_threadsafe_function idle;
FN(idle_open) {
  ARGS(2);
  uint32_t limit; napi_get_value_uint32(env, argv[1], &limit);
  TRY(napi_create_threadsafe_function(env, argv[0], NULL, str(env, "idle"), limit, 1, NULL, NULL, NULL, NULL, &idle));
  TRY(napi_unref_threadsafe_function(env, idle));
  return NULL;
}
FN(idle_call) { return num(env, napi_call_threadsafe_function(idle, NULL, napi_tsfn_nonblocking)); }
FN(idle_hold) { ARGS(1); bool b; napi_get_value_bool(env, argv[0], &b); return num(env, b ? napi_ref_threadsafe_function(env, idle) : napi_unref_threadsafe_function(env, idle)); }
FN(idle_close) { ARGS(1); bool b; napi_get_value_bool(env, argv[0], &b); napi_value out = list(env); push(env, out, num(env, napi_acquire_threadsafe_function(idle))); push(env, out, num(env, napi_release_threadsafe_function(idle, napi_tsfn_release))); push(env, out, num(env, napi_release_threadsafe_function(idle, b ? napi_tsfn_abort : napi_tsfn_release))); return out; }
// Cleanup. Written directly, because JavaScript has ended.
static void hook(void *data) { char text[40]; int n = snprintf(text, sizeof text, "hook %s\n", (char *)data); if (write(1, text, n) < 0) abort(); }
FN(hooks) { TRY(napi_add_env_cleanup_hook(env, hook, "one")); TRY(napi_add_env_cleanup_hook(env, hook, "two")); TRY(napi_add_env_cleanup_hook(env, hook, "three")); TRY(napi_remove_env_cleanup_hook(env, hook, "two")); return NULL; }
FN(unsupported) {
  void *loop; const napi_extended_error_info *last; napi_value out = list(env), v;
  napi_status status = napi_get_uv_event_loop(env, (void *)&loop);
  napi_get_last_error_info(env, &last);
  const char *text = last->error_message;
  push(env, out, num(env, status)); push(env, out, str(env, text));
  push(env, out, num(env, napi_create_external_buffer(env, 3, (void *)"abc", NULL, NULL, &v)));
  return out;
}
static void fatal_done(napi_env env, napi_status status, void *data) { (void)status; (void)data; napi_throw_error(env, "E_LATE", "late"); }
static void nothing(napi_env env, void *data) { (void)env; (void)data; }
FN(late) { static napi_async_work w; TRY(napi_create_async_work(env, NULL, str(env, "late"), nothing, fatal_done, NULL, &w)); TRY(napi_queue_async_work(env, w)); return NULL; }

static void drop_state(napi_env env, void *data, void *hint) { (void)env; (void)hint; free(data); }
NAPI_MODULE_INIT() {
  struct state *state = calloc(1, sizeof *state); state->label = "own";
  TRY(napi_set_instance_data(env, state, drop_state, NULL));
#define ITEM(f) {#f, 0, f, 0, 0, 0, napi_default_jsproperty, 0}
  napi_property_descriptor all[] = {
    ITEM(inspect), ITEM(statuses), ITEM(text), ITEM(make), ITEM(props), ITEM(names), ITEM(coerce), ITEM(errors), ITEM(throws), ITEM(attempt), ITEM(invoke), ITEM(construct), ITEM(is), ITEM(unwrap), ITEM(define), ITEM(tags),
    ITEM(freeze), ITEM(external), ITEM(external_get), ITEM(watch), ITEM(finals), ITEM(ref_new), ITEM(ref_get), ITEM(ref_up), ITEM(ref_down), ITEM(ref_drop), ITEM(scopes), ITEM(keep_handle), ITEM(use_handle), ITEM(views), ITEM(buffers), ITEM(poke), ITEM(detach),
    ITEM(bigints), ITEM(script), ITEM(promise), ITEM(callback_scope), ITEM(environment), ITEM(work), ITEM(cancel), ITEM(crowd), ITEM(idle_open), ITEM(idle_call), ITEM(idle_hold), ITEM(idle_close), ITEM(hooks), ITEM(unsupported), ITEM(late),
  };
  TRY(napi_define_properties(env, exports, COUNT(all), all));
  napi_value v;
  TRY(napi_create_function(env, "target", NAPI_AUTO_LENGTH, target, NULL, &v)); TRY(napi_set_named_property(env, exports, "target", v));
  napi_property_descriptor point[] = {
    {"x", 0, 0, point_x, point_set, 0, napi_default, 0}, {"y", 0, 0, point_x, 0, 0, napi_enumerable, 0}, {"sum", 0, point_sum, 0, 0, 0, napi_default_method, 0},
    {"origin", 0, point_data, 0, 0, 0, napi_static, "static data"}, {"LIMIT", 0, 0, 0, 0, num(env, 100), napi_static | napi_enumerable, 0}, {"data", 0, point_data, 0, 0, 0, napi_default, "own data"},
  };
  TRY(napi_define_class(env, "Point", NAPI_AUTO_LENGTH, point_new, "class data", COUNT(point), point, &v));
  TRY(napi_set_named_property(env, exports, "Point", v));
  return exports;
}
