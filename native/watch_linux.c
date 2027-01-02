#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/inotify.h>
#include <time.h>
#include <unistd.h>

// One queue lives as long as the watcher, so edits made while a batch runs stay
// queued with their paths. Blood compares metadata after each new subscription.
typedef struct {
  char *path; // Empty slots have none.
  size_t len;
  uint64_t hash;
  uint64_t generation;
  int wd; // Negative until (re)subscribed. Aliases of one inode share it.
  bool dirty;
} WatchEntry;

typedef struct {
  int queue;
  uint64_t generation;
  size_t count, cap;
  WatchEntry *slots;
} Watch;

static uint64_t hash_path(const char *path, size_t len) {
  uint64_t h = 14695981039346656037ULL;
  for (size_t i = 0; i < len; i++) {
    h ^= (unsigned char)path[i];
    h *= 1099511628211ULL;
  }
  return h;
}

static WatchEntry *find(Watch *w, const char *path, size_t len, uint64_t hash) {
  size_t i = (size_t)hash & (w->cap - 1);
  for (;; i = (i + 1) & (w->cap - 1)) {
    WatchEntry *e = &w->slots[i];
    if (!e->path ||
        (e->hash == hash && e->len == len && !memcmp(e->path, path, len)))
      return e;
  }
}

// Rehash the entries of the current generation, or all of them to grow.
static void rebuild(Watch *w, size_t cap, bool all) {
  WatchEntry *old = w->slots;
  size_t n = w->cap;
  w->slots = calloc(cap, sizeof *w->slots);
  if (!w->slots)
    abort();
  w->cap = cap;
  w->count = 0;
  for (size_t i = 0; i < n; i++) {
    if (!old[i].path)
      continue;
    if (all || old[i].generation == w->generation) {
      *find(w, old[i].path, old[i].len, old[i].hash) = old[i];
      w->count++;
    } else
      free(old[i].path);
  }
  free(old);
}

uintptr_t bt_watch(void) {
  Watch *w = calloc(1, sizeof *w);
  if (!w)
    abort();
  w->queue = inotify_init1(IN_CLOEXEC | IN_NONBLOCK);
  rebuild(w, 256, true);
  return (uintptr_t)w;
}

// Paths that are not added again before the sweep lose their subscription.
void bt_watch_begin(Watch *w) { w->generation++; }

static bool subscribed(Watch *w, int wd, bool current) {
  for (size_t i = 0; i < w->cap; i++)
    if (w->slots[i].path && w->slots[i].wd == wd &&
        (!current || w->slots[i].generation == w->generation))
      return true;
  return false;
}

void bt_watch_sweep(Watch *w) {
  for (size_t i = 0; i < w->cap; i++) {
    WatchEntry *e = &w->slots[i];
    if (e->path && e->wd >= 0 && e->generation != w->generation &&
        !subscribed(w, e->wd, true)) {
      inotify_rm_watch(w->queue, e->wd);
      e->wd = -1;
    }
  }
  rebuild(w, w->cap, false);
}

// Returns one for a new subscription. Earlier edits did not wake this queue.
int32_t bt_add(Watch *w, const char *path, size_t len) {
  if (w->queue < 0)
    return 0;
  uint64_t hash = hash_path(path, len);
  WatchEntry *e = find(w, path, len, hash);
  if (!e->path) {
    if ((w->count + 1) * 2 > w->cap) {
      rebuild(w, w->cap * 2, true);
      e = find(w, path, len, hash);
    }
    char *name = strndup(path, len);
    if (!name)
      abort();
    *e = (WatchEntry){.path = name, .len = len, .hash = hash, .wd = -1};
    w->count++;
  }
  e->generation = w->generation;
  if (e->wd >= 0)
    return 0;
  // A failed subscription, such as a reached watch limit, is covered by the
  // periodic rescan.
  e->wd = inotify_add_watch(w->queue, e->path,
                            IN_MODIFY | IN_ATTRIB | IN_MOVE_SELF | IN_DELETE_SELF);
  return e->wd >= 0;
}

static bool known_child(Watch *w, const WatchEntry *dir, const char *name) {
  size_t n = strlen(name), len = dir->len + 1 + n;
  char *path = malloc(len + 1);
  if (!path)
    abort();
  memcpy(path, dir->path, dir->len);
  path[dir->len] = '/';
  memcpy(path + dir->len + 1, name, n + 1);
  WatchEntry *e = find(w, path, len, hash_path(path, len));
  free(path);
  return e->path && e->wd >= 0;
}

static void handle_event(Watch *w, const struct inotify_event *event) {
  // The old inode can outlive a path replaced by a rename, for example in an
  // editor. Subscribe again after anything but a plain write.
  bool replaced = !event->len && !(event->mask & IN_MODIFY);
  bool found = false;
  for (size_t i = 0; i < w->cap; i++) {
    WatchEntry *e = &w->slots[i];
    if (!e->path || e->wd != event->wd)
      continue;
    // A write to a watched file also wakes its watched directory.
    if (event->len && known_child(w, e, event->name))
      continue;
    e->dirty = found = true;
    if (replaced)
      e->wd = -1;
  }
  if (found && replaced && !(event->mask & IN_IGNORED))
    inotify_rm_watch(w->queue, event->wd);
}

// Reads all queued events. Returns false if the kernel dropped some.
static bool drain(Watch *w) {
  bool complete = true;
  _Alignas(struct inotify_event) char buffer[16384];
  ssize_t size;
  while ((size = read(w->queue, buffer, sizeof buffer)) > 0)
    for (char *at = buffer; at < buffer + size;) {
      const struct inotify_event *event = (const void *)at;
      at += sizeof *event + event->len;
      if (event->mask & IN_Q_OVERFLOW)
        complete = false;
      else
        handle_event(w, event);
    }
  return complete;
}

static int64_t elapsed_ms(const struct timespec *start) {
  struct timespec now;
  clock_gettime(CLOCK_MONOTONIC, &now);
  return (now.tv_sec - start->tv_sec) * 1000 +
         (now.tv_nsec - start->tv_nsec) / 1000000;
}

// Saving several files takes a moment. Run them together once no event has
// arrived for a millisecond, but do not wait for a constant stream.
enum { BURST_MS = 10 };

// Returns the size of the NUL-terminated paths for bt_watch_dirty, zero after
// a timeout, or -1 if events were lost. Both of the latter need a full scan.
int64_t bt_wait(Watch *w, uint32_t ms) {
  struct timespec start, burst;
  clock_gettime(CLOCK_MONOTONIC, &start);
  for (int64_t left = ms; left >= 0; left = ms - elapsed_ms(&start)) {
    struct pollfd ready = {.fd = w->queue, .events = POLLIN};
    int n = w->queue < 0 ? -1 : poll(&ready, 1, (int)left);
    if (n < 0) {
      struct timespec pause = {left / 1000, (left % 1000) * 1000000L};
      nanosleep(&pause, NULL);
    }
    if (n <= 0)
      return 0;
    bool complete = true;
    clock_gettime(CLOCK_MONOTONIC, &burst);
    do
      complete &= drain(w);
    while (elapsed_ms(&burst) < BURST_MS && poll(&ready, 1, 1) > 0);
    int64_t total = 0;
    for (size_t i = 0; i < w->cap; i++) {
      WatchEntry *e = &w->slots[i];
      e->dirty &= complete;
      if (e->path && e->dirty)
        total += (int64_t)e->len + 1;
    }
    if (!complete)
      return -1;
    if (total)
      return total;
  }
  return 0;
}

void bt_watch_dirty(Watch *w, char *out, size_t n) {
  size_t at = 0;
  for (size_t i = 0; i < w->cap; i++) {
    WatchEntry *e = &w->slots[i];
    if (!e->path || !e->dirty)
      continue;
    e->dirty = false;
    if (n - at <= e->len)
      return;
    memcpy(out + at, e->path, e->len + 1);
    at += e->len + 1;
  }
}

void bt_done(Watch *w) {
  if (w->queue >= 0)
    close(w->queue);
  for (size_t i = 0; i < w->cap; i++)
    free(w->slots[i].path);
  free(w->slots);
  free(w);
}

static uint64_t last_tick(void) {
  struct timespec now;
  clock_gettime(CLOCK_REALTIME_COARSE, &now);
  return (uint64_t)now.tv_sec * 1000000000 + (uint64_t)now.tv_nsec;
}

// A time that no earlier write to a file has reached and every later one has.
// Linux gives most files the time of the last clock tick, but the exact time if
// somebody looked at them before. So wait for a tick after the exact time.
// Ticks are at most 10 ms apart.
uint64_t bt_file_clock(void) {
  struct timespec exact;
  clock_gettime(CLOCK_REALTIME, &exact);
  uint64_t start = (uint64_t)exact.tv_sec * 1000000000 + (uint64_t)exact.tv_nsec;
  uint64_t now;
  while ((now = last_tick()) <= start) {
    struct timespec delay = {0, 200000};
    nanosleep(&delay, NULL);
  }
  return now;
}
