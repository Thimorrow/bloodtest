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

static void release_bytes(void *bytes, void *unused) { free(bytes); }

static JSValueRef read_file(JSContextRef ctx, JSObjectRef fn, JSObjectRef self,
                            size_t argc, const JSValueRef args[], JSValueRef *error) {
  if (!argc) {
    char *cwd = getcwd(NULL, 0);
    if (!cwd)
      return JSValueMakeUndefined(ctx);
    JSValueRef result = text_value(ctx, cwd);
    free(cwd);
    return result;
  }
  char *path = argument(ctx, args[0]);
  if (!path)
    return text_value(ctx, "EINVAL");
  if (argc == 2) {
    bool exists = access(path, F_OK) == 0;
    free(path);
    return JSValueMakeBoolean(ctx, exists);
  }
  int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
  int failure = errno;
  free(path);
  if (fd < 0) {
    switch (failure) {
    case ENOENT: return text_value(ctx, "ENOENT");
    case ENOTDIR: return text_value(ctx, "ENOTDIR");
    case EACCES: return text_value(ctx, "EACCES");
    default: return text_value(ctx, "EIO");
    }
  }
  struct stat info;
  if (fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_size < 0 ||
      info.st_size > (256 << 20)) {
    close(fd);
    return text_value(ctx, "Only regular files up to 256 MiB are supported");
  }
  size_t length = (size_t)info.st_size;
  char *data = malloc(length ? length : 1);
  if (!data)
    abort();
  for (size_t i = 0; i < length;) {
    ssize_t n = read(fd, data + i, length - i);
    if (n < 0 && errno == EINTR)
      continue;
    if (n <= 0) {
      free(data);
      close(fd);
      return text_value(ctx, "EIO");
    }
    i += (size_t)n;
  }
  close(fd);
  return JSObjectMakeTypedArrayWithBytesNoCopy(ctx, kJSTypedArrayTypeUint8Array,
      data, length, release_bytes, NULL, error);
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
