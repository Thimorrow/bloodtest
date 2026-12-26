function createPerfHooks(hostTime) {
  const timeOrigin = hostTime(true);
  return {
    performance: {
      get timeOrigin() {
        return timeOrigin;
      },
      now() {
        return hostTime(false);
      },
    },
  };
}
