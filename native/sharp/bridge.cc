// Optional adapter for the Node-API calls used by sharp. Only the
// platform binaries of the releases in versions.json are loaded. Each call owns its handles and work
// until the addon's completion callback returns on the same VM thread.
#include <JavaScriptCore/JavaScript.h>
#include <node_api.h>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <map>
#include <mutex>
#include <string>
#include <vector>

static JSValueRef js(napi_value v) { return reinterpret_cast<JSValueRef>(v); }
static JSObjectRef obj(napi_value v) { return reinterpret_cast<JSObjectRef>(v); }
static napi_value handle(JSValueRef v) {
  return reinterpret_cast<napi_value>(const_cast<OpaqueJSValue *>(v));
}

struct napi_async_work__ {
  napi_async_execute_callback execute;
  napi_async_complete_callback complete;
  void *data;
};

struct napi_env__ {
  JSContextRef ctx;
  JSValueRef exception = nullptr;
  std::vector<JSValueRef> roots;
  std::vector<std::vector<unsigned char>> inputs;
  napi_async_work work = nullptr;
  explicit napi_env__(JSContextRef context) : ctx(context) {}
  ~napi_env__() {
    for (auto v : roots) JSValueUnprotect(ctx, v);
  }
  napi_status save(napi_value *out, JSValueRef value) {
    if (exception) return napi_pending_exception;
    if (!value) return napi_generic_failure;
    JSValueProtect(ctx, value);
    roots.push_back(value);
    if (out) *out = handle(value);
    return napi_ok;
  }
  napi_status status() const {
    return exception ? napi_pending_exception : napi_ok;
  }
  JSValueRef finish(napi_value result, JSValueRef *error) {
    if (work) {
      auto job = work;
      work = nullptr;
      job->execute(this, job->data);
      job->complete(this, napi_ok, job->data);
    }
    if (exception) *error = exception;
    return result ? js(result) : JSValueMakeUndefined(ctx);
  }
};

struct Key {
  JSStringRef value;
  explicit Key(const char *text) : value(JSStringCreateWithUTF8CString(text)) {}
  ~Key() { if (value) JSStringRelease(value); }
};

struct Function {
  napi_callback callback;
  void *data;
  napi_finalize finalize = nullptr;
  void *owned = nullptr;
  void *hint = nullptr;
};

struct napi_callback_info__ {
  JSObjectRef receiver;
  size_t count;
  const JSValueRef *args;
  void *data;
};

static JSValueRef invoke(JSContextRef ctx, JSObjectRef fn, JSObjectRef self,
                         size_t argc, const JSValueRef args[], JSValueRef *error) {
  auto *f = static_cast<Function *>(JSObjectGetPrivate(fn));
  napi_env__ env(ctx);
  napi_callback_info__ info{self, argc, args, f->data};
  return env.finish(f->callback(&env, &info), error);
}

static JSClassRef callback_class() {
  static JSClassRef cls = [] {
    auto def = kJSClassDefinitionEmpty;
    def.callAsFunction = invoke;
    def.finalize = [](JSObjectRef obj) {
      auto *f = static_cast<Function *>(JSObjectGetPrivate(obj));
      if (f->finalize) f->finalize(nullptr, f->owned, f->hint);
      delete f;
    };
    return JSClassCreate(&def);
  }();
  return cls;
}

napi_status napi_create_function(napi_env e, const char *, size_t,
                                 napi_callback cb, void *data, napi_value *out) {
  return e->save(out, JSObjectMake(e->ctx, callback_class(), new Function{cb, data}));
}

napi_status napi_add_finalizer(napi_env e, napi_value v, void *data,
                               napi_finalize cb, void *hint, napi_ref *ref) {
  if (ref || !JSValueIsObjectOfClass(e->ctx, js(v), callback_class()))
    return napi_invalid_arg;
  auto *f = static_cast<Function *>(JSObjectGetPrivate(obj(v)));
  if (f->finalize) return napi_invalid_arg;
  f->finalize = cb;
  f->owned = data;
  f->hint = hint;
  return napi_ok;
}

napi_status napi_get_cb_info(napi_env e, napi_callback_info info, size_t *count,
                             napi_value *args, napi_value *self, void **data) {
  if (self) *self = handle(info->receiver);
  if (data) *data = info->data;
  if (count) {
    if (args) for (size_t i = 0; i < *count; i++)
      args[i] = handle(i < info->count ? info->args[i] : JSValueMakeUndefined(e->ctx));
    *count = info->count;
  }
  return napi_ok;
}

napi_status napi_call_function(napi_env e, napi_value self, napi_value fn,
                               size_t count, const napi_value *args, napi_value *out) {
  if (!JSValueIsObject(e->ctx, js(fn)) || !JSObjectIsFunction(e->ctx, obj(fn)))
    return napi_function_expected;
  std::vector<JSValueRef> values;
  for (size_t i = 0; i < count; i++) values.push_back(js(args[i]));
  auto receiver = JSValueIsObject(e->ctx, js(self)) ? obj(self) : nullptr;
  auto result = JSObjectCallAsFunction(e->ctx, obj(fn), receiver, count,
                                       values.data(), &e->exception);
  return e->save(out, result);
}

napi_status napi_make_callback(napi_env e, napi_async_context, napi_value self,
                               napi_value fn, size_t n, const napi_value *args,
                               napi_value *out) {
  return napi_call_function(e, self, fn, n, args, out);
}

// The Linux binary keeps these destructors of node-addon-api wrappers it never
// constructs. The matching init and open calls are deliberately not exported.
napi_status napi_async_destroy(napi_env, napi_async_context) { return napi_ok; }
napi_status napi_close_callback_scope(napi_env, napi_callback_scope) { return napi_ok; }

// The root set spans the entire native operation, including all nested
// handle scopes and the worker's persistent references.
napi_status napi_open_handle_scope(napi_env e, napi_handle_scope *out) {
  *out = reinterpret_cast<napi_handle_scope>(e);
  return napi_ok;
}
napi_status napi_close_handle_scope(napi_env, napi_handle_scope) { return napi_ok; }
napi_status napi_open_escapable_handle_scope(napi_env e, napi_escapable_handle_scope *out) {
  *out = reinterpret_cast<napi_escapable_handle_scope>(e);
  return napi_ok;
}
napi_status napi_close_escapable_handle_scope(napi_env, napi_escapable_handle_scope) {
  return napi_ok;
}
napi_status napi_escape_handle(napi_env, napi_escapable_handle_scope, napi_value v,
                               napi_value *out) {
  *out = v;
  return napi_ok;
}
napi_status napi_create_reference(napi_env e, napi_value v, uint32_t, napi_ref *out) {
  *out = reinterpret_cast<napi_ref>(v);
  return e->save(nullptr, js(v));
}
napi_status napi_get_reference_value(napi_env, napi_ref ref, napi_value *out) {
  *out = reinterpret_cast<napi_value>(ref);
  return napi_ok;
}
napi_status napi_delete_reference(napi_env, napi_ref) { return napi_ok; }

napi_status napi_create_async_work(napi_env, napi_value, napi_value,
                                   napi_async_execute_callback execute,
                                   napi_async_complete_callback complete,
                                   void *data, napi_async_work *out) {
  *out = new napi_async_work__{execute, complete, data};
  return napi_ok;
}
napi_status napi_queue_async_work(napi_env e, napi_async_work job) {
  if (e->work) return napi_generic_failure;
  e->work = job;
  return napi_ok;
}
napi_status napi_delete_async_work(napi_env, napi_async_work job) {
  delete job;
  return napi_ok;
}

napi_status napi_get_undefined(napi_env e, napi_value *out) {
  return e->save(out, JSValueMakeUndefined(e->ctx));
}
napi_status napi_get_null(napi_env e, napi_value *out) {
  return e->save(out, JSValueMakeNull(e->ctx));
}
napi_status napi_get_boolean(napi_env e, bool b, napi_value *out) {
  return e->save(out, JSValueMakeBoolean(e->ctx, b));
}
napi_status napi_create_double(napi_env e, double d, napi_value *out) {
  return e->save(out, JSValueMakeNumber(e->ctx, d));
}
napi_status napi_typeof(napi_env e, napi_value v, napi_valuetype *out) {
  if (!v) return napi_invalid_arg;
  switch (JSValueGetType(e->ctx, js(v))) {
  case kJSTypeUndefined: *out = napi_undefined; break;
  case kJSTypeNull: *out = napi_null; break;
  case kJSTypeNumber: *out = napi_number; break;
  case kJSTypeString: *out = napi_string; break;
  case kJSTypeBoolean: *out = napi_boolean; break;
  case kJSTypeObject:
    *out = JSObjectIsFunction(e->ctx, obj(v)) ? napi_function : napi_object;
    break;
  default: return napi_invalid_arg;
  }
  return napi_ok;
}
napi_status napi_get_value_bool(napi_env e, napi_value v, bool *out) {
  if (!JSValueIsBoolean(e->ctx, js(v))) return napi_boolean_expected;
  *out = JSValueToBoolean(e->ctx, js(v));
  return napi_ok;
}
napi_status napi_get_value_double(napi_env e, napi_value v, double *out) {
  if (!JSValueIsNumber(e->ctx, js(v))) return napi_number_expected;
  *out = JSValueToNumber(e->ctx, js(v), &e->exception);
  return e->status();
}
napi_status napi_get_value_uint32(napi_env e, napi_value v, uint32_t *out) {
  double n;
  auto status = napi_get_value_double(e, v, &n);
  if (status != napi_ok) return status;
  *out = std::isfinite(n) ? static_cast<uint32_t>(static_cast<int64_t>(
      std::fmod(std::trunc(n), 4294967296.0))) : 0;
  return napi_ok;
}
napi_status napi_get_value_int32(napi_env e, napi_value v, int32_t *out) {
  uint32_t n;
  auto status = napi_get_value_uint32(e, v, &n);
  if (status == napi_ok) *out = static_cast<int32_t>(n);
  return status;
}
napi_status napi_get_value_int64(napi_env e, napi_value v, int64_t *out) {
  double n;
  auto status = napi_get_value_double(e, v, &n);
  if (status != napi_ok) return status;
  *out = !std::isfinite(n) ? 0 : n >= 0x1p63 ? INT64_MAX :
         n <= -0x1p63 ? INT64_MIN : static_cast<int64_t>(n);
  return napi_ok;
}

napi_status napi_create_string_utf8(napi_env e, const char *s, size_t n,
                                    napi_value *out) {
  if (n == NAPI_AUTO_LENGTH) n = std::strlen(s);
  // JSStringCreateWithUTF8CString stops at NUL. Keep embedded separators.
  std::vector<JSChar> units;
  for (size_t i = 0; i < n;) {
    size_t end = i;
    while (end < n && s[end]) end++;
    Key part(std::string(s + i, end - i).c_str());
    if (!part.value) return napi_invalid_arg;
    auto chars = JSStringGetCharactersPtr(part.value);
    if (chars) units.insert(units.end(), chars, chars + JSStringGetLength(part.value));
    if (end < n) units.push_back(0);
    i = end + 1;
  }
  auto text = JSStringCreateWithCharacters(units.data(), units.size());
  auto status = e->save(out, JSValueMakeString(e->ctx, text));
  JSStringRelease(text);
  return status;
}
napi_status napi_create_string_latin1(napi_env e, const char *s, size_t n,
                                      napi_value *out) {
  if (n == NAPI_AUTO_LENGTH) n = std::strlen(s);
  std::vector<JSChar> units(n);
  for (size_t i = 0; i < n; i++) units[i] = static_cast<unsigned char>(s[i]);
  auto text = JSStringCreateWithCharacters(units.data(), n);
  auto status = e->save(out, JSValueMakeString(e->ctx, text));
  JSStringRelease(text);
  return status;
}
napi_status napi_get_value_string_utf8(napi_env e, napi_value v, char *data,
                                       size_t size, size_t *written) {
  if (!JSValueIsString(e->ctx, js(v))) return napi_string_expected;
  auto text = JSValueToStringCopy(e->ctx, js(v), &e->exception);
  if (!text) return napi_pending_exception;
  std::vector<char> buf;
  if (!data) {
    buf.resize(JSStringGetMaximumUTF8CStringSize(text));
    data = buf.data();
    size = buf.size();
  }
  auto len = size ? JSStringGetUTF8CString(text, data, size) : 0;
  JSStringRelease(text);
  if (written) *written = len ? len - 1 : 0;
  return napi_ok;
}

napi_status napi_create_object(napi_env e, napi_value *out) {
  return e->save(out, JSObjectMake(e->ctx, nullptr, nullptr));
}
napi_status napi_get_named_property(napi_env e, napi_value v, const char *name,
                                    napi_value *out) {
  if (!v || !JSValueIsObject(e->ctx, js(v))) return napi_object_expected;
  return e->save(out, JSObjectGetProperty(e->ctx, obj(v), Key(name).value, &e->exception));
}
napi_status napi_set_named_property(napi_env e, napi_value v, const char *name,
                                    napi_value value) {
  if (!v || !JSValueIsObject(e->ctx, js(v))) return napi_object_expected;
  JSObjectSetProperty(e->ctx, obj(v), Key(name).value, js(value),
                      kJSPropertyAttributeNone, &e->exception);
  return e->status();
}
napi_status napi_has_named_property(napi_env e, napi_value v, const char *name,
                                    bool *out) {
  if (!v || !JSValueIsObject(e->ctx, js(v))) return napi_object_expected;
  *out = JSObjectHasProperty(e->ctx, obj(v), Key(name).value);
  return napi_ok;
}
napi_status napi_get_property(napi_env e, napi_value v, napi_value key, napi_value *out) {
  if (!v || !JSValueIsObject(e->ctx, js(v))) return napi_object_expected;
  return e->save(out, JSObjectGetPropertyForKey(e->ctx, obj(v), js(key), &e->exception));
}
napi_status napi_has_property(napi_env e, napi_value v, napi_value key, bool *out) {
  if (!v || !JSValueIsObject(e->ctx, js(v))) return napi_object_expected;
  *out = JSObjectHasPropertyForKey(e->ctx, obj(v), js(key), &e->exception);
  return e->status();
}
napi_status napi_has_own_property(napi_env e, napi_value v, napi_value key, bool *out) {
  napi_value object, has, result, args[] = {v, key};
  if (napi_get_named_property(e, handle(JSContextGetGlobalObject(e->ctx)), "Object", &object) ||
      napi_get_named_property(e, object, "hasOwn", &has) ||
      napi_call_function(e, object, has, 2, args, &result)) return napi_generic_failure;
  return napi_get_value_bool(e, result, out);
}
napi_status napi_define_properties(napi_env e, napi_value v, size_t n,
                                   const napi_property_descriptor *props) {
  for (size_t i = 0; i < n; i++) {
    auto &p = props[i];
    if (!p.value || p.method || p.getter || p.setter) return napi_invalid_arg;
    unsigned flags = 0;
    if (!(p.attributes & napi_enumerable)) flags |= kJSPropertyAttributeDontEnum;
    if (!(p.attributes & napi_configurable)) flags |= kJSPropertyAttributeDontDelete;
    if (!(p.attributes & napi_writable)) flags |= kJSPropertyAttributeReadOnly;
    if (p.utf8name)
      JSObjectSetProperty(e->ctx, obj(v), Key(p.utf8name).value, js(p.value), flags, &e->exception);
    else if (p.name)
      JSObjectSetPropertyForKey(e->ctx, obj(v), js(p.name), js(p.value), flags, &e->exception);
    else return napi_invalid_arg;
    if (e->exception) return napi_pending_exception;
  }
  return napi_ok;
}
napi_status napi_create_array(napi_env e, napi_value *out) {
  return e->save(out, JSObjectMakeArray(e->ctx, 0, nullptr, &e->exception));
}
napi_status napi_create_array_with_length(napi_env e, size_t n, napi_value *out) {
  auto status = napi_create_array(e, out);
  if (status != napi_ok) return status;
  return napi_set_named_property(e, *out, "length", handle(JSValueMakeNumber(e->ctx, n)));
}
napi_status napi_get_array_length(napi_env e, napi_value v, uint32_t *out) {
  if (!JSValueIsArray(e->ctx, js(v))) return napi_array_expected;
  napi_value length;
  auto status = napi_get_named_property(e, v, "length", &length);
  return status == napi_ok ? napi_get_value_uint32(e, length, out) : status;
}
napi_status napi_get_element(napi_env e, napi_value v, uint32_t i, napi_value *out) {
  if (!v || !JSValueIsObject(e->ctx, js(v))) return napi_object_expected;
  return e->save(out, JSObjectGetPropertyAtIndex(e->ctx, obj(v), i, &e->exception));
}
napi_status napi_set_element(napi_env e, napi_value v, uint32_t i, napi_value value) {
  if (!v || !JSValueIsObject(e->ctx, js(v))) return napi_object_expected;
  JSObjectSetPropertyAtIndex(e->ctx, obj(v), i, js(value), &e->exception);
  return e->status();
}
napi_status napi_get_property_names(napi_env e, napi_value v, napi_value *out) {
  if (!v || !JSValueIsObject(e->ctx, js(v))) return napi_object_expected;
  auto names = JSObjectCopyPropertyNames(e->ctx, obj(v));
  auto status = napi_create_array(e, out);
  for (size_t i = 0; i < JSPropertyNameArrayGetCount(names) && status == napi_ok; i++) {
    auto key = JSValueMakeString(e->ctx, JSPropertyNameArrayGetNameAtIndex(names, i));
    status = napi_set_element(e, *out, i, handle(key));
  }
  JSPropertyNameArrayRelease(names);
  return status;
}

// JSC only guarantees a borrowed view pointer until the next API call.
// Keep an owned copy through Execute, taking the view's byte offset into account.
napi_status napi_get_typedarray_info(napi_env e, napi_value v, napi_typedarray_type *type,
                                     size_t *length, void **data, napi_value *buffer,
                                     size_t *offset) {
  auto ctx = e->ctx;
  if (JSValueGetTypedArrayType(ctx, js(v), &e->exception) != kJSTypedArrayTypeUint8Array)
    return napi_invalid_arg;
  auto array = JSObjectGetTypedArrayBuffer(ctx, obj(v), &e->exception);
  if (!array || e->exception) return napi_generic_failure;
  auto off = JSObjectGetTypedArrayByteOffset(ctx, obj(v), &e->exception);
  auto n = JSObjectGetTypedArrayByteLength(ctx, obj(v), &e->exception);
  auto available = JSObjectGetArrayBufferByteLength(ctx, array, &e->exception);
  if (e->exception || off > available || n > available - off) return napi_invalid_arg;
  if (type) *type = napi_uint8_array;
  if (length) *length = n;
  if (offset) *offset = off;
  if (buffer) e->save(buffer, array);
  if (data) {
    auto base = static_cast<uint8_t *>(JSObjectGetArrayBufferBytesPtr(ctx, array, &e->exception));
    if (!base || e->exception) return napi_invalid_arg;
    e->inputs.emplace_back(base + off, base + off + n);
    *data = e->inputs.back().data();
  }
  return napi_ok;
}
napi_status napi_create_external_buffer(napi_env, size_t, void *, napi_finalize,
                                       void *, napi_value *) {
  // Select node-addon-api's NewOrCopy fallback. The addon releases its own memory.
  return napi_no_external_buffers_allowed;
}
napi_status napi_create_buffer_copy(napi_env e, size_t n, const void *input,
                                   void **data, napi_value *out) {
  auto a = JSObjectMakeTypedArray(e->ctx, kJSTypedArrayTypeUint8Array, n, &e->exception);
  if (!a || e->save(out, a) != napi_ok) return napi_generic_failure;
  void *dest = JSObjectGetTypedArrayBytesPtr(e->ctx, a, &e->exception);
  if (!dest || e->exception) return napi_generic_failure;
  std::memcpy(dest, input, n);
  if (data) *data = dest;
  return napi_ok;
}

napi_status napi_create_error(napi_env e, napi_value code, napi_value msg, napi_value *out) {
  auto message = js(msg);
  auto err = JSObjectMakeError(e->ctx, 1, &message, &e->exception);
  auto status = e->save(out, err);
  if (status != napi_ok || !code) return status;
  return napi_set_named_property(e, *out, "code", code);
}
napi_status napi_create_type_error(napi_env e, napi_value code, napi_value msg, napi_value *out) {
  napi_value ctor;
  auto status = napi_get_named_property(e, handle(JSContextGetGlobalObject(e->ctx)), "TypeError", &ctor);
  if (status != napi_ok || !JSValueIsObject(e->ctx, js(ctor)) ||
      !JSObjectIsConstructor(e->ctx, obj(ctor))) return napi_generic_failure;
  auto message = js(msg);
  status = e->save(out, JSObjectCallAsConstructor(e->ctx, obj(ctor), 1, &message, &e->exception));
  if (status != napi_ok || !code) return status;
  return napi_set_named_property(e, *out, "code", code);
}
napi_status napi_throw(napi_env e, napi_value v) {
  e->exception = js(v);
  return napi_ok;
}
napi_status napi_is_exception_pending(napi_env e, bool *out) {
  *out = e->exception != nullptr;
  return napi_ok;
}
napi_status napi_get_and_clear_last_exception(napi_env e, napi_value *out) {
  auto ex = e->exception;
  e->exception = nullptr;
  return e->save(out, ex ? ex : JSValueMakeUndefined(e->ctx));
}
napi_status napi_get_last_error_info(napi_env, const napi_extended_error_info **out) {
  static const napi_extended_error_info info = {
      "Unsupported sharp Node-API operation", nullptr, 0, napi_generic_failure};
  *out = &info;
  return napi_ok;
}
void napi_fatal_error(const char *, size_t, const char *, size_t) {
  std::fputs("Fatal error in the sharp addon\n", stderr);
  std::abort();
}

extern "C" JSValueRef bt_sharp_init(JSContextRef ctx, const char *path, JSValueRef *error) {
  using Init = napi_value (*)(napi_env, napi_value);
  // Two installs in one process each get their own binary. Keep the handles
  // open, and retry a failed path because a watched project can be repaired.
  static std::mutex mutex;
  static std::map<std::string, Init> loaded;
  Init init;
  {
    std::lock_guard<std::mutex> lock(mutex);
    init = loaded[path];
    if (!init) {
      std::string failure = "Invalid sharp binary";
      int mode = RTLD_NOW | RTLD_LOCAL;
#ifdef RTLD_DEEPBIND
      // JavaScriptCoreGTK brings the system GLib into this process. Bind libvips
      // to the GLib in its own binary, so the two type systems never mix.
      mode |= RTLD_DEEPBIND;
#endif
      if (auto library = dlopen(path, mode))
        init = reinterpret_cast<Init>(dlsym(library, "napi_register_module_v1"));
      if (!init) {
        if (auto reason = dlerror()) failure = reason;
        auto msg = JSValueMakeString(ctx, Key(failure.c_str()).value);
        *error = JSObjectMakeError(ctx, 1, &msg, nullptr);
        return JSValueMakeUndefined(ctx);
      }
      loaded[path] = init;
    }
  }
  napi_env__ env(ctx);
  napi_value exports;
  napi_create_object(&env, &exports);
  return env.finish(init(&env, exports), error);
}
