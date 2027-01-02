const vscode = require("vscode");
const { spawn } = require("node:child_process");
const { existsSync } = require("node:fs");
const path = require("node:path");
const { args, readReport, runnable, scan, usesDeno } = require("./core");

const pattern = "**/*.{test,spec}.{ts,tsx,js,jsx,mts,mjs,cts,cjs}";
const workspace = vscode.workspace;

function execute(folder, selection, run) {
  if (!workspace.isTrusted) throw Error("Trust this workspace before running Bloodtest.");
  const cwd = folder.uri.fsPath;
  const config = workspace.getConfiguration("bloodtest", folder.uri);
  const local = path.join(cwd, "node_modules/.bin/bloodtest");
  const configured = config.get("path");
  const command = configured ? path.resolve(cwd, configured) : existsSync(local) ? local : "bloodtest";
  const argv = args(config.get("args"), selection);
  return new Promise((resolve, reject) => {
    const child = spawn(command, argv, { cwd, shell: false, stdio: ["ignore", "pipe", "pipe"], detached: true });
    const cancel = run.token.onCancellationRequested(() => {
      // Project runners can leave descendants holding the output pipes open.
      try { process.kill(-child.pid, "SIGKILL"); } catch { child.kill(); }
    });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8").on("data", chunk => { stdout += chunk; });
    child.stderr.setEncoding("utf8").on("data", chunk => { stderr += chunk; });
    child.on("error", reject);
    child.on("close", (code, signal) => {
      cancel.dispose();
      if (stderr) run.appendOutput(stderr.replace(/\r?\n/g, "\r\n") + "\r\n");
      if (run.token.isCancellationRequested) return resolve();
      try {
        if (!stdout.trim()) throw Error(stderr.trim() || "Bloodtest returned no report.");
        const report = readReport(stdout, cwd);
        if (signal || (code && !report.problems.length && !report.tests.some(t => t.status === "failed"))) {
          throw Error("Bloodtest exited with " + (signal || code) + ". " + stderr);
        }
        resolve(report);
      } catch (error) { reject(error); }
    });
  });
}

function message({ message, location }, item) {
  const result = new vscode.TestMessage(message);
  if (location) {
    result.location = new vscode.Location(vscode.Uri.file(location.file),
      new vscode.Position(location.line - 1, location.column - 1));
  } else if (item.range) {
    result.location = new vscode.Location(item.uri, item.range);
  }
  return result;
}

function activate(context) {
  const controller = vscode.tests.createTestController("bloodtest", "Bloodtest");
  const info = new WeakMap();
  context.subscriptions.push(controller);

  function add(parent, id, label, uri, data) {
    const collection = parent ? parent.children : controller.items;
    let item = collection.get(id);
    if (!item) {
      item = controller.createTestItem(id, label, uri);
      info.set(item, data);
      collection.add(item);
    }
    return item;
  }

  function fileItem(root, file) {
    const folder = info.get(root).folder;
    return add(root, file, path.relative(folder.uri.fsPath, file), vscode.Uri.file(file), { folder, file });
  }

  // Rediscovery keeps the items of a pending run, moves them and passes `seen`.
  function register(file, { titles, occurrence, project, offsets }, position, seen) {
    let parent = file;
    for (let i = 0; i < titles.length; i++) {
      const leaf = i === titles.length - 1;
      const title = titles[i];
      const id = JSON.stringify([title, leaf ? occurrence : 0]);
      const item = add(parent, id, title || "(empty)", file.uri,
        { ...info.get(file), titles: titles.slice(0, i + 1), leaf });
      if (position && !seen.has(item)) {
        seen.add(item);
        const start = position(offsets[i]);
        item.range = new vscode.Range(start, start.translate(0, 1));
      }
      if (leaf) item.description = [project, occurrence > 1 && "#" + occurrence].filter(Boolean).join(" ");
      parent = item;
    }
    return parent;
  }

  function prune(parent, seen) {
    const gone = [];
    parent.children.forEach(child => { if (seen.has(child)) prune(child, seen); else gone.push(child.id); });
    for (const id of gone) parent.children.delete(id);
  }

  async function discover(uri) {
    if (uri.path.includes("/node_modules/")) return;
    const folder = workspace.getWorkspaceFolder(uri);
    const root = folder && controller.items.get(folder.uri.toString());
    if (!root) return;
    const file = fileItem(root, uri.fsPath);
    try {
      const source = Buffer.from(await workspace.fs.readFile(uri)).toString("utf8");
      // New declarations arrive in source order, including their outer suites.
      let line = 0;
      let start = 0;
      const position = offset => {
        for (let i = start; i < offset; i++) {
          if (source[i] === "\n") { line++; start = i + 1; }
        }
        return new vscode.Position(line, offset - start);
      };
      file.error = undefined;
      const seen = new Set();
      const counts = new Map();
      info.get(file).declared = { deno: usesDeno(source), tests: counts };
      for (const test of scan(source)) {
        const key = JSON.stringify(test.titles);
        test.occurrence = (counts.get(key) ?? 0) + 1;
        counts.set(key, test.occurrence);
        register(file, test, position, seen);
      }
      prune(file, seen);
    } catch (error) { file.error = error.message; }
  }

  async function refresh() {
    controller.items.replace([]);
    for (const folder of workspace.workspaceFolders ?? []) {
      add(null, folder.uri.toString(), folder.name, folder.uri, { folder });
    }
    const files = await workspace.findFiles(pattern, "**/node_modules/**");
    await Promise.all(files.map(discover));
  }

  const watcher = workspace.createFileSystemWatcher(pattern);
  context.subscriptions.push(watcher, watcher.onDidCreate(discover), watcher.onDidChange(discover),
    watcher.onDidDelete(uri => {
      const folder = workspace.getWorkspaceFolder(uri);
      if (folder) controller.items.get(folder.uri.toString())?.children.delete(uri.fsPath);
    }), workspace.onDidChangeWorkspaceFolders(refresh));
  controller.refreshHandler = refresh;
  const ready = refresh();

  async function runTests(request, token, changed = false) {
    if (!workspace.isTrusted) {
      vscode.window.showWarningMessage("Trust this workspace before running Bloodtest.");
      return;
    }
    await ready;
    const run = controller.createTestRun(request);
    const excluded = new Set(request.exclude);
    // The CLI has no negative filter. Split only ancestors of excluded items.
    const split = new Set();
    for (const item of excluded) {
      for (let parent = item.parent; parent; parent = parent.parent) split.add(parent);
    }
    function leaves(item, result) {
      if (info.get(item).leaf) result.add(item);
      else item.children.forEach(child => leaves(child, result));
    }
    async function runItem(item) {
      if (excluded.has(item) || token?.isCancellationRequested || run.token.isCancellationRequested) return;
      if (split.has(item)) {
        const children = [];
        item.children.forEach(child => children.push(child));
        for (const child of children) await runItem(child);
        return;
      }
      const selection = { ...info.get(item) };
      const root = controller.items.get(selection.folder.uri.toString());
      if (selection.titles) selection.titles = runnable(selection.titles, info.get(fileItem(root, selection.file)).declared);
      // The filter of the CLI matches every test whose name contains the text.
      const name = selection.titles?.join(" > ");
      for (const other of excluded) {
        const { file, titles } = info.get(other);
        if (name && file === selection.file && titles?.join(" > ").includes(name)) {
          run.errored(item, new vscode.TestMessage("This would also run the excluded test " + titles.join(" > ") + "."));
          return;
        }
      }
      const pending = new Set();
      leaves(item, pending);
      for (const test of pending) run.started(test);
      try {
        const report = await execute(selection.folder, { ...selection, changed }, run);
        if (!report) return;
        for (const test of report.tests) {
          const target = register(fileItem(root, test.file), test);
          if (!pending.delete(target) && test.status === "skipped" && selection.titles) continue;
          if (test.status === "passed") run.passed(target);
          else if (test.status === "failed") run.failed(target, message(test.failure, target));
          else run.skipped(target);
        }
        if (report.problems.length) {
          run.errored(item, report.problems.map(problem => message(problem, item)));
          pending.delete(item);
        }
      } catch (error) {
        run.errored(item, new vscode.TestMessage(error.message));
        pending.delete(item);
      } finally {
        for (const test of pending) run.skipped(test);
      }
    }
    try {
      const items = request.include ?? [];
      if (!request.include) controller.items.forEach(item => items.push(item));
      for (const item of new Set(items)) await runItem(item);
    } finally { run.end(); }
  }

  const profile = controller.createRunProfile("Run", vscode.TestRunProfileKind.Run, runTests, true);
  context.subscriptions.push(vscode.commands.registerCommand("bloodtest.runAffected", async () => {
    const request = new vscode.TestRunRequest(undefined, undefined, profile);
    await runTests(request, undefined, true);
  }));
  return ready;
}

module.exports = { activate };
