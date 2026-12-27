"""Exercise Request URL parsing and forwarding in Node and native JavaScriptCore."""

import unittest

if __package__:
    from . import test_host, test_web
else:
    import test_host
    import test_web


SHARED = r"""
check("rewrite an IPv6 URL with a port", () => {
  const request = new Request("http://[0:0:0:0:0:0:0:1]:8000/mount/hello");
  const target = new URL(request.url);
  target.pathname = "/hello";
  same(new Request(target, request).url, "http://[::1]:8000/hello");
});
check("use a POST request as the options for a new URL", async () => {
  const source = new Request("http://localhost/input?key=value&key=%2F", {
    method: "POST", headers: {"x-test": "kept"}, body: "payload",
  });
  const target = new URL(source.url);
  target.pathname = "/rewritten";
  const forwarded = new Request(target, source);
  source.headers.set("x-test", "changed");
  same([forwarded.url, forwarded.method, forwarded.headers.get("x-test"),
        forwarded.duplex, await forwarded.text(), source.bodyUsed],
       ["http://localhost/rewritten?key=value&key=%2F", "POST", "kept",
        "half", "payload", true]);
  await rejects("TypeError", forwarded.text());
});
check("parse absolute request URLs without fetching", () => {
  for (const [input, expected] of [
    ["http:/EXAMPLE.com:80/hello", "http://example.com/hello"],
    ["http:///hello", "http://hello/"],
    ["http+unix://%2Ftmp%2Fapp.sock/hello/", "http+unix://%2Ftmp%2Fapp.sock/hello/"],
    ["x://a/:/hello", "x://a/:/hello"],
  ]) same(new Request(input).url, expected);
  for (const bad of ["/relative", "http://[::1", "http://user@[::1]/", "https://a:b@example.com/"])
    throws("TypeError", () => new Request(bad));
  throws("TypeError", () => new Request(url, {duplex: "full"}));
  throws("TypeError", () => new Request(url, {method: "POST", body: new ReadableStream()}));
});
"""


class RequestRewrite(unittest.TestCase):
    setUp = test_host.Host.setUp
    check = test_host.Host.check
    execute = test_web.Web.execute

    def test_native(self):
        self.check('import {test} from "vitest";\n' + test_web.HARNESS + SHARED +
                   "\nfor (const [name, fn] of cases) test(name, fn);", passed=3)

    def test_node_reference(self):
        self.execute(["node"], test_web.HARNESS + SHARED +
                     "\nconst report = console.log;" + test_web.RUN, 3)


if __name__ == "__main__":
    unittest.main()
