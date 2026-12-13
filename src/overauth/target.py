from __future__ import annotations

"""Local HTTP target executor with sessions, login, CSRF, and request scoping."""

from html.parser import HTMLParser
from http.cookiejar import CookieJar
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .sources import PLACEHOLDER_RE, _matches_discovered_route, _origin_key, _request_matches_route, _route_parameters_configured


SENSITIVE_HEADERS = {"authorization", "cookie", "set-cookie", "proxy-authorization"}




OBJECT_META_FIELDS = {"type", "owner_actor", "markers", "headers"}


OBJECT_SENSITIVE_FIELDS = {"secret", "password", "token"}


OBJECT_HIDDEN_FIELDS = OBJECT_META_FIELDS | OBJECT_SENSITIVE_FIELDS | {"original_values"}


class _FormParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("name"):
            self.fields.append({"name": attrs["name"], "value": attrs.get("value", "")})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Return redirect responses to the executor instead of issuing hidden requests."""
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None


class HttpTarget:
    def __init__(self, base_url, config, allow_hosts, excluded_prefixes,
                 max_requests=80, include_response_excerpts=False):
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("target URL must be an http(s) origin")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("target URL must not contain credentials, query parameters, or a fragment")
        if parsed.path not in ("", "/"):
            raise ValueError("target URL must be an origin without a path prefix")
        loopback = parsed.hostname in ("127.0.0.1", "localhost", "::1")
        if not loopback and parsed.hostname not in allow_hosts:
            raise ValueError("non-loopback targets require an explicit --allow-host entry")
        self.base_url = base_url.rstrip("/")
        self.origin = _origin_key(parsed)
        self.config = config
        self.excluded = tuple(x.rstrip("/") for x in excluded_prefixes)
        self.sessions, self.logged_in, self.log, self.csrf_tokens = {}, set(), [], {}
        self.max_requests = max_requests
        self.request_count = 0
        self.include_response_excerpts = include_response_excerpts
        self.allowed_routes = None

    def set_allowed_routes(self, routes):
        self.allowed_routes = list(routes)

    def _opener(self, actor):
        if actor not in self.sessions:
            jar = CookieJar()
            self.sessions[actor] = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(jar), _NoRedirect())
        return self.sessions[actor]

    def _actor(self, name):
        for actor in self.config.get("actors", []):
            if actor.get("name") == name:
                return actor
        raise ValueError(f"Unknown configured actor: {name}")

    def _raw(self, actor_name, method, path, body=None, content_type="form", headers=None,
             source="test", display_path=None):
        method = method.upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError(f"HTTP method blocked: {method}")
        if not path.startswith("/") or path.startswith("//") or "\\" in path:
            raise ValueError("request path must be a same-origin absolute path")
        parsed_path = urllib.parse.urlparse(path)
        if parsed_path.scheme or parsed_path.netloc or any(
                parsed_path.path == prefix or parsed_path.path.startswith(prefix + "/")
                for prefix in self.excluded):
            raise ValueError(f"path blocked by scope: {parsed_path.path}")
        if (source not in {"login_preflight", "login_submit", "csrf_preflight"}
                and self.allowed_routes is not None
                and not _matches_discovered_route(method, path, self.allowed_routes)):
            raise ValueError("request is outside the source-discovered route scope")
        if self.request_count >= self.max_requests:
            raise RuntimeError("HTTP request budget exhausted")
        self.request_count += 1
        actor = self._actor(actor_name)
        opener = self._opener(actor_name)
        blocked_headers = SENSITIVE_HEADERS | {"host", "content-length", "connection",
            "transfer-encoding", "proxy-connection", "te", "trailer", "upgrade"}
        blocked_actor_headers = blocked_headers - {"authorization", "cookie"}
        merged_headers = {str(k): str(v) for k, v in actor.get("headers", {}).items()
                          if str(k).lower() not in blocked_actor_headers}
        merged_headers.update({str(k): str(v) for k, v in (headers or {}).items()
                               if str(k).lower() not in blocked_headers})
        values = urllib.parse.urlencode(body or {}, doseq=True).encode() if content_type == "form" else None
        if content_type == "json" and body is not None:
            values = json.dumps(body, ensure_ascii=False).encode()
            merged_headers.setdefault("Content-Type", "application/json")
        if content_type == "form" and method != "GET":
            merged_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        url = self.base_url + path
        request = urllib.request.Request(url, data=values if method != "GET" else None,
                                         method=method, headers=merged_headers)
        started = time.monotonic()
        try:
            with opener.open(request, timeout=15) as response:
                status, final_url = response.status, response.geturl()
                raw = response.read(250_000).decode("utf-8", "replace")
                response_headers = dict(response.headers.items())
        except urllib.error.HTTPError as error:
            status, final_url = error.code, error.geturl()
            raw = error.read(250_000).decode("utf-8", "replace")
            response_headers = dict(error.headers.items())
        elapsed = round(time.monotonic() - started, 3)
        safe = self._redact_secrets(raw)
        if source in {"login_preflight", "login_submit", "csrf_preflight"}:
            safe = "[authentication preflight response omitted]"
        for object_data in self.config.get("objects", {}).values():
            for marker in object_data.get("markers", []):
                if marker:
                    safe = safe.replace(str(marker), "[SENSITIVE_MARKER]")
            for field, value in object_data.items():
                if field in OBJECT_HIDDEN_FIELDS:
                    continue
                if isinstance(value, (str, int, float)) and str(value):
                    safe = safe.replace(str(value), "[OBJECT_VALUE]")
        final_path = urllib.parse.urlparse(final_url).path
        redirect_path = None
        location = next((value for key, value in response_headers.items()
                         if key.lower() == "location"), None)
        if location and status in {301, 302, 303, 307, 308}:
            redirect_url = urllib.parse.urlparse(urllib.parse.urljoin(url, location))
            if _origin_key(redirect_url) == self.origin:
                redirect_path = redirect_url.path
        event = {"actor": actor_name, "method": method,
            "path_template": display_path or self._display_path(path),
            "status": status, "final_path": self._display_path(final_path),
            "redirect_path": self._display_path(redirect_path) if redirect_path else None,
            "elapsed_seconds": elapsed,
            "response_excerpt": safe[:1800] if self.include_response_excerpts else None,
            "source": source}
        self.log.append(event)
        return {"status": status, "body": raw, "safe_body": safe,
                "headers": response_headers, "final_path": final_path,
                "redirect_path": redirect_path, "elapsed": elapsed}

    @staticmethod
    def _redact_secrets(text):
        text = re.sub(r"(?i)(password|passwd|token|secret|api[_-]?key)(\s*[=:]\s*[\"']?)[^\s\"'<>]+",
                      r"\1\2[REDACTED]", text)
        return text

    def _display_path(self, path):
        parsed = urllib.parse.urlsplit(str(path))
        segments = parsed.path.split("/")
        for alias, data in self.config.get("objects", {}).items():
            for field, value in data.items():
                if field in OBJECT_HIDDEN_FIELDS or isinstance(value, (dict, list)):
                    continue
                if value not in (None, ""):
                    expected = str(value)
                    placeholder = "{{object:" + alias + "." + field + "}}"
                    segments = [placeholder if segment == expected
                                or urllib.parse.unquote(segment) == expected else segment
                                for segment in segments]
        return urllib.parse.urlunsplit(parsed._replace(path="/".join(segments)))

    def login(self, actor_name):
        if actor_name in self.logged_in:
            return
        actor = self._actor(actor_name)
        login = self.config.get("login")
        if not login:
            self.logged_in.add(actor_name)
            return
        path = login.get("path", "/login")
        opener = self._opener(actor_name)
        # Load login page first so cookie and hidden CSRF fields are actor-specific.
        page = self._raw(actor_name, "GET", path, source="login_preflight")
        parser = _FormParser()
        parser.feed(page["body"])
        fields = {str(k): self._resolve_text(v, actor=actor)
                  for k, v in login.get("fields", {}).items()}
        csrf = self.config.get("csrf", {})
        csrf_field = csrf.get("form_field")
        if csrf_field:
            self.csrf_tokens[actor_name] = next((item["value"] for item in parser.fields
                if item["name"] == csrf_field), "")
        if csrf_field and not fields.get(csrf_field):
            token = self.csrf_tokens.get(actor_name, "")
            if token:
                fields[csrf_field] = token
        headers = dict(actor.get("headers", {}))
        if csrf.get("header") and csrf_field:
            token = fields.get(csrf_field)
            if token:
                headers[csrf["header"]] = token
        content_type = login.get("content_type", "form")
        response = self._raw(actor_name, login.get("method", "POST"), path,
                             fields, content_type, headers, source="login_submit")
        status = response["status"]
        if status >= 400:
            raise RuntimeError(f"Login failed for configured actor {actor_name}: HTTP {status}")
        self.logged_in.add(actor_name)

    def _resolve_text(self, value, actor=None, objects=None, probe="", verification=None):
        if not isinstance(value, str):
            return value
        def replace(match):
            return str(self._resolve_placeholder(match.group(1), match.group(2),
                objects=objects, probe=probe, verification=verification))
        resolved = PLACEHOLDER_RE.sub(replace, value)
        if actor:
            resolved = resolved.replace("{{actor.username}}", str(actor.get("username", "")))
            resolved = resolved.replace("{{actor.password}}", str(actor.get("password", "")))
        return resolved

    def _resolve_placeholder(self, kind, expression, objects=None, probe="", verification=None):
        if kind == "probe":
            return probe
        if kind == "verify":
            current = verification
            for part in expression.split("."):
                current = current.get(part) if isinstance(current, dict) else None
            if current is None or isinstance(current, (dict, list, bool)):
                raise ValueError(f"Owner verification response has no scalar field: {expression}")
            return current
        alias, _, field = expression.partition(".")
        if kind == "object":
            current = (self.config.get("objects", {}) if objects is None else objects).get(alias, {})
        else:
            current = self.config.get("values", {}).get(alias, "")
        for part in field.split(".") if field else []:
            current = current.get(part) if isinstance(current, dict) else None
        return current if current is not None else ""

    def execute(self, request_spec, probe, source, verification=None):
        actor_name = request_spec.get("actor", "")
        if (self.allowed_routes is not None
                and not any(_request_matches_route(request_spec, route)
                            and _route_parameters_configured(request_spec.get("path", ""), route.get("path", ""))
                            for route in self.allowed_routes)):
            raise ValueError("request is outside the source-discovered route scope")
        self.login(actor_name)
        templates = [("path", request_spec.get("path", "")),
                     ("body", json.dumps(request_spec.get("body", {}), ensure_ascii=False)),
                     ("query", json.dumps(request_spec.get("query", {}), ensure_ascii=False))]
        for location, template in templates:
            for match in PLACEHOLDER_RE.finditer(template):
                kind, expression = match.group(1), match.group(2)
                if kind == "verify" and (source != "cleanup" or location != "body" or verification is None):
                    raise ValueError("Owner verification placeholders are only available in cleanup bodies")
                if kind == "object" and expression.partition(".")[2].split(".", 1)[0] in OBJECT_META_FIELDS | OBJECT_SENSITIVE_FIELDS:
                    raise ValueError(f"Non-data object field blocked as request placeholder: {expression}")
                if kind in {"object", "value"} and not self._resolve_text(match.group(0)):
                    raise ValueError(f"Unconfigured {kind} placeholder: {expression}")
                if kind == "verify":
                    self._resolve_text(match.group(0), verification=verification)
        path = self._resolve_text(request_spec.get("path", ""), probe=probe)
        # Encode configured object ids when used as path segments.
        for match in list(PLACEHOLDER_RE.finditer(request_spec.get("path", ""))):
            original = match.group(0)
            resolved = self._resolve_text(original, probe=probe)
            path = path.replace(resolved, urllib.parse.quote(resolved, safe=""), 1)
        body = self._resolve_value(request_spec.get("body", {}), probe, verification)
        query = self._resolve_value(request_spec.get("query", {}), probe, verification)
        headers = dict(request_spec.get("headers", {}))
        csrf = self.config.get("csrf", {})
        if request_spec.get("method", "GET").upper() in {"POST", "PUT", "PATCH", "DELETE"}:
            token = self.csrf_tokens.get(actor_name, "")
            if not token and csrf.get("discover_path"):
                discovered = self._raw(actor_name, "GET", csrf["discover_path"], source="csrf_preflight")
                parser = _FormParser()
                parser.feed(discovered["body"])
                token = next((item["value"] for item in parser.fields
                              if item["name"] == csrf.get("form_field")), "")
                self.csrf_tokens[actor_name] = token
            if token and csrf.get("form_field") and request_spec.get("content_type", "form") == "form":
                body.setdefault(csrf["form_field"], token)
            if token and csrf.get("header"):
                headers.setdefault(csrf["header"], token)
        if query and request_spec.get("method", "GET").upper() == "GET":
            suffix = urllib.parse.urlencode(query, doseq=True)
            path += ("&" if "?" in path else "?") + suffix
        return self._raw(actor_name, request_spec.get("method", "GET"), path, body,
                         request_spec.get("content_type", "form"), headers, source,
                         display_path=request_spec.get("path", path))

    def _resolve_value(self, value, probe, verification=None):
        if isinstance(value, dict):
            return {key: self._resolve_value(item, probe, verification) for key, item in value.items()}
        if isinstance(value, list):
            return [self._resolve_value(item, probe, verification) for item in value]
        if isinstance(value, str):
            match = PLACEHOLDER_RE.fullmatch(value)
            if match:
                resolved = self._resolve_placeholder(match.group(1), match.group(2),
                    probe=probe, verification=verification)
                if isinstance(resolved, (dict, list)):
                    raise ValueError("JSON request placeholders must resolve to scalar values")
                return resolved
        return self._resolve_text(value, probe=probe, verification=verification)


def _login_response(response, request):
    final_path = (response.get("redirect_path") or response.get("final_path", "")).lower()
    requested_path = request.get("path", "").lower()
    return (response["status"] in (301, 302, 303, 307, 308) and "login" in final_path) or (
        final_path.rstrip("/").endswith("/login") and not requested_path.rstrip("/").endswith("/login"))
