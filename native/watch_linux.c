#include <poll.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/inotify.h>
#include <time.h>
#include <unistd.h>

typedef struct {
  int queue;
} Watch;

uintptr_t bt_watch(void) {
  Watch *w = calloc(1, sizeof *w);
  if (!w)
    abort();
  w->queue = inotify_init1(IN_CLOEXEC | IN_NONBLOCK);
  return (uintptr_t)w;
}

void bt_add(Watch *w, const char *path, size_t len) {
  if (w->queue < 0)
    return;
  char *name = strndup(path, len);
  if (!name)
    abort();
  // A failed subscription, such as a reached watch limit, is covered by the
  // periodic rescan.
  inotify_add_watch(w->queue, name,
                    IN_MODIFY | IN_ATTRIB | IN_MOVE_SELF | IN_DELETE_SELF);
  free(name);
}

void bt_wait(Watch *w) {
  // Periodic rescan covers newly created tests and missing subscriptions.
  struct timespec timeout = {0, 500000000};
  struct pollfd event = {.fd = w->queue, .events = POLLIN};
  if (w->queue < 0 || poll(&event, 1, 500) < 0)
    nanosleep(&timeout, NULL);
}

void bt_done(Watch *w) {
  if (w->queue >= 0)
    close(w->queue);
  free(w);
}
