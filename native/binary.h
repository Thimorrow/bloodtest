// Binary standard-library operations run on a worker outside JSC's stack.
// Copy inputs once before handing them off. The output becomes a Uint8Array
// whose backing storage is released by JavaScriptCore, just like fs reads.
#define BINARY_LIMIT (512 << 20) // maxBinaryBytes in compiler/binary.go
typedef struct {
  const char *name;
  void *data;
  size_t len;
  int option;
  void *result;
  size_t size;
  char *failure;
} ByteJob;

static void binary_worker(void *arg) {
  ByteJob *job = arg;
  job->result = bt_binary((char *)job->name, job->data, job->len, job->option,
                          &job->size, &job->failure);
}

static JSValueRef binary_call(JSContextRef ctx, JSObjectRef fn, JSObjectRef self,
                              size_t argc, const JSValueRef args[], JSValueRef *error) {
  if (argc != 3 || !JSValueIsString(ctx, args[0]) || !JSValueIsNumber(ctx, args[2]))
    return JSValueMakeUndefined(ctx);
  double option = JSValueToNumber(ctx, args[2], error);
  if (!(option >= -2 && option <= BINARY_LIMIT) || option != (int)option)
    return JSValueMakeUndefined(ctx);
  ByteJob job = {.option = (int)option};
  if (!JSValueIsNull(ctx, args[1])) {
    if (JSValueGetTypedArrayType(ctx, args[1], error) != kJSTypedArrayTypeUint8Array)
      return JSValueMakeUndefined(ctx);
    JSObjectRef view = (JSObjectRef)args[1];
    JSObjectRef buffer = JSObjectGetTypedArrayBuffer(ctx, view, error);
    if (!buffer || *error) return JSValueMakeUndefined(ctx);
    size_t off = JSObjectGetTypedArrayByteOffset(ctx, view, error);
    if (*error) return JSValueMakeUndefined(ctx);
    job.len = JSObjectGetTypedArrayByteLength(ctx, view, error);
    if (*error) return JSValueMakeUndefined(ctx);
    size_t size = JSObjectGetArrayBufferByteLength(ctx, buffer, error);
    if (*error) return JSValueMakeUndefined(ctx);
    if (off > size || job.len > size - off || job.len > BINARY_LIMIT)
      job.failure = strdup("Invalid or oversized binary input (512 MiB limit)");
    else if (job.len) {
      const uint8_t *base = JSObjectGetArrayBufferBytesPtr(ctx, buffer, error);
      if (*error) return JSValueMakeUndefined(ctx);
      if (!base || !(job.data = malloc(job.len)))
        job.failure = strdup("Cannot copy binary input");
      else
        memcpy(job.data, base + off, job.len);
    }
  }
  if (!job.failure) {
    char *name = argument(ctx, args[0]);
    if (name) {
      job.name = name;
      on_go_thread(binary_worker, &job);
      free(name);
    }
  }
  free(job.data);
  if (job.failure || !job.result) {
    JSValueRef reason = text_value(ctx, job.failure ? job.failure : "Invalid binary operation");
    free(job.failure);
    free(job.result);
    *error = JSObjectMakeError(ctx, 1, &reason, NULL);
    return JSValueMakeUndefined(ctx);
  }
  return JSObjectMakeTypedArrayWithBytesNoCopy(ctx, kJSTypedArrayTypeUint8Array,
      job.result, job.size, release_bytes, NULL, error);
}
