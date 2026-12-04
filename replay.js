// O empacotador acrescenta somente URLs de GET e arquivos presentes na cópia.
// O terceiro argumento contém somente páginas HTML capturadas para links entre hosts.
// Formulários, métodos de escrita e navegação da SPA na mesma origem ficam intactos.
function replayCapturedResponses(files, source, pages = {}) {
  const captured = new Map();
  const documents = new Map();
  const framedDocuments = new Map();
  const saved = new Set();
  const origin = window.location.origin;
  let page;
  try {
    page = new URL(source || document.currentScript?.dataset.source || location.href);
    if (!/^https?:$/.test(page.protocol)) return;
  } catch {
    return;
  }

  function collect(entries, index) {
    for (const [original, filename] of Object.entries(entries || {})) {
      // A entrada do índice nunca pode transformar uma referência em outra conexão.
      if (typeof filename !== "string" || !filename.startsWith("/") ||
          filename.startsWith("//") || /[\\\x00-\x20\x7f]/.test(filename)) continue;
      try {
        const remote = new URL(original);
        const target = new URL(filename, origin);
        if (!/^https?:$/.test(remote.protocol) || remote.username || remote.password ||
            target.origin !== origin || target.username || target.password) continue;
        remote.hash = "";
        target.hash = "";
        index.set(remote.href, target.pathname + target.search);
        saved.add(target.href);
      } catch {
        // Um registro inválido não inutiliza as demais respostas capturadas.
      }
    }
  }
  collect(files, captured);
  collect(pages, documents);
  // Um iframe pode ter sido observado como recurso HTML, sem entrar na fila de páginas.
  // Essa resposta ainda pode ser reproduzida; não a confundimos com navegação da SPA.
  for (const [url, filename] of captured) {
    if (/\.html?$/i.test(new URL(filename, origin).pathname)) framedDocuments.set(url, filename);
  }
  for (const [url, filename] of documents) framedDocuments.set(url, filename);

  function local(value, index = captured) {
    if (typeof value !== "string" && !(value instanceof URL)) return value;
    try {
      let url = new URL(value, page);
      const fragment = url.hash;
      url.hash = "";
      if (!/^https?:$/.test(url.protocol) || url.username || url.password) return value;
      let candidates = [url];
      if (url.origin === origin) {
        // URLs já reescritas no HTML ou em imports devem continuar intactas.
        if (saved.has(url.href)) return value;
        // Request/new URL(..., location.href) já resolveu uma raiz contra localhost.
        // O data-source conserva a origem real, inclusive nas páginas de subdomínios.
        candidates = [new URL(url.pathname + url.search, page.origin)];
        const mount = "/_external/" + page.host.replace(/:/g, "_") + "/";
        if (url.pathname.startsWith(mount)) {
          candidates.push(new URL("/" + url.pathname.slice(mount.length) + url.search, page.origin));
        }
        // Páginas sem barra final viram /pagina/index.html na cópia. Um Request já
        // resolvido contra esse diretório ainda pode corresponder a um GET original.
        const directory = new URL(".", location.href).pathname;
        if (url.pathname.startsWith(directory)) {
          candidates.push(new URL(url.pathname.slice(directory.length) + url.search, new URL(".", page)));
        }
      }
      for (const candidate of candidates) {
        const filename = index.get(candidate.href);
        if (filename !== undefined) return filename + fragment;
      }
      return value;
    } catch {
      return value;
    }
  }

  function localPage(value) {
    if (typeof value !== "string" && !(value instanceof URL)) return value;
    try {
      const url = new URL(value, page);
      if (!/^https?:$/.test(url.protocol) || url.username || url.password ||
          url.origin === page.origin || url.origin === origin) return value;
      const fragment = url.hash;
      url.hash = "";
      const filename = documents.get(url.href);
      return filename === undefined ? value : filename + fragment;
    } catch {
      return value;
    }
  }

  const fetchOriginal = window.fetch;
  if (typeof fetchOriginal === "function") {
    window.fetch = function (input, options) {
      const method = options?.method || input?.method || "GET";
      if (typeof method === "string" && ["GET", "HEAD"].includes(method.toUpperCase())) {
        if (input instanceof Request) {
          const mapped = local(input.url);
          if (mapped !== input.url) input = new Request(new URL(mapped, origin), input);
        } else {
          input = local(input);
        }
      }
      return Reflect.apply(fetchOriginal, this, [input, options]);
    };
  }

  const open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url, ...args) {
    const mapped = typeof method === "string" && ["GET", "HEAD"].includes(method.toUpperCase()) ? local(url) : url;
    return Reflect.apply(open, this, [method, mapped, ...args]);
  };

  function resource(Constructor, attributes, map = local) {
    if (typeof Constructor !== "function") return;
    const prototype = Constructor.prototype;
    for (const attribute of attributes) {
      const descriptor = Object.getOwnPropertyDescriptor(prototype, attribute);
      if (!descriptor?.set || !descriptor.configurable) continue;
      Object.defineProperty(prototype, attribute, {
        ...descriptor,
        set(value) { Reflect.apply(descriptor.set, this, [map(value)]); },
      });
    }
    const setAttribute = prototype.setAttribute;
    Object.defineProperty(prototype, "setAttribute", {
      configurable: true, writable: true,
      value: function (name, value) {
        const mapped = typeof name === "string" && attributes.includes(name.toLowerCase()) ? map(value) : value;
        return Reflect.apply(setAttribute, this, [name, mapped]);
      },
    });
    const setAttributeNS = prototype.setAttributeNS;
    Object.defineProperty(prototype, "setAttributeNS", {
      configurable: true, writable: true,
      value: function (namespace, name, value) {
        const mapped = (namespace === null || namespace === "") && typeof name === "string" &&
          attributes.includes(name.toLowerCase()) ? map(value) : value;
        return Reflect.apply(setAttributeNS, this, [namespace, name, mapped]);
      },
    });
  }

  resource(window.HTMLImageElement, ["src"]);
  resource(window.HTMLScriptElement, ["src"]);
  resource(window.HTMLLinkElement, ["href"]);
  resource(window.HTMLMediaElement, ["src"]);
  resource(window.HTMLSourceElement, ["src"]);
  resource(window.HTMLVideoElement, ["poster"]);
  resource(window.HTMLTrackElement, ["src"]);
  resource(window.HTMLAnchorElement, ["href"], localPage);
  resource(window.HTMLIFrameElement, ["src"], value => local(value, framedDocuments));
  resource(window.HTMLFrameElement, ["src"], value => local(value, framedDocuments));

  for (const name of ["Audio", "Worker", "SharedWorker"]) {
    const Constructor = window[name];
    if (typeof Constructor !== "function") continue;
    window[name] = new Proxy(Constructor, {
      construct(target, args, constructor) {
        if (args.length) args[0] = local(args[0]);
        return Reflect.construct(target, args, constructor);
      },
      apply(target, receiver, args) {
        if (args.length) args[0] = local(args[0]);
        return Reflect.apply(target, receiver, args);
      },
    });
  }
}
