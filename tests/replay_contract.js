// Contratos DOM determinísticos; não substituem testes de renderização em navegador.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const location = new URL("http://127.0.0.1:9900/_external/editor.example.org/app/index.html");
class Element {
  constructor() { this.attributes = new Map(); }
  setAttribute(name, value) { this.attributes.set(String(name).toLowerCase(), String(value)); }
  setAttributeNS(namespace, name, value) {
    this.attributes.set(namespace ? namespace + ":" + name : String(name).toLowerCase(), String(value));
  }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
}
class HTMLImageElement extends Element {}
class HTMLScriptElement extends Element {}
class HTMLLinkElement extends Element {}
class HTMLMediaElement extends Element {}
class HTMLSourceElement extends Element {}
class HTMLVideoElement extends HTMLMediaElement {}
class HTMLTrackElement extends Element {}
class HTMLAnchorElement extends Element {}
class HTMLIFrameElement extends Element {}
class HTMLFrameElement extends Element {}
class HTMLFormElement extends Element {}
function urlAttribute(Constructor, attribute) {
  Object.defineProperty(Constructor.prototype, attribute, {
    configurable: true, enumerable: true,
    get() { return new URL(this.getAttribute(attribute) ?? "", location).href; },
    set(value) {
      if (!(this instanceof Constructor)) throw new TypeError("Illegal invocation");
      this.attributes.set(attribute, String(value));
    },
  });
}
for (const Constructor of [HTMLImageElement, HTMLScriptElement, HTMLMediaElement, HTMLSourceElement, HTMLTrackElement]) {
  urlAttribute(Constructor, "src");
}
urlAttribute(HTMLVideoElement, "poster");
urlAttribute(HTMLLinkElement, "href");
urlAttribute(HTMLAnchorElement, "href");
urlAttribute(HTMLIFrameElement, "src");
urlAttribute(HTMLFrameElement, "src");
urlAttribute(HTMLFormElement, "action");
function Audio(url) {
  const audio = new HTMLMediaElement();
  if (arguments.length) audio.src = url;
  return audio;
}
class Worker {
  constructor(url, options) {
    if (arguments.length === 0) throw new TypeError("URL required");
    this.url = new URL(url, location).href;
    this.options = options;
  }
}
class SharedWorker extends Worker {}
const calls = [];
function fetch(input, options) { calls.push({input, options, receiver: this}); return Promise.resolve(new Response("ok")); }
class XMLHttpRequest {
  open(...args) { this.args = args; return "native-open"; }
}
const sandbox = {
  URL, Request, Response, XMLHttpRequest, fetch, location, Audio, Worker, SharedWorker,
  HTMLImageElement, HTMLScriptElement, HTMLLinkElement, HTMLMediaElement, HTMLSourceElement,
  HTMLVideoElement, HTMLTrackElement, HTMLAnchorElement, HTMLIFrameElement, HTMLFrameElement, HTMLFormElement,
  document: {currentScript: {dataset: {source: "https://editor.example.org/app/index.html"}}},
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "replay.js"), "utf8"), sandbox);
const originals = {
  "https://editor.example.org/lazy.js?dpl=build": "/_external/editor.example.org/lazy_build.js",
  "https://editor.example.org/app/relative.js?v=2": "/_external/editor.example.org/relative_2.js",
  "https://editor.example.org/style.css?v=1": "/_external/editor.example.org/style_1.css",
  "https://editor.example.org/data?mode=one": "/_external/editor.example.org/data_one.json",
  "https://editor.example.org/worker.js?kind=one": "/_external/editor.example.org/worker_one.js",
  "https://editor.example.org/shared.js?kind=two": "/_external/editor.example.org/shared_two.js",
  "https://editor.example.org/embedded/index.html": "/_external/editor.example.org/embedded/index.html",
  "https://cdn.example.org/image.png?v=1": "/_external/cdn.example.org/image_1.png",
  "https://cdn.example.org/audio.ogg?v=1": "/_external/cdn.example.org/audio_1.ogg",
  "https://cdn.example.org/captions.vtt?v=1": "/_external/cdn.example.org/captions_1.vtt",
  "https://editor.example.org/unsafe.js": "//other.example/unsafe.js",
  "https://editor.example.org/unsafe2.js": "/\\other.example/unsafe.js",
  "https://editor.example.org/unsafe3.js": "https://other.example/unsafe.js",
};
const pages = {
  "https://studio.example.org/editor?mode=free": "/_external/studio.example.org/editor/index_free.html",
  "https://editor.example.org/account": "/account/index.html",
};
sandbox.replayCapturedResponses(originals, undefined, pages);

async function main() {
  const script = new HTMLScriptElement();
  script.src = "/lazy.js?dpl=build#chunk";
  assert.equal(script.src, location.origin + originals["https://editor.example.org/lazy.js?dpl=build"] + "#chunk");
  script.setAttribute("SRC", "./relative.js?v=2");
  assert.equal(script.getAttribute("src"), originals["https://editor.example.org/app/relative.js?v=2"]);
  script.src = new URL("./relative.js?v=2", location);
  assert.equal(script.getAttribute("src"), originals["https://editor.example.org/app/relative.js?v=2"]);
  script.setAttributeNS(null, "src", new URL("https://editor.example.org/lazy.js?dpl=build"));
  assert.equal(script.src, location.origin + originals["https://editor.example.org/lazy.js?dpl=build"]);
  script.src = "/lazy.js?dpl=not-captured";
  assert.equal(script.getAttribute("src"), "/lazy.js?dpl=not-captured");
  script.src = location.origin + "/lazy.js?dpl=build";
  assert.equal(script.src, location.origin + originals["https://editor.example.org/lazy.js?dpl=build"]);
  script.src = location.origin + originals["https://editor.example.org/lazy.js?dpl=build"] + "#already-local";
  assert.equal(script.src, location.origin + originals["https://editor.example.org/lazy.js?dpl=build"] + "#already-local");

  const style = new HTMLLinkElement();
  style.setAttribute("rel", "stylesheet");
  style.href = "/style.css?v=1";
  assert.equal(style.href, location.origin + originals["https://editor.example.org/style.css?v=1"]);
  style.setAttribute("href", new URL("https://editor.example.org/style.css?v=1#fragment"));
  assert.equal(style.getAttribute("href"), originals["https://editor.example.org/style.css?v=1"] + "#fragment");
  const image = new HTMLImageElement();
  image.src = "https://cdn.example.org/image.png?v=1#layer";
  assert.equal(image.src, location.origin + originals["https://cdn.example.org/image.png?v=1"] + "#layer");
  image.src = "data:image/png;base64,AA==";
  assert.equal(image.getAttribute("src"), "data:image/png;base64,AA==");

  const video = new HTMLVideoElement();
  video.poster = "https://cdn.example.org/image.png?v=1";
  assert.equal(video.poster, location.origin + originals["https://cdn.example.org/image.png?v=1"]);
  video.setAttribute("src", "https://cdn.example.org/audio.ogg?v=1");
  assert.equal(video.src, location.origin + originals["https://cdn.example.org/audio.ogg?v=1"]);
  video.setAttribute("poster", "https://cdn.example.org/image.png?v=1#p");
  assert.ok(video.poster.endsWith("image_1.png#p"));
  const source = new HTMLSourceElement();
  source.setAttributeNS(null, "src", "https://cdn.example.org/audio.ogg?v=1");
  assert.ok(source.src.endsWith("audio_1.ogg"));
  const track = new HTMLTrackElement();
  track.src = "https://cdn.example.org/captions.vtt?v=1";
  assert.ok(track.src.endsWith("captions_1.vtt"));
  assert.ok(new sandbox.Audio("https://cdn.example.org/audio.ogg?v=1").src.endsWith("audio_1.ogg"));
  assert.ok(sandbox.Audio("https://cdn.example.org/audio.ogg?v=1").src.endsWith("audio_1.ogg"));

  const options = {type: "module", name: "retained"};
  const worker = new sandbox.Worker(new URL("/worker.js?kind=one", location), options);
  assert.ok(worker instanceof Worker);
  assert.equal(worker.options, options);
  assert.equal(worker.url, location.origin + originals["https://editor.example.org/worker.js?kind=one"]);
  const shared = new sandbox.SharedWorker("/shared.js?kind=two", "name");
  assert.ok(shared instanceof SharedWorker);
  assert.equal(shared.options, "name");
  assert.equal(shared.url, location.origin + originals["https://editor.example.org/shared.js?kind=two"]);
  assert.throws(() => sandbox.Worker("/worker.js?kind=one"), TypeError);
  assert.throws(() => new sandbox.Worker(), TypeError);

  const controller = new AbortController();
  const request = new Request(new URL("/data?mode=one#f", location), {
    credentials: "include", headers: {"x-test": "kept"}, signal: controller.signal,
  });
  const fetchOptions = {cache: "no-store"};
  await sandbox.fetch(request, fetchOptions);
  assert.equal(calls.at(-1).input.url, location.origin + originals["https://editor.example.org/data?mode=one"] + "#f");
  assert.equal(calls.at(-1).input.credentials, "include");
  assert.equal(calls.at(-1).input.headers.get("x-test"), "kept");
  assert.equal(calls.at(-1).options, fetchOptions);
  controller.abort();
  assert.ok(calls.at(-1).input.signal.aborted);
  const post = new Request(new URL("/data?mode=one", location), {method: "POST", body: "secret"});
  await sandbox.fetch(post);
  assert.equal(calls.at(-1).input, post);
  await sandbox.fetch(request, {method: "POST", body: "secret"});
  assert.equal(calls.at(-1).input, request);
  await sandbox.fetch("https://editor.example.org/data?mode=one", {method: "post"});
  assert.equal(calls.at(-1).input, "https://editor.example.org/data?mode=one");
  await sandbox.fetch("https://editor.example.org/data?mode=one", {method: "GET"});
  assert.equal(calls.at(-1).input, originals["https://editor.example.org/data?mode=one"]);
  const head = new Request(new URL("/data?mode=one", location), {method: "HEAD"});
  await sandbox.fetch(head);
  assert.equal(calls.at(-1).input.method, "HEAD");
  assert.equal(calls.at(-1).input.url, location.origin + originals["https://editor.example.org/data?mode=one"]);
  const xhr = new XMLHttpRequest();
  assert.equal(xhr.open("GET", "https://editor.example.org/data?mode=one", true), "native-open");
  assert.equal(xhr.args[1], originals["https://editor.example.org/data?mode=one"]);
  xhr.open("POST", "https://editor.example.org/data?mode=one", false, "user", "password");
  assert.deepEqual(xhr.args, ["POST", "https://editor.example.org/data?mode=one", false, "user", "password"]);
  xhr.open("HEAD", "https://editor.example.org/data?mode=one", true);
  assert.equal(xhr.args[1], originals["https://editor.example.org/data?mode=one"]);

  const anchor = new HTMLAnchorElement();
  anchor.href = "https://editor.example.org/lazy.js?dpl=build";
  assert.equal(anchor.href, "https://editor.example.org/lazy.js?dpl=build");
  anchor.setAttribute("target", "_blank");
  anchor.setAttribute("href", "https://studio.example.org/editor?mode=free#/scene?name=demo");
  assert.equal(anchor.href, location.origin + pages["https://studio.example.org/editor?mode=free"] + "#/scene?name=demo");
  assert.equal(anchor.getAttribute("target"), "_blank");
  anchor.href = "https://editor.example.org/account#settings";
  assert.equal(anchor.href, "https://editor.example.org/account#settings");
  anchor.href = "https://studio.example.org/not-captured";
  assert.equal(anchor.href, "https://studio.example.org/not-captured");
  anchor.href = location.origin + pages["https://studio.example.org/editor?mode=free"] + "#kept";
  assert.ok(anchor.href.endsWith("/index_free.html#kept"));
  for (const Constructor of [HTMLIFrameElement, HTMLFrameElement]) {
    const frame = new Constructor();
    frame.src = "https://studio.example.org/editor?mode=free#/scene";
    assert.equal(frame.src, location.origin + pages["https://studio.example.org/editor?mode=free"] + "#/scene");
    frame.setAttribute("src", "https://studio.example.org/editor?mode=free#/other");
    assert.ok(frame.src.endsWith("/index_free.html#/other"));
    frame.src = "https://editor.example.org/account";
    assert.equal(frame.src, location.origin + pages["https://editor.example.org/account"]);
    frame.src = "https://editor.example.org/embedded/index.html#document";
    assert.equal(frame.src, location.origin + originals["https://editor.example.org/embedded/index.html"] + "#document");
    frame.setAttribute("src", "/embedded/index.html#attribute");
    assert.ok(frame.src.endsWith("/embedded/index.html#attribute"));
    frame.src = "https://editor.example.org/lazy.js?dpl=build";
    assert.equal(frame.src, "https://editor.example.org/lazy.js?dpl=build");
    frame.src = "https://editor.example.org/missing.html";
    assert.equal(frame.src, "https://editor.example.org/missing.html");
  }
  const form = new HTMLFormElement();
  form.action = "https://editor.example.org/data?mode=one";
  assert.equal(form.action, "https://editor.example.org/data?mode=one");
  for (const name of ["unsafe.js", "unsafe2.js", "unsafe3.js"]) {
    script.src = "https://editor.example.org/" + name;
    assert.equal(script.src, "https://editor.example.org/" + name);
  }
  const setter = Object.getOwnPropertyDescriptor(HTMLScriptElement.prototype, "src").set;
  assert.throws(() => setter.call({}, "/lazy.js?dpl=build"), TypeError);
  console.log("Replay contracts passed: requests, chunks, CSS, media, workers, fragments, safety.");
}
main().catch(error => { console.error(error); process.exitCode = 1; });
