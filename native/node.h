// The only host calls exposed to native Node adapters. Tests are trusted code.
// File access is read-only. Keep callbacks independent of the module resolver.
#include <errno.h>
#include <fcntl.h>
#include <arpa/inet.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#ifdef __GLIBC__
#include <gnu/libc-version.h>
#endif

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

// Only numeric address parsing, never DNS resolution or socket creation.
static JSValueRef system_call(JSContextRef ctx, JSObjectRef fn, JSObjectRef self,
                              size_t argc, const JSValueRef args[], JSValueRef *error) {
  if (!argc) {
    struct utsname host = {0};
    if (uname(&host)) return JSValueMakeUndefined(ctx);
    const char *temp = getenv("TMPDIR");
    if (!temp || !*temp) temp = getenv("TMP");
    if (!temp || !*temp) temp = getenv("TEMP");
#ifdef __GLIBC__
    JSValueRef libc = text_value(ctx, gnu_get_libc_version());
#else
    JSValueRef libc = JSValueMakeUndefined(ctx);
#endif
    JSValueRef data[] = {
        text_value(ctx, host.sysname), text_value(ctx, host.machine),
        text_value(ctx, host.release), text_value(ctx, temp && *temp ? temp : "/tmp"),
        JSValueMakeNumber(ctx, sysconf(_SC_NPROCESSORS_ONLN)), libc};
    return JSObjectMakeArray(ctx, sizeof data / sizeof *data, data, error);
  }
  char *input = argument(ctx, args[0]);
  if (!input) return JSValueMakeNull(ctx);
  unsigned char bytes[16];
  int family = strchr(input, ':') ? AF_INET6 : AF_INET;
  int parsed = inet_pton(family, input, bytes);
  free(input);
  if (parsed != 1) return JSValueMakeNull(ctx);
  char canonical[INET6_ADDRSTRLEN], hex[33];
  if (!inet_ntop(family, bytes, canonical, sizeof canonical))
    return JSValueMakeNull(ctx);
  int n = family == AF_INET6 ? 16 : 4;
  for (int i = 0; i < n; i++) {
    hex[2*i] = "0123456789abcdef"[bytes[i] >> 4];
    hex[2*i+1] = "0123456789abcdef"[bytes[i] & 15];
  }
  hex[2*n] = 0;
  JSValueRef pair[] = {text_value(ctx, canonical), text_value(ctx, hex)};
  return JSObjectMakeArray(ctx, 2, pair, error);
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
