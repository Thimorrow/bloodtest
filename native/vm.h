// Real global contexts for node:vm. A new context joins the file's VM, so its
// values cross over without copying while keeping their own constructors.
// JSC exports this SPI on macOS and in JavaScriptCoreGTK 4.1. Unlike
// JSObjectSetPrivate, the collector traces the value.
extern bool JSObjectSetPrivateProperty(JSContextRef, JSObjectRef, JSStringRef,
                                       JSValueRef);
extern JSValueRef JSObjectGetPrivateProperty(JSContextRef, JSObjectRef,
                                             JSStringRef);

static pthread_once_t realm_once = PTHREAD_ONCE_INIT;
static JSClassRef realm_class;
static JSStringRef s_sandbox, s_global, s_seal, s_gc, s_fixed[3];

// The three immutable globals always belong to the realm. The lookup is empty
// until realm_call attaches the sandbox, and outside a run.
static JSObjectRef realm_sandbox(JSContextRef ctx, JSObjectRef global,
                                 JSStringRef name) {
  if (!running_file)
    return NULL;
  for (size_t i = 0; name && i < 3; i++)
    if (JSStringIsEqual(name, s_fixed[i]))
      return NULL;
  JSValueRef value = JSObjectGetPrivateProperty(ctx, global, s_sandbox);
  return value && JSValueIsObject(ctx, value) ? (JSObjectRef)value : NULL;
}

static bool realm_has(JSContextRef ctx, JSObjectRef global, JSStringRef name) {
  JSObjectRef sandbox = realm_sandbox(ctx, global, name);
  return sandbox && JSObjectHasProperty(running_file->ctx, sandbox, name);
}

static JSValueRef realm_get(JSContextRef ctx, JSObjectRef global,
                            JSStringRef name, JSValueRef *error) {
  JSObjectRef sandbox = realm_sandbox(ctx, global, name);
  if (!sandbox || !JSObjectHasProperty(running_file->ctx, sandbox, name))
    return NULL;
  JSValueRef value = JSObjectGetProperty(running_file->ctx, sandbox, name, error);
  // A window names itself. Inside, that is the global object, as in Node.
  if (value && JSValueIsStrictEqual(ctx, value, sandbox)) {
    JSValueRef own = JSObjectGetPrivateProperty(ctx, global, s_global);
    return own ? own : value;
  }
  return value;
}

static bool realm_set(JSContextRef ctx, JSObjectRef global, JSStringRef name,
                      JSValueRef value, JSValueRef *error) {
  JSObjectRef sandbox = realm_sandbox(ctx, global, name);
  if (!sandbox)
    return false;
  JSObjectSetProperty(running_file->ctx, sandbox, name, value,
                      kJSPropertyAttributeNone, error);
  return true;
}

static bool realm_delete(JSContextRef ctx, JSObjectRef global, JSStringRef name,
                         JSValueRef *error) {
  JSObjectRef sandbox = realm_sandbox(ctx, global, name);
  return sandbox && JSObjectHasProperty(running_file->ctx, sandbox, name) &&
         JSObjectDeleteProperty(running_file->ctx, sandbox, name, error);
}

static void realm_names(JSContextRef ctx, JSObjectRef global,
                        JSPropertyNameAccumulatorRef names) {
  JSObjectRef sandbox = realm_sandbox(ctx, global, NULL);
  if (!sandbox)
    return;
  JSPropertyNameArrayRef keys = JSObjectCopyPropertyNames(running_file->ctx, sandbox);
  for (size_t i = 0; i < JSPropertyNameArrayGetCount(keys); i++)
    JSPropertyNameAccumulatorAddName(names, JSPropertyNameArrayGetNameAtIndex(keys, i));
  JSPropertyNameArrayRelease(keys);
}

static void init_realms(void) {
  JSClassDefinition definition = kJSClassDefinitionEmpty;
  definition.className = "Object";
  definition.hasProperty = realm_has;
  definition.getProperty = realm_get;
  definition.setProperty = realm_set;
  definition.deleteProperty = realm_delete;
  definition.getPropertyNames = realm_names;
  realm_class = JSClassCreate(&definition);
  s_sandbox = JSStringCreateWithUTF8CString("bloodtest.vm.sandbox");
  s_global = JSStringCreateWithUTF8CString("bloodtest.vm.global");
  s_gc = JSStringCreateWithUTF8CString("gc");
  s_seal = JSStringCreateWithUTF8CString("Object.preventExtensions(globalThis)");
  const char *fixed[] = {"undefined", "NaN", "Infinity"};
  for (size_t i = 0; i < 3; i++)
    s_fixed[i] = JSStringCreateWithUTF8CString(fixed[i]);
}

// Rejections are reported to the realm that created the promise. Forward them
// so a foreign promise cannot fail unnoticed.
static JSValueRef realm_rejection(JSContextRef ctx, JSObjectRef fn,
                                  JSObjectRef self, size_t argc,
                                  const JSValueRef args[], JSValueRef *error) {
  if (!running_file) {
    rejected = 1;
    return JSValueMakeUndefined(ctx);
  }
  return unhandled(running_file->ctx, fn, self, argc, args, error);
}

// ctx is the context of the realm this function was created in.
static JSValueRef realm_evaluate(JSContextRef ctx, JSObjectRef fn,
                                 JSObjectRef self, size_t argc,
                                 const JSValueRef args[], JSValueRef *error) {
  if (argc < 2 || argc > 4 || !JSValueIsString(ctx, args[0]) ||
      !JSValueIsString(ctx, args[1]))
    return JSValueMakeUndefined(ctx);
  int start_line = 1;
  if (argc >= 3 && JSValueIsNumber(ctx, args[2])) {
    double line = JSValueToNumber(ctx, args[2], error);
    if (*error)
      return JSValueMakeUndefined(ctx);
    start_line = (int)line;
  }
  JSStringRef code = JSValueToStringCopy(ctx, args[0], error);
  if (!code)
    return JSValueMakeUndefined(ctx);
  JSStringRef url = JSValueToStringCopy(ctx, args[1], error);
  if (!url) {
    JSStringRelease(code);
    return JSValueMakeUndefined(ctx);
  }
  // A fourth argument only checks the syntax, for new vm.Script().
  JSValueRef value = NULL;
  if (argc == 4)
    JSCheckScriptSyntax(ctx, code, url, start_line, error);
  else
    value = JSEvaluateScript(ctx, code, NULL, url, start_line, error);
  JSStringRelease(url);
  JSStringRelease(code);
  return value ? value : JSValueMakeUndefined(ctx);
}

// Returns the evaluator of a new realm whose global forwards to args[0], or
// [global, evaluate] when called with no object (vm.constants.DONT_CONTEXTIFY).
static JSValueRef realm_call(JSContextRef ctx, JSObjectRef fn, JSObjectRef self,
                             size_t argc, const JSValueRef args[],
                             JSValueRef *error) {
  pthread_once(&realm_once, init_realms);
  // The file's own global needs no new realm: this is runInThisContext.
  if (argc == 1 && JSValueIsStrictEqual(ctx, args[0], JSContextGetGlobalObject(ctx)))
    return JSObjectMakeFunctionWithCallback(ctx, NULL, realm_evaluate);
  // A second argument becomes the realm's hidden gc(), like --expose-gc.
  JSValueRef collector = argc >= 2 && JSValueIsObject(ctx, args[1]) ? args[1] : NULL;
  if (argc == 0 || JSValueIsUndefined(ctx, args[0])) {
    JSGlobalContextRef realm =
        JSGlobalContextCreateInGroup(JSContextGetGroup(ctx), NULL);
    JSObjectRef global = JSContextGetGlobalObject(realm);
    JSGlobalContextSetUnhandledRejectionCallback(
        realm, JSObjectMakeFunctionWithCallback(realm, NULL, realm_rejection), error);
    if (collector && !*error)
      JSObjectSetProperty(realm, global, s_gc, collector, kJSPropertyAttributeDontEnum, error);
    JSValueRef out = JSValueMakeUndefined(ctx);
    if (!*error) {
      JSValueRef pair[2] = {
          global,
          JSObjectMakeFunctionWithCallback(realm, NULL, realm_evaluate),
      };
      out = JSObjectMakeArray(ctx, 2, pair, error);
    }
    JSGlobalContextRelease(realm);
    return out;
  }
  if (argc > 3 || !JSValueIsObject(ctx, args[0]))
    return JSValueMakeUndefined(ctx);
  JSGlobalContextRef realm =
      JSGlobalContextCreateInGroup(JSContextGetGroup(ctx), realm_class);
  JSObjectRef global = JSContextGetGlobalObject(realm);
  // JSC keeps var and function bindings outside the class callbacks, where the
  // sandbox cannot see them. A sealed global rejects them before any code runs.
  // Plain assignments still reach realm_set.
  if (collector)
    JSObjectSetProperty(realm, global, s_gc, collector, kJSPropertyAttributeDontEnum, error);
  if (!*error)
    JSEvaluateScript(realm, s_seal, NULL, NULL, 1, error);
  if (!*error)
    JSGlobalContextSetUnhandledRejectionCallback(
        realm, JSObjectMakeFunctionWithCallback(realm, NULL, realm_rejection), error);
  JSValueRef evaluate = NULL;
  // A true third argument leaves the sandbox's own references alone.
  bool frame = argc == 3 && JSValueToBoolean(ctx, args[2]);
  if (!*error && JSObjectSetPrivateProperty(realm, global, s_sandbox, args[0]) &&
      (frame || JSObjectSetPrivateProperty(realm, global, s_global, global)))
    evaluate = JSObjectMakeFunctionWithCallback(realm, NULL, realm_evaluate);
  // The evaluator and every value from the realm keep its global alive.
  JSGlobalContextRelease(realm);
  return evaluate ? evaluate : JSValueMakeUndefined(ctx);
}
