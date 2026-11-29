// O empacotador acrescenta o índice das respostas GET observadas pelo Chromium.
function replayCapturedResponses(files, source) {
  function local(value) {
    if (typeof value !== "string" && !(value instanceof URL)) return value;
    try {
      const url = new URL(value, source);
      url.hash = "";
      return Object.hasOwn(files, url.href) ? files[url.href] : value;
    } catch {
      return value;
    }
  }

  const fetchOriginal = window.fetch;
  window.fetch = function (input, options) {
    const method = options?.method || input?.method || "GET";
    if (method.toUpperCase() === "GET") {
      if (input instanceof Request) {
        const mapped = local(input.url);
        if (mapped !== input.url) input = new Request(new URL(mapped, location.origin), input);
      } else {
        input = local(input);
      }
    }
    return fetchOriginal.call(this, input, options);
  };

  const open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url, ...args) {
    return open.call(this, method, method.toUpperCase() === "GET" ? local(url) : url, ...args);
  };

  window.Audio = new Proxy(window.Audio, {
    construct(target, args, constructor) {
      if (args.length) args[0] = local(args[0]);
      return Reflect.construct(target, args, constructor);
    },
    apply(target, receiver, args) {
      if (args.length) args[0] = local(args[0]);
      return Reflect.apply(target, receiver, args);
    },
  });

  const src = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, "src");
  Object.defineProperty(HTMLImageElement.prototype, "src", {
    ...src,
    set(value) { src.set.call(this, local(value)); },
  });
  const setAttribute = HTMLImageElement.prototype.setAttribute;
  HTMLImageElement.prototype.setAttribute = function (name, value) {
    return setAttribute.call(this, name, name.toLowerCase() === "src" ? local(value) : value);
  };
}
