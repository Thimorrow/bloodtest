// The only host calls exposed to native Node adapters. Tests are trusted code.
// File access is read-only. Keep callbacks independent of the module resolver.
#include <errno.h>
#include <fcntl.h>
#include <sys/stat.h>

static char *argument(JSContextRef ctx, JSValueRef value) {
  if (!JSValueIsString(ctx, value))
    return NULL;
  JSStringRef string = JSValueToStringCopy(ctx, value, NULL);
  if (!string)
    return NULL;
  size_t cap = JSStringGetMaximumUTF8CStringSize(string);
  char *data = malloc(cap);
  if (!data)
    abort();
  size_t n = JSStringGetUTF8CString(string, data, cap);
  JSStringRelease(string);
  if (n == 0 || strlen(data) != n - 1) {
    free(data);
    return NULL;
  }
  return data;
}

static JSValueRef text_value(JSContextRef ctx, const char *text) {
  JSStringRef string = JSStringCreateWithUTF8CString(text);
  JSValueRef value = JSValueMakeString(ctx, string);
  JSStringRelease(string);
  return value;
}

// Do not enter Go on a thread whose stack is scanned by JavaScriptCore.
// All arguments and results are ordinary C allocations on this boundary.
typedef struct {
  char *left, *right, *failure, *digest;
  int compare, equal;
} CryptoCall;

static void crypto_worker(void *arg) {
  CryptoCall *call = arg;
  if (call->compare)
    call->equal = bt_timing_safe(call->left, call->right, &call->failure);
  else
    call->digest = bt_hmac_sha256(call->left, call->right, &call->failure);
}

static JSValueRef crypto_call(JSContextRef ctx, JSObjectRef fn, JSObjectRef self,
                              size_t argc, const JSValueRef args[], JSValueRef *error) {
  if (argc != 3 || !JSValueIsBoolean(ctx, args[0]))
    return JSValueMakeUndefined(ctx);
  CryptoCall call = {.compare = JSValueToBoolean(ctx, args[0]),
                     .left = argument(ctx, args[1]),
                     .right = argument(ctx, args[2])};
  if (call.left && call.right)
    on_vm_thread(crypto_worker, &call);
  else
    call.failure = strdup("Invalid binary data");
  free(call.left);
  free(call.right);
  if (call.failure) {
    JSValueRef reason = text_value(ctx, call.failure);
    free(call.failure);
    *error = JSObjectMakeError(ctx, 1, &reason, NULL);
    return JSValueMakeUndefined(ctx);
  }
  if (call.compare)
    return JSValueMakeBoolean(ctx, call.equal);
  JSValueRef digest = text_value(ctx, call.digest);
  free(call.digest);
  return digest;
}
