"use strict";

// Exerce a lógica real de app.js com os controles declarados no HTML.
// Não simula layout; os testes Playwright cobrem o navegador quando disponível.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const crypto = require("node:crypto");

const root = path.join(__dirname, "..");
const html = fs.readFileSync(path.join(root, "web/index.html"), "utf8");
const nodes = new Map();
for (const match of html.matchAll(/<([a-z0-9-]+)\b([^>]*\bid="([^"]+)"[^>]*)>/g)) {
  const [, tag, attrs, id] = match;
  const handlers = {};
  let value = /\bvalue="([^"]*)"/.exec(attrs)?.[1] || "";
  nodes.set(id, {
    id, tagName: tag.toUpperCase(),
    get value() { return value; },
    set value(next) { value = String(next); },
    checked: /\bchecked\b/.test(attrs), disabled: /\bdisabled\b/.test(attrs),
    hidden: /\bhidden\b/.test(attrs), open: false, textContent: "", dataset: {},
    classList: { add() {}, remove() {} },
    addEventListener(event, fn) { (handlers[event] ||= []).push(fn); },
    setAttribute(name, next) { this[name] = next; },
    removeAttribute(name) { delete this[name]; },
    click() { for (const fn of handlers.click || []) fn({ target: this }); },
    focus() {}, select() {},
    showModal() { this.open = true; }, close() { this.open = false; },
  });
}
nodes.get("capture-form").elements = { mode: { value: "auto" } };
const sandbox = {
  document: {
    getElementById(id) {
      assert.ok(nodes.has(id), `O HTML precisa declarar #${id}.`);
      return nodes.get(id);
    },
    querySelectorAll() { return []; },
  },
  window: { addEventListener() {} },
  location: { hostname: "user.github.io", pathname: "/arquivo-web/", hash: "" },
  crypto, Intl, URL, URLSearchParams, AbortSignal, setTimeout, clearTimeout,
  fetch() { throw new Error("O teste não pode acessar a rede."); },
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(root, "web/app.js"), "utf8"), sandbox);
const run = (source) => vm.runInContext(source, sandbox);
const request = () => JSON.parse(JSON.stringify(run("captureRequest()")));
const set = (id, value) => { nodes.get(id).value = value; };

set("url", "example.org");
assert.equal(request().url, "https://example.org/");
assert.equal(request().bundles, true);
assert.equal(request().settle_ms, 2500);
assert.deepEqual(request().extra_urls, []);
set("url", "example.org/#/editor");
assert.equal(request().url, "https://example.org/#/editor");
set("url", "example.org");

set("extra-urls", "app.example.org\nhttps://editor.example.org/work\nhttps://app.example.org/#/editor\nhttps://app.example.org/#/editor\nhttps://example.org/");
set("settle-ms", "5000");
nodes.get("bundles").checked = false;
assert.deepEqual(request().extra_urls, ["https://app.example.org/", "https://editor.example.org/work", "https://app.example.org/#/editor"]);
assert.equal(request().settle_ms, 5000);
assert.equal(request().bundles, false);
nodes.get("manual-guide").open = true;
run("syncManualOptions()");
let manual = JSON.parse(nodes.get("manual-options").value);
assert.equal(manual.bundles, false);
assert.equal(manual.settle_ms, 5000);
assert.deepEqual(manual.extra_urls, request().extra_urls);
assert.ok(!("operation" in manual));
assert.ok(!("id" in manual));

for (const value of [
  "file:///etc/passwd", "https://user:pass@example.org/", "https://@example.org",
  "https://example.org:8000/", "localhost", "https://example.org/a b",
]) {
  set("extra-urls", value);
  assert.throws(request, undefined, value);
}
set("extra-urls", Array.from({ length: 11 }, (_, i) => `https://example.org/${i}`).join("\n"));
assert.throws(request, /no máximo 10/);
set("extra-urls", "https://example.org/" + "x".repeat(1500));
assert.throws(request, /1.500/);
set("extra-urls", "");
for (const value of ["999", "15001", "1000.5"]) {
  set("settle-ms", value);
  assert.throws(request, /número inteiro/);
}
for (const value of ["1000", "15000"]) {
  set("settle-ms", value);
  assert.equal(request().settle_ms, Number(value));
}

set("settle-ms", "6000");
nodes.get("render").checked = false;
run("syncForm()");
assert.equal(nodes.get("settle-ms").disabled, true);
assert.equal(JSON.parse(nodes.get("manual-options").value).render, false);
nodes.get("render").checked = true;
nodes.get("capture-form").elements.mode.value = "archive";
run("syncForm()");
assert.equal(nodes.get("settle-ms").disabled, true);
assert.equal(request().render, false);
assert.equal(request().bundles, false);
nodes.get("capture-form").elements.mode.value = "live";
run("syncForm()");
assert.equal(nodes.get("settle-ms").disabled, false);

const prior = request();
Object.assign(prior, { bundles: true, extra_urls: ["https://editor.example.org/"], settle_ms: 7000 });
sandbox.historyRequest = prior;
run("currentRun = {id:321, run_number:7}; currentArtifact = {id:456}; currentDetail = {request:historyRequest}");
nodes.get("resume").click();
assert.equal(request().resume, "321");
assert.deepEqual(request().extra_urls, ["https://editor.example.org/"]);
assert.equal(request().settle_ms, 7000);
assert.equal(request().bundles, true);
assert.equal(JSON.parse(nodes.get("manual-options").value).settle_ms, 7000);
for (const key of ["bundles", "extra_urls", "settle_ms"]) delete prior[key];
nodes.get("resume").click();
assert.equal(request().bundles, true);
assert.equal(request().settle_ms, 2500);
assert.deepEqual(request().extra_urls, []);
nodes.get("clear-resume").click();
assert.equal(request().resume, "");
assert.equal(JSON.parse(nodes.get("manual-options").value).resume, "");

console.log("Contrato do formulário validado: opções, URLs, limites, estados e retomada.");
