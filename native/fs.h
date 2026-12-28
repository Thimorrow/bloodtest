// Read-only POSIX operations for the JavaScriptCore fs adapter. Never accept
// open flags or descriptors from JavaScript, even for the promise API.
#include <dirent.h>

static const char *fs_code(int number) {
  switch (number) {
  case ENOENT: return "ENOENT";
  case ENOTDIR: return "ENOTDIR";
  case EISDIR: return "EISDIR";
  case EACCES: return "EACCES";
  case EPERM: return "EPERM";
  case ELOOP: return "ELOOP";
  case ENAMETOOLONG: return "ENAMETOOLONG";
  case EINVAL: return "EINVAL";
  case EILSEQ: return "EILSEQ";
  case EFBIG: return "EFBIG";
  case EMFILE: return "EMFILE";
  case ENFILE: return "ENFILE";
  case ENOMEM: return "ENOMEM";
  case ENOTSUP: return "ENOTSUP";
  case EROFS: return "EROFS";
  case ENXIO: return "ENXIO";
  default: return "EIO";
  }
}

static JSValueRef fs_failure(JSContextRef ctx, JSValueRef *error, int number,
                             const char *call) {
  JSValueRef fields[] = {text_value(ctx, fs_code(number)),
                         JSValueMakeNumber(ctx, -number), text_value(ctx, call)};
  *error = JSObjectMakeArray(ctx, 3, fields, NULL);
  return JSValueMakeUndefined(ctx);
}

static void release_bytes(void *bytes, void *unused) { free(bytes); }

static JSValueRef fs_read(JSContextRef ctx, const char *path, JSValueRef *error) {
  int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK | O_NOCTTY);
  if (fd < 0)
    return fs_failure(ctx, error, errno, "open");
  struct stat info;
  int failure = 0;
  if (fstat(fd, &info))
    failure = errno;
  else if (!S_ISREG(info.st_mode))
    failure = S_ISDIR(info.st_mode) ? EISDIR : ENOTSUP;
  else if (info.st_size < 0 || info.st_size > (256 << 20))
    failure = EFBIG;
  if (failure) {
    close(fd);
    return fs_failure(ctx, error, failure, "read");
  }
  size_t length = (size_t)info.st_size;
  char *data = malloc(length ? length : 1);
  if (!data) {
    close(fd);
    return fs_failure(ctx, error, ENOMEM, "read");
  }
  for (size_t i = 0; i < length;) {
    ssize_t n = read(fd, data + i, length - i);
    if (n < 0 && errno == EINTR)
      continue;
    if (n <= 0) {
      failure = n ? errno : EIO;
      free(data);
      close(fd);
      return fs_failure(ctx, error, failure, "read");
    }
    i += (size_t)n;
  }
  close(fd);
  return JSObjectMakeTypedArrayWithBytesNoCopy(ctx, kJSTypedArrayTypeUint8Array,
      data, length, release_bytes, NULL, error);
}

static JSValueRef fs_name(JSContextRef ctx, const char *name, JSValueRef *error,
                          const char *call) {
  JSStringRef string = JSStringCreateWithUTF8CString(name);
  // JSC can return an empty string on malformed UTF-8. A directory entry
  // must never turn into an empty path component during glob traversal.
  if (!string || !JSStringGetLength(string)) {
    if (string)
      JSStringRelease(string);
    return fs_failure(ctx, error, EILSEQ, call);
  }
  JSValueRef result = JSValueMakeString(ctx, string);
  JSStringRelease(string);
  return result;
}

static JSValueRef fs_readdir(JSContextRef ctx, const char *path, JSValueRef *error) {
  DIR *dir = opendir(path);
  if (!dir)
    return fs_failure(ctx, error, errno, "scandir");
  JSObjectRef entries = JSObjectMakeArray(ctx, 0, NULL, error);
  unsigned index = 0;
  while (!*error) {
    errno = 0;
    struct dirent *entry = readdir(dir);
    if (!entry) {
      if (errno)
        fs_failure(ctx, error, errno, "scandir");
      break;
    }
    if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, ".."))
      continue;
    // Some filesystems omit d_type. Dirent describes the link itself.
    mode_t mode = DTTOIF(entry->d_type);
    if (entry->d_type == DT_UNKNOWN) {
      struct stat st;
      if (fstatat(dirfd(dir), entry->d_name, &st, AT_SYMLINK_NOFOLLOW)) {
        fs_failure(ctx, error, errno, "scandir");
        break;
      }
      mode = st.st_mode & S_IFMT;
    }
    JSValueRef pair[] = {fs_name(ctx, entry->d_name, error, "scandir"),
                         JSValueMakeNumber(ctx, mode)};
    if (*error)
      break;
    JSObjectRef item = JSObjectMakeArray(ctx, 2, pair, error);
    if (item)
      JSObjectSetPropertyAtIndex(ctx, entries, index++, item, error);
  }
  closedir(dir);
  return entries;
}

static double fs_ms(struct timespec t) {
  return t.tv_sec * 1000.0 + t.tv_nsec / 1000000.0;
}

static JSValueRef fs_stat(JSContextRef ctx, const char *path, bool follow,
                          JSValueRef *error) {
  struct stat st;
  if (follow ? stat(path, &st) : lstat(path, &st))
    return fs_failure(ctx, error, errno, follow ? "stat" : "lstat");
#ifdef __APPLE__
  struct timespec at = st.st_atimespec, mt = st.st_mtimespec, ct = st.st_ctimespec;
#else
  struct timespec at = st.st_atim, mt = st.st_mtim, ct = st.st_ctim;
#endif
  JSValueRef fields[] = {
      JSValueMakeNumber(ctx, st.st_mode), JSValueMakeNumber(ctx, st.st_size),
      JSValueMakeNumber(ctx, fs_ms(at)), JSValueMakeNumber(ctx, fs_ms(mt)),
      JSValueMakeNumber(ctx, fs_ms(ct)), JSValueMakeNumber(ctx, st.st_dev),
      JSValueMakeNumber(ctx, st.st_ino), JSValueMakeNumber(ctx, st.st_nlink),
      JSValueMakeNumber(ctx, st.st_uid), JSValueMakeNumber(ctx, st.st_gid)};
  return JSObjectMakeArray(ctx, sizeof fields / sizeof *fields, fields, error);
}

static JSValueRef fs_call(JSContextRef ctx, JSObjectRef fn, JSObjectRef self,
                          size_t argc, const JSValueRef args[], JSValueRef *error) {
  if (!argc) {
    char *cwd = getcwd(NULL, 0);
    if (!cwd)
      return JSValueMakeUndefined(ctx);
    JSValueRef result = text_value(ctx, cwd);
    free(cwd);
    return result;
  }
  char *op = argument(ctx, args[0]);
  char *path = argc > 1 ? argument(ctx, args[1]) : NULL;
  JSValueRef result = JSValueMakeUndefined(ctx);
  if (!op || !path)
    fs_failure(ctx, error, EINVAL, "fs");
  else if (!strcmp(op, "readFile"))
    result = fs_read(ctx, path, error);
  else if (!strcmp(op, "readdir"))
    result = fs_readdir(ctx, path, error);
  else if (!strcmp(op, "stat"))
    result = fs_stat(ctx, path, true, error);
  else if (!strcmp(op, "lstat"))
    result = fs_stat(ctx, path, false, error);
  else if (!strcmp(op, "readlink")) {
    char target[4096];
    ssize_t n = readlink(path, target, sizeof target - 1);
    if (n < 0)
      fs_failure(ctx, error, errno, "readlink");
    else {
      target[n] = 0;
      result = fs_name(ctx, target, error, "readlink");
    }
  }
  else if (!strcmp(op, "realpath")) {
    char *resolved = realpath(path, NULL);
    if (!resolved)
      fs_failure(ctx, error, errno, "realpath");
    else {
      result = fs_name(ctx, resolved, error, "realpath");
      free(resolved);
    }
  } else if (!strcmp(op, "access") && argc == 3 && JSValueIsNumber(ctx, args[2])) {
    double mode = JSValueToNumber(ctx, args[2], error);
    if (!(mode >= 0 && mode <= (R_OK | W_OK | X_OK)))
      fs_failure(ctx, error, EINVAL, "access");
    else if (access(path, (int)mode))
      fs_failure(ctx, error, errno, "access");
  } else
    fs_failure(ctx, error, ENOTSUP, "fs");
  free(path);
  free(op);
  return result;
}
