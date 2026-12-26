# Security

Only run Bloodtest in projects you trust. Test modules, imported code, project loaders, configuration files and package scripts can run code with your account's permissions. The embedded JavaScript environment is not a security sandbox.

Use [GitHub private reporting](https://github.com/Thimorrow/bloodtest/security/advisories/new) when available. Otherwise, contact the maintainer privately through your existing project channel. Keep sensitive details out of issues and pull requests, including attachments and CI output.

Include the commit, operating system, engine, reproduction steps and expected behavior. Use a minimal synthetic example. Remove credentials, tokens, private source files and personal paths before sharing logs.

Bloodtest is experimental. Security fixes target the current main branch.
