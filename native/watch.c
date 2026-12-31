#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/event.h>
#include <time.h>
#include <unistd.h>

enum { WATCH_MAX = 1024, SLOT_EMPTY = -1, SLOT_DELETED = -2 };

typedef struct {
  char *path;
  size_t len;
  uint64_t hash;
  int fd;
  uint64_t generation;
} WatchEntry;

typedef struct {
  int queue;
  uint64_t generation;
  size_t count;
  size_t used;
  size_t cap;
  WatchEntry *slots;
  // NUL-terminated paths of the events returned by the last bt_wait.
  char *dirty;
  size_t dirty_len, dirty_cap;
} Watch;

static uint64_t hash_path(const char *path, size_t len) {
  uint64_t h = 14695981039346656037ULL;
  for (size_t i = 0; i < len; i++) {
    h ^= (unsigned char)path[i];
    h *= 1099511628211ULL;
  }
  return h;
}

static void watch_grow(Watch *w, size_t next_cap) {
  WatchEntry *next = malloc(next_cap * sizeof *next);
  if (!next)
    abort();
  for (size_t i = 0; i < next_cap; i++) {
    next[i].path = NULL;
    next[i].fd = SLOT_EMPTY;
  }
  size_t mask = next_cap - 1;
  size_t used = 0;
  for (size_t i = 0; i < w->cap; i++) {
    if (w->slots[i].fd < 0)
      continue;
    size_t idx = (size_t)w->slots[i].hash & mask;
    while (next[idx].fd >= 0)
      idx = (idx + 1) & mask;
    next[idx] = w->slots[i];
    used++;
  }
  free(w->slots);
  w->slots = next;
  w->cap = next_cap;
  w->used = used;
}

static void report(Watch *w, const WatchEntry *e) {
  size_t need = w->dirty_len + e->len + 1;
  if (need > w->dirty_cap) {
    w->dirty_cap = need * 2;
    w->dirty = realloc(w->dirty, w->dirty_cap);
    if (!w->dirty)
      abort();
  }
  memcpy(w->dirty + w->dirty_len, e->path, e->len + 1);
  w->dirty_len = need;
}

static void handle_event(Watch *w, const struct kevent *event) {
  int fd = (int)event->ident;
  for (size_t i = 0; i < w->cap; i++) {
    WatchEntry *e = &w->slots[i];
    if (e->fd != fd)
      continue;
    report(w, e);
    // The path can name another inode now. Subscribe again after anything
    // but a plain write.
    if (event->fflags & (NOTE_DELETE | NOTE_RENAME | NOTE_REVOKE | NOTE_ATTRIB)) {
      close(fd);
      free(e->path);
      e->path = NULL;
      e->fd = SLOT_DELETED;
      w->count--;
    }
    return;
  }
}

uintptr_t bt_watch(void) {
  Watch *w = calloc(1, sizeof *w);
  if (!w)
    abort();
  w->queue = kqueue();
  watch_grow(w, 64);
  return (uintptr_t)w;
}

// Paths that are not added again before the sweep lose their subscription.
// Edits made while a batch runs stay queued with their paths.
void bt_watch_begin(Watch *w) { w->generation++; }

// Returns one for a new subscription. Earlier edits did not wake this queue.
int32_t bt_add(Watch *w, const char *path, size_t len) {
  if (w->queue < 0)
    return 0;
  uint64_t h = hash_path(path, len);
  size_t mask = w->cap - 1;
  size_t idx = (size_t)h & mask;
  size_t first_deleted = w->cap;
  for (;;) {
    WatchEntry *e = &w->slots[idx];
    if (e->fd == SLOT_EMPTY)
      break;
    if (e->fd == SLOT_DELETED) {
      if (first_deleted == w->cap)
        first_deleted = idx;
    } else if (e->hash == h && e->len == len && memcmp(e->path, path, len) == 0) {
      e->generation = w->generation;
      return 0;
    }
    idx = (idx + 1) & mask;
  }
  if (w->count >= WATCH_MAX)
    return 0;
  char *name = strndup(path, len);
  if (!name)
    abort();
  int fd = open(name, O_EVTONLY | O_CLOEXEC);
  if (fd < 0) {
    free(name);
    return 0;
  }
  struct kevent ev;
  EV_SET(&ev, fd, EVFILT_VNODE, EV_ADD | EV_CLEAR,
         NOTE_WRITE | NOTE_RENAME | NOTE_DELETE | NOTE_ATTRIB | NOTE_EXTEND, 0,
         NULL);
  if (kevent(w->queue, &ev, 1, NULL, 0, NULL) < 0) {
    close(fd);
    free(name);
    return 0;
  }
  if ((w->used + 1) * 2 >= w->cap) {
    watch_grow(w, w->cap * 2);
    mask = w->cap - 1;
    idx = (size_t)h & mask;
    while (w->slots[idx].fd >= 0)
      idx = (idx + 1) & mask;
    first_deleted = w->cap;
  }
  size_t target = (first_deleted < w->cap) ? first_deleted : idx;
  if (w->slots[target].fd == SLOT_EMPTY)
    w->used++;
  w->slots[target] = (WatchEntry){
      .path = name,
      .len = len,
      .hash = h,
      .fd = fd,
      .generation = w->generation,
  };
  w->count++;
  return 1;
}

void bt_watch_sweep(Watch *w) {
  for (size_t i = 0; i < w->cap; i++) {
    if (w->slots[i].fd >= 0 && w->slots[i].generation != w->generation) {
      close(w->slots[i].fd);
      free(w->slots[i].path);
      w->slots[i].path = NULL;
      w->slots[i].fd = SLOT_DELETED;
      w->count--;
    }
  }
}

// Saving several files takes a moment. Run them together once no event has
// arrived for a millisecond, but do not wait for a constant stream.
enum { BURST_ROUNDS = 10 };

// Returns the size of the NUL-terminated paths for bt_watch_dirty, or zero
// after a timeout. The caller then scans everything, which covers new tests
// and descriptor limits.
int64_t bt_wait(Watch *w, uint32_t ms) {
  struct timespec timeout = {ms / 1000, (ms % 1000) * 1000000L};
  struct timespec quiet = {0, 1000000};
  struct kevent events[64];
  w->dirty_len = 0;
  int n = w->queue < 0 ? -1 : kevent(w->queue, NULL, 0, events, 64, &timeout);
  if (n < 0)
    nanosleep(&timeout, NULL);
  for (int round = 0; n > 0; round++) {
    for (int i = 0; i < n; i++)
      handle_event(w, &events[i]);
    n = round < BURST_ROUNDS ? kevent(w->queue, NULL, 0, events, 64, &quiet) : 0;
  }
  return (int64_t)w->dirty_len;
}

void bt_watch_dirty(Watch *w, char *out, size_t n) {
  if (n == w->dirty_len && n)
    memcpy(out, w->dirty, n);
}

void bt_done(Watch *w) {
  for (size_t i = 0; i < w->cap; i++) {
    if (w->slots[i].fd >= 0) {
      close(w->slots[i].fd);
      free(w->slots[i].path);
    }
  }
  if (w->queue >= 0)
    close(w->queue);
  free(w->slots);
  free(w->dirty);
  free(w);
}

// A time that no earlier write to a file has reached and every later one has.
uint64_t bt_file_clock(void) {
  struct timespec now;
  clock_gettime(CLOCK_REALTIME, &now);
  return (uint64_t)now.tv_sec * 1000000000 + (uint64_t)now.tv_nsec;
}
