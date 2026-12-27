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

static void drop_fd(Watch *w, int fd) {
  for (size_t i = 0; i < w->cap; i++) {
    if (w->slots[i].fd == fd) {
      close(fd);
      free(w->slots[i].path);
      w->slots[i].path = NULL;
      w->slots[i].fd = SLOT_DELETED;
      w->count--;
      return;
    }
  }
}

static void handle_events(Watch *w, const struct kevent *events, int n) {
  for (int i = 0; i < n; i++) {
    if (events[i].fflags & (NOTE_DELETE | NOTE_RENAME | NOTE_REVOKE))
      drop_fd(w, (int)events[i].ident);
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

void bt_watch_begin(Watch *w) {
  if (!w)
    return;
  w->generation++;
  if (w->queue < 0)
    return;
  // Drain events queued while the previous batch ran and retire replaced inodes.
  struct timespec zero = {0, 0};
  struct kevent events[64];
  for (;;) {
    int n = kevent(w->queue, NULL, 0, events, 64, &zero);
    if (n <= 0)
      break;
    handle_events(w, events, n);
    if (n < 64)
      break;
  }
}

void bt_add(Watch *w, const char *path, size_t len) {
  if (!w || w->queue < 0)
    return;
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
      return;
    }
    idx = (idx + 1) & mask;
  }
  if (w->count >= WATCH_MAX)
    return;
  char *name = strndup(path, len);
  if (!name)
    abort();
  int fd = open(name, O_EVTONLY | O_CLOEXEC);
  if (fd < 0) {
    free(name);
    return;
  }
  struct kevent ev;
  EV_SET(&ev, fd, EVFILT_VNODE, EV_ADD | EV_CLEAR,
         NOTE_WRITE | NOTE_RENAME | NOTE_DELETE | NOTE_ATTRIB | NOTE_EXTEND, 0,
         NULL);
  if (kevent(w->queue, &ev, 1, NULL, 0, NULL) < 0) {
    close(fd);
    free(name);
    return;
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
}

void bt_watch_sweep(Watch *w) {
  if (!w)
    return;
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

void bt_wait(Watch *w) {
  // Periodic rescan covers newly created tests and descriptor limits.
  struct timespec timeout = {0, 500000000};
  struct kevent events[64];
  if (w->queue < 0) {
    nanosleep(&timeout, NULL);
    return;
  }
  int n = kevent(w->queue, NULL, 0, events, 64, &timeout);
  if (n < 0)
    nanosleep(&timeout, NULL);
  else if (n > 0)
    handle_events(w, events, n);
}

void bt_done(Watch *w) {
  if (!w)
    return;
  for (size_t i = 0; i < w->cap; i++) {
    if (w->slots[i].fd >= 0) {
      close(w->slots[i].fd);
      free(w->slots[i].path);
    }
  }
  if (w->queue >= 0)
    close(w->queue);
  free(w->slots);
  free(w);
}
