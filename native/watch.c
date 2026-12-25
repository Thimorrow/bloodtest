#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/event.h>
#include <time.h>
#include <unistd.h>

typedef struct {
  int queue;
  size_t count;
  int *fds;
} Watch;

uintptr_t bt_watch(void) {
  Watch *w = calloc(1, sizeof *w);
  if (!w)
    abort();
  w->queue = kqueue();
  return (uintptr_t)w;
}

void bt_add(Watch *w, const char *path, size_t len) {
  if (w->queue < 0 || w->count >= 1024)
    return;
  char *name = strndup(path, len);
  int fd = open(name, O_EVTONLY | O_CLOEXEC);
  free(name);
  if (fd < 0)
    return;
  struct kevent ev;
  EV_SET(&ev, fd, EVFILT_VNODE, EV_ADD | EV_CLEAR,
         NOTE_WRITE | NOTE_RENAME | NOTE_DELETE | NOTE_ATTRIB | NOTE_EXTEND, 0,
         NULL);
  if (kevent(w->queue, &ev, 1, NULL, 0, NULL) < 0) {
    close(fd);
    return;
  }
  w->fds = realloc(w->fds, (w->count + 1) * sizeof(int));
  if (!w->fds)
    abort();
  w->fds[w->count++] = fd;
}

void bt_wait(Watch *w) {
  // Periodic rescan covers newly created tests and descriptor limits.
  struct timespec timeout = {0, 500000000};
  struct kevent event;
  if (w->queue < 0 || kevent(w->queue, NULL, 0, &event, 1, &timeout) < 0)
    nanosleep(&timeout, NULL);
}

void bt_done(Watch *w) {
  for (size_t i = 0; i < w->count; i++)
    close(w->fds[i]);
  if (w->queue >= 0)
    close(w->queue);
  free(w->fds);
  free(w);
}
