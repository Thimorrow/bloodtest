# Security

Only run Bloodtest in projects you trust. Test modules, imported code, project loaders, configuration files and package scripts can run code with your account's permissions. The embedded JavaScript environment is not a security sandbox.

BloodJS test files can open sockets on the loopback interface only. Servers bind to `127.0.0.1` or `::1`, never to an address that other machines can reach, and connections to other hosts fail before a socket exists. While a test server listens, other programs on the same machine can connect to it. Open sockets, header sizes and unsent data are bounded, and the end of each test file closes every socket. The native JavaScriptCore runner opens no host sockets.

Tests on BloodJS can start programs through `node:child_process`, `Bun.spawn` and `$` from `bun`, and can create, change and delete files in the project folder. This is on by default, also for a plain `bloodtest` run. `node:fs` refuses changes outside the project folder and the private temporary directory of the test file. That protects against accidents. A program started by a test has all of your account's permissions and is not bound by it.

Use [GitHub private reporting](https://github.com/Thimorrow/bloodtest/security/advisories/new) when available. Otherwise, contact the maintainer privately through your existing project channel. Keep sensitive details out of issues and pull requests, including attachments and CI output.

Include the commit, operating system, engine, reproduction steps and expected behavior. Use a minimal synthetic example. Remove credentials, tokens, private source files and personal paths before sharing logs.

Bloodtest is experimental. Security fixes target the current main branch.
