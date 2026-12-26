// Public metadata and protocol list encoding for offline clients. Never
// open a socket, construct a trust context or claim a certificate is valid.
function createTLS(Buffer, defaults, ciphers) {
  function offline() {
    throw Error("Native TLS is offline. TLS operations are unsupported");
  }
  function invalid(message) {
    throw Object.assign(TypeError(message), { code: "ERR_INVALID_ARG_VALUE" });
  }
  function convertALPNProtocols(protocols, out) {
    if (Array.isArray(protocols)) {
      const parts = [];
      for (const [i, name] of protocols.entries()) {
        if (typeof name !== "string")
          throw Object.assign(TypeError("Expected a protocol string"), { code: "ERR_INVALID_ARG_TYPE" });
        const bytes = Buffer.from(name);
        if (!bytes.length) invalid("Expected a non-empty protocol at index " + i);
        if (bytes.length > 255)
          throw Object.assign(RangeError("The byte length of the protocol at index " + i +
            " exceeds the maximum length"), { code: "ERR_OUT_OF_RANGE" });
        parts.push(Buffer.from([bytes.length]), bytes);
      }
      out.ALPNProtocols = Buffer.concat(parts);
    } else if (ArrayBuffer.isView(protocols)) {
      const bytes = Buffer.from(new Uint8Array(protocols.buffer, protocols.byteOffset, protocols.byteLength));
      for (let i = 0; i < bytes.length;) {
        const length = bytes[i++];
        if (!length) invalid("ALPNProtocols must not contain zero-length protocol");
        i += length;
        if (i > bytes.length) invalid("ALPNProtocols contains truncated protocol");
      }
      out.ALPNProtocols = bytes;
    }
  }
  return {
    ...defaults, getCiphers: () => ciphers.slice(), convertALPNProtocols,
    checkServerIdentity: offline, createSecureContext: offline, SecureContext: offline,
    TLSSocket: offline, Server: offline, createServer: offline, connect: offline,
    getCACertificates: offline, setDefaultCACertificates: offline,
  };
}
