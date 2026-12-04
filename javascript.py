"""Discover literal JavaScript dependencies without running untrusted code.

``discover_dependencies(source, script_url, warnings=messages)`` returns an
ordered, deduplicated tuple of absolute HTTP(S) URLs. It understands ESM
imports/exports, ``new URL(literal, import.meta.url)``, workers with an absolute
URL (or with ``document_url`` supplied), Vite's conventional dependency table,
and Webpack ``runtime.u`` / ``runtime.miniCssF`` filename functions paired with
that runtime's literal ``runtime.p`` public path.

Webpack expressions are parsed as a deliberately small grammar: literals,
chunk-ID map lookups, concatenation, equality, logical operators and ternaries.
Only IDs declared by those maps/conditionals are enumerated. No JavaScript,
Python expression, callback, network request or downloaded program is executed.
Unknown expressions are skipped and reported through the optional warnings
list. URL policy, download limits and authorization remain the caller's job.
"""

from dataclasses import dataclass
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit


_MAX_SOURCE = 12 * 1024 * 1024
_MAX_TOKENS = 600_000
_MAX_EXPRESSION_TOKENS = 80_000
_MAX_IDS = 20_000
_MAX_URL = 8192
_IDENTIFIER = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_NUMBER = re.compile(r"(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d+)?)")
_OPERATORS = ("===", "!==", "=>", "==", "!=", "||", "&&", "??", "?.", "++", "--")
_REGEX_BEFORE = {"=", "(", "[", "{", ",", ":", ";", "!", "?", "&&", "||", "=>", "return", "case", "throw"}
_UNDEFINED = object()


@dataclass(frozen=True)
class _Token:
    kind: str
    value: object


class _Unsupported(ValueError):
    pass


def _warn(warnings, message):
    if warnings is not None and message not in warnings:
        warnings.append(message)


def _quoted(text, start):
    """Read a JS string; interpolation makes a template nonliteral."""
    quote = text[start]
    pos = start + 1
    value = []
    dynamic = False
    while pos < len(text):
        char = text[pos]
        pos += 1
        if char == quote:
            return _Token("dynamic" if dynamic else "string", "".join(value)), pos
        if char == "\\":
            if pos >= len(text):
                break
            escape = text[pos]
            pos += 1
            if escape in "\r\n":
                if escape == "\r" and pos < len(text) and text[pos] == "\n":
                    pos += 1
                continue
            if escape in {"x", "u"}:
                count = 2 if escape == "x" else 4
                if escape == "u" and pos < len(text) and text[pos] == "{":
                    end = text.find("}", pos + 1, pos + 9)
                    if end == -1:
                        raise _Unsupported("invalid string escape")
                    digits = text[pos + 1:end]
                    pos = end + 1
                else:
                    digits = text[pos:pos + count]
                    pos += count
                    if len(digits) != count:
                        raise _Unsupported("invalid string escape")
                try:
                    value.append(chr(int(digits, 16)))
                except (ValueError, OverflowError):
                    raise _Unsupported("invalid string escape") from None
            else:
                value.append({"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}.get(escape, escape))
            continue
        if quote == "`" and char == "$" and pos < len(text) and text[pos] == "{":
            dynamic = True
            # Skip the interpolation, including nested quoted/template strings.
            depth = 1
            pos += 1
            while pos < len(text) and depth:
                char = text[pos]
                if char in "\"'`":
                    _, pos = _quoted(text, pos)
                    continue
                if text.startswith("//", pos):
                    end = text.find("\n", pos + 2)
                    pos = len(text) if end == -1 else end + 1
                    continue
                if text.startswith("/*", pos):
                    end = text.find("*/", pos + 2)
                    pos = len(text) if end == -1 else end + 2
                    continue
                depth += (char == "{") - (char == "}")
                pos += 1
            if depth:
                raise _Unsupported("unterminated template interpolation")
            continue
        value.append(char)
    raise _Unsupported("unterminated string")


def _tokens(text):
    tokens = []
    paren_contexts = []
    regex_after_control = False
    pos = 0
    while pos < len(text):
        char = text[pos]
        if char.isspace():
            pos += 1
            continue
        if text.startswith("//", pos):
            end = text.find("\n", pos + 2)
            pos = len(text) if end == -1 else end + 1
            continue
        if text.startswith("/*", pos):
            end = text.find("*/", pos + 2)
            pos = len(text) if end == -1 else end + 2
            continue
        if char in "\"'`":
            token, pos = _quoted(text, pos)
        elif char == "/" and (not tokens or tokens[-1].value in _REGEX_BEFORE or regex_after_control):
            # A regex body is opaque; strings/import-like text in it are data.
            end = pos + 1
            bracket = False
            while end < len(text):
                c = text[end]
                if c == "\\":
                    end += 2
                    continue
                if c == "[":
                    bracket = True
                elif c == "]":
                    bracket = False
                elif c == "/" and not bracket:
                    end += 1
                    while end < len(text) and text[end].isalpha():
                        end += 1
                    break
                elif c in "\r\n":
                    break
                end += 1
            token, pos = _Token("regex", "<regex>"), end
        else:
            match = _IDENTIFIER.match(text, pos)
            if match:
                token, pos = _Token("identifier", match.group()), match.end()
            else:
                match = _NUMBER.match(text, pos)
                if match:
                    raw = match.group()
                    value = int(raw, 16) if raw.lower().startswith("0x") else float(raw) if "." in raw else int(raw)
                    token, pos = _Token("number", value), match.end()
                else:
                    op = next((op for op in _OPERATORS if text.startswith(op, pos)), char)
                    token, pos = _Token("punctuation", op), pos + len(op)
        regex_after_control = False
        if token.value == "(":
            prior = tokens[-1] if tokens else None
            paren_contexts.append(bool(prior and prior.kind == "identifier" and
                                       prior.value in {"if", "while", "for", "with", "switch", "catch"}))
        elif token.value == ")" and paren_contexts:
            regex_after_control = paren_contexts.pop()
        tokens.append(token)
        if len(tokens) > _MAX_TOKENS:
            raise _Unsupported("token limit reached")
    return tokens


class _Expression:
    """Pratt parser for a closed, side-effect-free subset of filename syntax."""

    _PRECEDENCE = {"||": 1, "??": 1, "&&": 2, "===": 3, "==": 3, "!==": 3, "!=": 3, "+": 4}

    def __init__(self, tokens, start=0):
        self.tokens = tokens
        self.pos = start
        self.start = start
        self.depth = 0

    def peek(self, value=None):
        if self.pos >= len(self.tokens):
            return False if value is not None else None
        token = self.tokens[self.pos]
        return token.value == value if value is not None else token

    def take(self, value=None):
        token = self.peek()
        if token is None or (value is not None and token.value != value):
            raise _Unsupported("unexpected expression token")
        self.pos += 1
        if self.pos - self.start > _MAX_EXPRESSION_TOKENS:
            raise _Unsupported("expression token limit reached")
        return token

    def parse(self, minimum=0):
        self.depth += 1
        if self.depth > 100:
            raise _Unsupported("expression nesting limit reached")
        try:
            node = self.atom()
            while True:
                token = self.peek()
                op = token.value if token else None
                precedence = self._PRECEDENCE.get(op, -1)
                if precedence < minimum:
                    break
                self.take()
                node = ("binary", op, node, self.parse(precedence + 1))
            if minimum == 0 and self.peek("?"):
                self.take("?")
                yes = self.parse()
                self.take(":")
                node = ("conditional", node, yes, self.parse())
            return node
        finally:
            self.depth -= 1

    def atom(self):
        token = self.take()
        if token.kind in {"string", "number"}:
            node = ("literal", token.value)
        elif token.kind == "identifier":
            node = ("literal", {"true": True, "false": False, "null": None}[token.value]) if token.value in {"true", "false", "null"} else ("identifier", token.value)
        elif token.value == "(":
            node = self.parse()
            self.take(")")
        elif token.value == "{":
            entries = {}
            while not self.peek("}"):
                key = self.take()
                if key.kind not in {"number", "string", "identifier"}:
                    raise _Unsupported("nonliteral map key")
                self.take(":")
                value = self.take()
                if value.kind not in {"number", "string"}:
                    raise _Unsupported("nonliteral map value")
                entries[_js_string(key.value)] = value.value
                if not self.peek(","):
                    break
                self.take(",")
            self.take("}")
            node = ("map", entries)
        else:
            raise _Unsupported("unsupported expression")
        while self.peek("["):
            self.take("[")
            key = self.parse()
            self.take("]")
            node = ("lookup", node, key)
        return node


def _js_string(value):
    if value is _UNDEFINED:
        return "undefined"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _evaluate(node, parameter=None, chunk_id=None):
    kind = node[0]
    if kind == "literal":
        return node[1]
    if kind == "identifier":
        if node[1] == parameter:
            return chunk_id
        if node[1] == "undefined":
            return _UNDEFINED
        raise _Unsupported("unknown identifier")
    if kind == "map":
        return node[1]
    if kind == "lookup":
        source = _evaluate(node[1], parameter, chunk_id)
        if not isinstance(source, dict):
            raise _Unsupported("non-map lookup")
        return source.get(_js_string(_evaluate(node[2], parameter, chunk_id)), _UNDEFINED)
    if kind == "conditional":
        condition = _evaluate(node[1], parameter, chunk_id)
        return _evaluate(node[2] if condition is not _UNDEFINED and condition else node[3], parameter, chunk_id)
    if kind == "binary":
        op = node[1]
        left = _evaluate(node[2], parameter, chunk_id)
        truth = left is not _UNDEFINED and bool(left)
        if op == "||":
            return left if truth else _evaluate(node[3], parameter, chunk_id)
        if op == "&&":
            return _evaluate(node[3], parameter, chunk_id) if truth else left
        if op == "??":
            return _evaluate(node[3], parameter, chunk_id) if left is _UNDEFINED or left is None else left
        right = _evaluate(node[3], parameter, chunk_id)
        if op == "+":
            # An unknown map entry cannot establish a real dependency.
            if left is _UNDEFINED or right is _UNDEFINED:
                return _UNDEFINED
            if isinstance(left, str) or isinstance(right, str):
                left, right = _js_string(left), _js_string(right)
                if len(left) + len(right) > _MAX_URL:
                    raise _Unsupported("filename length limit reached")
                return left + right
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                return left + right
            raise _Unsupported("unsupported addition")
        if op in {"===", "==", "!==", "!="}:
            equal = type(left) is type(right) and left == right
            if op in {"==", "!="} and {type(left), type(right)} == {int, str}:
                equal = _js_string(left) == _js_string(right)
            return not equal if op in {"!==", "!="} else equal
    raise _Unsupported("unsupported operation")


def _declared_ids(node, parameter):
    result = set()
    kind = node[0]
    if kind == "map":
        result.update(int(key) if key.isdigit() else key for key in node[1])
    elif kind == "binary" and node[1] in {"===", "==", "!==", "!="}:
        left, right = node[2:]
        for variable, literal in ((left, right), (right, left)):
            if variable == ("identifier", parameter) and literal[0] == "literal" and isinstance(literal[1], (str, int)):
                result.add(literal[1])
    for child in node[1:]:
        if isinstance(child, tuple):
            result.update(_declared_ids(child, parameter))
    return result


def _function(tokens, start):
    parser = _Expression(tokens, start)
    if parser.peek("function"):
        parser.take()
        if parser.peek() and parser.peek().kind == "identifier":
            parser.take()
        parser.take("(")
        parameter = parser.take()
        parser.take(")")
        block = True
    else:
        paren = parser.peek("(")
        if paren:
            parser.take()
        parameter = parser.take()
        if paren:
            parser.take(")")
        parser.take("=>")
        block = parser.peek("{")
    if parameter.kind != "identifier":
        raise _Unsupported("unsupported filename function parameters")
    if block:
        parser.take("{")
        if parser.peek() and parser.peek().kind == "string" and parser.peek().value == "use strict":
            parser.take()
            parser.take(";")
        parser.take("return")
    node = parser.parse()
    if block:
        if parser.peek(";"):
            parser.take()
        parser.take("}")
    elif parser.peek() and parser.peek().value not in {",", ";", "}", ")"}:
        raise _Unsupported("unsupported filename function tail")
    return parameter.value, node


def _url(value, base, *, module=False):
    if not isinstance(value, str) or not value or len(value) > _MAX_URL:
        return None
    if any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value) or "\\" in value:
        return None
    if module and not value.startswith(("./", "../", "/", "http://", "https://")):
        return None  # Bare import specifiers require the page's import map.
    try:
        resolved = urlsplit(urljoin(base, value))
        if resolved.scheme not in {"http", "https"} or not resolved.netloc or resolved.username or resolved.password:
            return None
        return urlunsplit((resolved.scheme, resolved.netloc, resolved.path, resolved.query, ""))
    except ValueError:
        return None


def _with_deployment(url, script_url):
    """Next deployment pin only; never copy tokens or unrelated URL queries."""
    values = parse_qsl(urlsplit(script_url).query, keep_blank_values=True)
    deployment = next((value for key, value in values if key == "dpl" and value), None)
    parsed = urlsplit(url)
    query = parse_qsl(parsed.query, keep_blank_values=True)
    if deployment and not any(key == "dpl" for key, _ in query):
        query.append(("dpl", deployment))
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))
    return url


def _literal_array(tokens, start):
    parser = _Expression(tokens, start)
    parser.take("[")
    values = []
    while not parser.peek("]"):
        token = parser.take()
        if token.kind != "string":
            raise _Unsupported("nonliteral dependency array")
        values.append(token.value)
        if not parser.peek(","):
            break
        parser.take(",")
    parser.take("]")
    return values


def discover_dependencies(text, script_url, *, warnings=None, document_url=None):
    """Return known literal dependencies, without evaluating source JavaScript.

    ``warnings`` may be a list receiving unsupported-runtime diagnostics.
    ``document_url`` is optional; it is required for relative direct Worker URLs,
    whose actual browser base is the document, not the containing script. ESM
    imports and import.meta.url references always use ``script_url``.
    """
    if len(text) > _MAX_SOURCE:
        _warn(warnings, "JavaScript dependency scan skipped: source size limit reached.")
        return ()
    try:
        tokens = _tokens(text)
    except (_Unsupported, RecursionError) as error:
        _warn(warnings, "JavaScript dependency scan skipped: " + str(error))
        return ()
    result = {}
    public_paths = {}
    filename_functions = []

    def add(value, base=script_url, *, module=False, deployment=False):
        url = _url(value, base, module=module)
        if url:
            result[_with_deployment(url, script_url) if deployment else url] = None

    def at(index, value):
        return 0 <= index < len(tokens) and tokens[index].value == value

    def vite_url(value):
        if value.startswith(("/", "./", "../", "http://", "https://")):
            add(value)
        else:
            # Vite's generated table uses output-root-relative paths. Derive
            # that root only when its assets directory is visible in the URL.
            directory = value.split("/", 1)[0]
            script = urlsplit(script_url)
            marker = "/" + directory + "/"
            if "/" in value and marker in script.path:
                prefix = script.path.rsplit(marker, 1)[0] + "/"
                add(value, urlunsplit((script.scheme, script.netloc, prefix, "", "")))
            else:
                _warn(warnings, "Vite dependency table has no inferable output base; unresolved entries were skipped.")

    for index, token in enumerate(tokens):
        # Pair public path and loaders by the exact same runtime identifier.
        if token.kind == "identifier" and at(index + 1, ".") and index + 3 < len(tokens) and at(index + 3, "="):
            field = tokens[index + 2].value
            if field == "p":
                try:
                    parser = _Expression(tokens, index + 4)
                    node = parser.parse()
                    if parser.peek() and parser.peek().value not in {",", ";", "}", ")"}:
                        raise _Unsupported("dynamic public path")
                    value = _evaluate(node)
                    public_paths[token.value] = value if isinstance(value, str) else None
                except (_Unsupported, RecursionError):
                    public_paths[token.value] = None
            elif field in {"u", "miniCssF"}:
                filename_functions.append((token.value, field, index + 4))

        if token.value in {"import", "export"} and token.kind == "identifier" and not at(index - 1, "."):
            following = tokens[index + 1] if index + 1 < len(tokens) else None
            if following and token.value == "import" and following.kind == "string":
                add(following.value, module=True)
            elif following and token.value == "import" and following.value == "(":
                literal = tokens[index + 2] if index + 2 < len(tokens) else None
                if literal and literal.kind == "string" and (at(index + 3, ")") or at(index + 3, ",")):
                    add(literal.value, module=True)
                else:
                    _warn(warnings, "Dynamic import with a nonliteral target cannot be enumerated statically.")
            elif following and following.value != ".":
                # A bounded import/export declaration, not arbitrary strings.
                for cursor in range(index + 1, min(index + 200, len(tokens) - 1)):
                    if at(cursor, ";") or at(cursor, "="):
                        break
                    if at(cursor, "from") and tokens[cursor + 1].kind == "string":
                        add(tokens[cursor + 1].value, module=True)
                        break

        if token.kind == "identifier" and token.value == "new" and index + 3 < len(tokens) and at(index + 2, "("):
            constructor = tokens[index + 1].value
            literal = tokens[index + 3]
            if constructor == "URL" and literal.kind == "string" and at(index + 4, ","):
                tail = [t.value for t in tokens[index + 5:index + 11]]
                if tail == ["import", ".", "meta", ".", "url", ")"]:
                    add(literal.value)
            elif constructor in {"Worker", "SharedWorker"} and literal.kind == "string" and (at(index + 4, ",") or at(index + 4, ")")):
                if document_url or literal.value.startswith(("/", "http://", "https://")):
                    add(literal.value, document_url or script_url)
                else:
                    _warn(warnings, "Relative Worker URL requires the document URL; it was not guessed from the script directory.")

        if token.value == "__vite__mapDeps" and token.kind == "identifier" and at(index + 1, "="):
            # Match the conventional helper's cached literal array, never a
            # random object/array that merely happens to contain file names.
            end = index + 2
            while end < min(index + 40_000, len(tokens)) and not at(end, ";"):
                end += 1
            section = tokens[index:end]
            if not any(t.value == "=>" for t in section) or not any(t.value == "map" for t in section):
                continue
            for cursor in range(index + 2, end - 3):
                if at(cursor, ".") and at(cursor + 1, "f") and at(cursor + 2, "=") and at(cursor + 3, "["):
                    try:
                        for value in _literal_array(tokens, cursor + 3):
                            vite_url(value)
                    except _Unsupported:
                        _warn(warnings, "Vite dependency table contains nonliteral entries and was skipped.")
                    break

    for runtime, field, start in filename_functions:
        try:
            parameter, node = _function(tokens, start)
            ids = _declared_ids(node, parameter)
            if len(ids) > _MAX_IDS:
                raise _Unsupported("chunk-ID limit reached")
            if not ids:
                # Literal filename functions (common for the sole CSS chunk).
                value = _evaluate(node)
                ids = {None} if isinstance(value, str) else set()
                if not ids:
                    raise _Unsupported("chunk IDs are not statically declared")
            filenames = []
            for chunk_id in sorted(ids, key=str):
                value = _evaluate(node, parameter, chunk_id)
                extension = ".css" if field == "miniCssF" else (".js", ".mjs")
                if isinstance(value, str) and urlsplit(value).path.endswith(extension):
                    filenames.append(value)
        except (_Unsupported, ValueError, RecursionError) as error:
            # .u is a common property in minified libraries. A failed parse
            # alone is not evidence that a random object's method is Webpack.
            if runtime in public_paths:
                _warn(warnings, "Webpack " + runtime + "." + field + " was not fully resolved: " + str(error))
            continue
        if not filenames:
            continue
        public_path = public_paths.get(runtime)
        if public_path is None:
            _warn(warnings, "Webpack " + runtime + "." + field + " has no static publicPath; its generated URLs were skipped.")
            continue
        # Relative publicPath is document-relative. An absolute script URL alone
        # does not identify that document, so never invent a base for it.
        if not public_path.startswith(("/", "http://", "https://")) and not document_url:
            _warn(warnings, "Webpack " + runtime + "." + field + " has a relative publicPath but no document URL; its URLs were skipped.")
            continue
        for value in filenames:
            # Webpack concatenates publicPath and filename literally.
            # urljoin(publicPath, filename) would lose a non-slash
            # prefix or incorrectly reset a filename starting with /.
            add(public_path + value, document_url or script_url, deployment=True)
    return tuple(result)
