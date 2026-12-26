// Build compact one- and two-byte decoding tables with the build host's ICU.
// No server process or codec library is needed by the installed executable.
// A malformed trail either consumes both bytes or starts a new character.
function table(name) {
  const d = new TextDecoder(name);
  const bytes = new Uint8Array(2);
  const trails = [];
  let singles = "";
  for (let lead = 0; lead < 256; lead++) {
    bytes[0] = lead;
    const c = d.decode(bytes.subarray(0, 1), { stream: true });
    d.decode();
    if (c) {
      singles += c;
      continue;
    }
    singles += "\uffff";
    let row = "";
    for (let b = 0; b < 256; b++) {
      bytes[1] = b;
      const pair = d.decode(bytes);
      if (pair.length === 1 && pair !== "\uffff")
        row += pair;
      else if (pair === "\ufffd" + d.decode(bytes.subarray(1)))
        row += "\uffff";
      else throw Error("Unexpected " + name + " mapping for " + lead + "," + b);
    }
    trails[lead] = row;
  }
  if (singles.length !== 256) throw Error("Unexpected single-byte mapping for " + name);
  return { singles, trails };
}

export function decoderTables() {
  return Object.fromEntries(
    ["windows-1251", "windows-1252", "big5", "shift_jis"].map(name => [name, table(name)]),
  );
}
