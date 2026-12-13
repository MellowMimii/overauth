from __future__ import annotations

"""Source and document loading, unit chunking, and deterministic route inventory."""

from pathlib import Path
import ast
import fnmatch
import json
import re
import urllib.parse



CODE_EXTS = {".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
             ".java", ".go", ".rb", ".php", ".cs", ".kt", ".swift", ".rs",
             ".scala", ".ex", ".exs", ".vue", ".svelte"}


API_SPEC_EXTS = {".yaml", ".yml", ".json"}


DEFAULT_IGNORED_DIRS = {".git", ".venv", "venv", "node_modules", "vendor", "dist",
    "build", "target", "coverage", "__pycache__", ".next", ".tox", "tests", "test",
    "fixtures", "fixture", "mocks", "mock", "examples", "docs"}


PLACEHOLDER_RE = re.compile(r"\{\{(object|value|probe|verify):([^{}]+)\}\}")
BUSINESS_DOC_EXTS = {".md", ".rst", ".txt", ".adoc"}


def load_sources(root, includes, excludes, redactions, max_files=180, max_file_bytes=180_000):
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Source root is not a directory: {root}")
    included, skipped = {}, []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        try:
            resolved_path = path.resolve(strict=True)
        except OSError:
            skipped.append(relative + " [unresolvable path]")
            continue
        if path.is_symlink() or not resolved_path.is_relative_to(root):
            skipped.append(relative + " [symlink outside source scope]")
            continue
        suffix = path.suffix.lower()
        is_api_spec = suffix in API_SPEC_EXTS and bool(
            re.search(r"(?:openapi|swagger|api[-_]?spec)", path.name, re.I))
        if suffix not in CODE_EXTS and not is_api_spec:
            continue
        pieces = set(Path(relative).parts[:-1])
        if pieces & DEFAULT_IGNORED_DIRS or path.name.startswith("."):
            skipped.append(relative)
            continue
        if includes and not any(fnmatch.fnmatch(relative, pattern) for pattern in includes):
            continue
        if any(fnmatch.fnmatch(relative, pattern) for pattern in excludes):
            skipped.append(relative)
            continue
        try:
            raw = resolved_path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            skipped.append(relative)
            continue
        if len(raw.encode()) > max_file_bytes:
            skipped.append(relative + " [over size limit]")
            continue
        safe = raw
        safe = re.sub(r"(?i)(-----BEGIN [A-Z ]*PRIVATE KEY-----)[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----)",
                      r"\1[REDACTED]\2", safe)
        safe = re.sub(r"(?i)(\b(?:secret|password|passwd|token|api[_-]?key|private[_-]?key|client[_-]?secret)\w*\s*=\s*)(['\"])[^'\"]*\2",
                      r"\1\2[REDACTED]\2", safe)
        if is_api_spec and suffix == ".json":
            try:
                parsed_spec = json.loads(raw)
            except (ValueError, TypeError):
                parsed_spec = None
            sensitive_keys = re.compile(r"(?:secret|password|passwd|token|api[_-]?key|private[_-]?key|client[_-]?secret)", re.I)
            def collect_sensitive_examples(value, in_sensitive=False):
                found = []
                if isinstance(value, dict):
                    for key, child in value.items():
                        key_sensitive = bool(sensitive_keys.search(str(key)))
                        if key_sensitive and isinstance(child, str):
                            found.append(child)
                        elif key_sensitive and isinstance(child, list):
                            found.extend(item for item in child if isinstance(item, str))
                        elif in_sensitive and str(key).lower() in {"example", "examples", "default", "const", "enum"}:
                            if isinstance(child, str):
                                found.append(child)
                            elif isinstance(child, list):
                                found.extend(item for item in child if isinstance(item, str))
                        else:
                            found.extend(collect_sensitive_examples(child, in_sensitive or key_sensitive))
                elif isinstance(value, list):
                    for child in value:
                        found.extend(collect_sensitive_examples(child, in_sensitive))
                return found
            if parsed_spec is not None:
                for value in sorted(set(collect_sensitive_examples(parsed_spec)), key=len, reverse=True):
                    if value:
                        safe = safe.replace(json.dumps(value, ensure_ascii=False), '"[REDACTED]"')
            safe = re.sub(r"(?i)([\"']?(?:secret|password|passwd|token|api[_-]?key|private[_-]?key|client[_-]?secret)\w*[\"']?\s*:\s*)(\"[^\"]*\"|'[^']*')",
                          r'\1"[REDACTED]"', safe)
        elif is_api_spec:
            safe = re.sub(r"(?im)^(\s*(?:secret|password|passwd|token|api[_-]?key|private[_-]?key|client[_-]?secret)\w*\s*:\s*)(\"[^\"]*\"|'[^']*'|[^,#}\r\n]+)",
                          r"\1[REDACTED]", safe)
            sensitive_indent = None
            yaml_lines = safe.splitlines()
            for index, line in enumerate(yaml_lines):
                indent = len(line) - len(line.lstrip(" "))
                if re.match(r"\s*(?:secret|password|passwd|token|api[_-]?key|private[_-]?key|client[_-]?secret)\w*\s*:", line, re.I):
                    sensitive_indent = indent
                elif sensitive_indent is not None and line.strip() and indent <= sensitive_indent:
                    sensitive_indent = None
                if sensitive_indent is not None and re.match(r"\s*example\s*:", line, re.I):
                    yaml_lines[index] = re.sub(r"(example\s*:\s*).+$", r"\1[REDACTED]", line, flags=re.I)
            safe = "\n".join(yaml_lines)
        for pattern in redactions:
            safe = re.sub(pattern, "[REDACTED]", safe)
        included[relative] = safe
        if len(included) >= max_files:
            skipped.append("[stopped after max-files limit]")
            break
    if not included:
        raise ValueError("No source files matched; check source root and include/exclude patterns")
    return root, included, skipped


def load_business_documents(root, includes, excludes, redactions,
                            max_files=80, max_file_bytes=100_000):
    """Load first-party project docs as separate business-intent evidence."""
    root = Path(root).expanduser().resolve()
    included, skipped = {}, []
    ignored_dirs = DEFAULT_IGNORED_DIRS - {"docs"}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in BUSINESS_DOC_EXTS:
            continue
        relative = path.relative_to(root).as_posix()
        try:
            resolved_path = path.resolve(strict=True)
        except OSError:
            skipped.append(relative + " [unresolvable path]")
            continue
        if path.is_symlink() or not resolved_path.is_relative_to(root):
            skipped.append(relative + " [symlink outside source scope]")
            continue
        parent_parts = Path(relative).parts[:-1]
        if (set(parent_parts) & ignored_dirs or any(part.startswith(".") for part in parent_parts)
                or path.name.startswith(".")):
            skipped.append(relative)
            continue
        if includes and not any(fnmatch.fnmatch(relative, pattern) for pattern in includes):
            continue
        if any(fnmatch.fnmatch(relative, pattern) for pattern in excludes):
            skipped.append(relative)
            continue
        try:
            raw = resolved_path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            skipped.append(relative + " [unreadable]")
            continue
        if len(raw.encode()) > max_file_bytes:
            skipped.append(relative + " [over size limit]")
            continue
        safe = re.sub(r"(?i)(-----BEGIN [A-Z ]*PRIVATE KEY-----)[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----)",
            r"\1[REDACTED]\2", raw)
        safe = re.sub(r"(?i)(\b(?:secret|password|passwd|token|api[_-]?key|private[_-]?key|client[_-]?secret)\w*\s*[:=]\s*)(['\"])[^'\"]*\2",
            r"\1\2[REDACTED]\2", safe)
        for pattern in redactions:
            safe = re.sub(pattern, "[REDACTED]", safe)
        included[relative] = safe
        if len(included) >= max_files:
            skipped.append("[stopped after business document limit]")
            break
    return included, skipped


def make_units(sources, max_chars=26000):
    units = []
    for file_name, source in sources.items():
        is_api_spec = Path(file_name).suffix.lower() in API_SPEC_EXTS and bool(
            re.search(r"(?:openapi|swagger|api[-_]?spec)", Path(file_name).name, re.I))
        if is_api_spec:
            # Keep OpenAPI source citations exact while sending compact route
            # records instead of large, repetitive schema and example blocks.
            lines = source.splitlines()
            for route in _openapi_route_inventory({file_name: source}):
                line_number = route["line"]
                quote = lines[line_number - 1].strip() if 0 < line_number <= len(lines) else route["quote"]
                unit_text = (f"{line_number}: {quote}\n"
                    f"deterministic OpenAPI route: {route['method']} {route['path']} "
                    f"operationId={route['handler']}")
                units.append({"id": f"{file_name}#route:{route['method']}:{route['path']}",
                    "file": file_name, "start_line": line_number, "source": unit_text})
            continue
        lines = source.splitlines()
        chunk, start, size = [], 1, 0
        for number, line in enumerate(lines, 1):
            if chunk and size + len(line) + 1 > max_chars:
                units.append({"id": f"{file_name}#L{start}-{number-1}", "file": file_name,
                              "start_line": start, "source": "\n".join(chunk)})
                chunk, start, size = [], number, 0
            chunk.append(f"{number}: {line}")
            size += len(line) + 1
        if chunk:
            units.append({"id": f"{file_name}#L{start}-{len(lines)}", "file": file_name,
                          "start_line": start, "source": "\n".join(chunk)})
    return units


def _citation_valid(citation, sources):
    file_name, line, quote = citation.get("file"), citation.get("line"), citation.get("quote", "").strip()
    lines = sources.get(file_name, "").splitlines()
    return isinstance(line, int) and 1 <= line <= len(lines) and bool(quote) and quote in lines[line - 1]


def _python_route_inventory(sources):
    """Deterministically supplement Flask/FastAPI decorators the LLM may omit."""
    inventory = []
    for file_name, source in sources.items():
        if not file_name.endswith(".py"):
            continue
        try:
            tree = ast.parse(source, filename=file_name)
        except SyntaxError:
            continue
        prefixes = {}
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)) or not isinstance(node.value, ast.Call):
                continue
            call = node.value
            call_name = call.func.id if isinstance(call.func, ast.Name) else ""
            if call_name not in {"Blueprint", "APIRouter"}:
                continue
            key = "url_prefix" if call_name == "Blueprint" else "prefix"
            prefix = next((_safe_literal(k.value) for k in call.keywords if k.arg == key), "") or ""
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    prefixes[target.id] = prefix.rstrip("/")
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
                    continue
                route_method = decorator.func.attr.lower()
                if route_method not in {"route", "api_route", "get", "post", "put", "patch", "delete"}:
                    continue
                base = decorator.func.value
                base_name = base.id if isinstance(base, ast.Name) else ""
                route = next((_safe_literal(arg) for arg in decorator.args
                              if isinstance(arg, ast.Constant) and isinstance(arg.value, str)), None)
                if not isinstance(route, str):
                    continue
                prefix = prefixes.get(base_name, "")
                path = (prefix + "/" + route.lstrip("/")) if prefix else "/" + route.lstrip("/")
                path = path.rstrip("/") or "/"
                methods = ["GET"]
                if route_method in {"get", "post", "put", "patch", "delete"}:
                    methods = [route_method.upper()]
                else:
                    method_node = next((kw.value for kw in decorator.keywords
                                        if kw.arg == "methods"), None)
                    method_values = _safe_literal(method_node) if method_node is not None else None
                    if isinstance(method_values, (list, tuple, set)):
                        methods = sorted({str(x).upper() for x in method_values})
                line = getattr(decorator, "lineno", node.lineno)
                lines = source.splitlines()
                quote = lines[line - 1].strip() if 0 < line <= len(lines) else ""
                end_line = getattr(node, "end_lineno", node.lineno)
                body = "\n".join(lines[node.lineno - 1:end_line]).lower()
                decorator_source = " ".join(ast.get_source_segment(source, item) or ""
                                              for item in node.decorator_list).lower()
                has_object_param = bool(re.search(r"<[^>]+>", path))
                permission_tokens = ("_can_view(", "_can_edit(",
                    "role_at_least(", "role_required(", "authorize(", "check_permission(",
                    "can_access(", "permission_required(")
                tenant_tokens = ("membership(", "org_id ==", "tenant_id ==",
                    "organization_id ==", "role_at_least(", "role_required(")
                query_position = min([pos for token in (".execute(", "query(", "find_one(", "find(")
                                     if (pos := body.find(token)) >= 0] or [len(body) + 1])
                user_tenant_input = bool(re.search(
                    r"request\.(?:args|form|query_params|json).*?(?:org|tenant|workspace|account)_?id", body))
                heuristic_priority, heuristic_reason = 0, ""
                if has_object_param and any(token in body for token in (".execute(", "_service(", "find_one(", "find(")):
                    effective_guard = "role_required(" in decorator_source or "permission_required(" in decorator_source
                    body_lines = body.splitlines()
                    for index, current in enumerate(body_lines):
                        if not re.search(r"^\s*if\b", current):
                            continue
                        guarded = any(token in current for token in
                            ("_can_view(", "_can_edit(", "owner_user_id", "owner_id", "created_by",
                             "membership(", "role_at_least(", "authorize(", "check_permission("))
                        near = " ".join(body_lines[index:index + 3])
                        if guarded and re.search(r"\b(abort|raise|return)\b", near):
                            effective_guard = True
                            break
                    if not effective_guard:
                        heuristic_priority = 90
                        heuristic_reason = "Object identifier comes from the route, but no owner/permission check appears before the response."
                if user_tenant_input and query_position < len(body):
                    guard_positions = [body.find(token) for token in tenant_tokens
                                       if body.find(token) >= 0]
                    if not guard_positions or min(guard_positions) > query_position:
                        heuristic_priority = max(heuristic_priority, 100)
                        heuristic_reason = "A tenant identifier is request-controlled and the data query precedes any visible tenant membership guard."
                if any(m in {"POST", "PUT", "PATCH", "DELETE"} for m in methods) and "membership(" in body:
                    has_owner_guard = bool(re.search(r"if[^\n]*(?:owner_user_id|owner_id)[^\n]*(?:!=|==)", body))
                    has_role_guard = any(token in body for token in ("role_required(", "role_at_least("))
                    if not has_owner_guard and not has_role_guard and has_object_param:
                        heuristic_priority = max(heuristic_priority, 65)
                        heuristic_reason = "The mutation checks organization membership but shows no owner or role requirement."
                for method in methods:
                    inventory.append({"file": file_name, "method": method, "path": path,
                        "handler": node.name, "line": line, "quote": quote,
                        "heuristic_priority": heuristic_priority,
                        "heuristic_reason": heuristic_reason})
    return inventory


def _openapi_route_inventory(sources):
    """Read route/method pairs from narrowly selected OpenAPI/Swagger files."""
    inventory = []
    methods = {"get", "post", "put", "patch", "delete", "head", "options"}
    for file_name, source in sources.items():
        if Path(file_name).suffix.lower() not in API_SPEC_EXTS or not re.search(
                r"(?:openapi|swagger|api[-_]?spec)", file_name, re.I):
            continue
        parsed = None
        if Path(file_name).suffix.lower() == ".json":
            try:
                parsed = json.loads(source)
            except (ValueError, TypeError):
                parsed = None
        if isinstance(parsed, dict):
            paths = parsed.get("paths", {})
            source_lines = source.splitlines()
            for path, operations in paths.items() if isinstance(paths, dict) else []:
                if not isinstance(operations, dict):
                    continue
                encoded_path = json.dumps(str(path), ensure_ascii=False)
                line_number = next((index for index, line in enumerate(source_lines, 1)
                                    if encoded_path in line), 1)
                for method, operation in operations.items():
                    if method.lower() not in methods or not isinstance(operation, dict):
                        continue
                    handler = str(operation.get("operationId", "")).rsplit(".", 1)[-1]
                    inventory.append({"file": file_name, "method": method.upper(),
                        "path": str(path), "handler": handler, "line": line_number,
                        "quote": str(path),
                        "heuristic_priority": 0, "heuristic_reason": ""})
            continue

        # A restricted indentation reader avoids importing a YAML dependency or
        # interpreting arbitrary YAML tags from application repositories.
        path_name, path_line, current_method, handler = None, None, None, ""
        lines = source.splitlines()
        def flush_yaml_operation():
            if not (path_name and current_method):
                return
            inventory.append({"file": file_name, "method": current_method,
                "path": path_name, "handler": handler, "line": path_line,
                "quote": lines[path_line - 1].strip(),
                "heuristic_priority": 0, "heuristic_reason": ""})
        for number, line in enumerate(lines, 1):
            path_match = re.match(r"^ {2}(['\"]?)(/[^'\"#]*?)\1:\s*(?:#.*)?$", line)
            if path_match:
                flush_yaml_operation()
                path_name, path_line, current_method = path_match.group(2).strip(), number, None
                continue
            method_match = re.match(r"^ {4}(get|post|put|patch|delete|head|options):\s*(?:#.*)?$", line, re.I)
            if method_match and path_name:
                flush_yaml_operation()
                current_method = method_match.group(1).upper()
                handler = ""
                continue
            if current_method and path_name:
                operation_match = re.match(r"^\s{6,}operationId:\s*['\"]?([^'\"#\s]+)['\"]?\s*(?:#.*)?$", line)
                if operation_match:
                    handler = operation_match.group(1).rsplit(".", 1)[-1]
        flush_yaml_operation()
    deduped, seen = [], set()
    for item in inventory:
        signature = item["method"], item["path"], item["handler"]
        if signature not in seen:
            deduped.append(item)
            seen.add(signature)
    return deduped


def _safe_literal(node):
    if node is None:
        return None
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError):
        return None


def _stable_endpoint_id(file_name, method, path, handler):
    raw = f"{file_name}:{method}:{path}:{handler}"
    return re.sub(r"[^A-Za-z0-9_.:-]", "_", raw)[:100]


def _route_shape(path):
    value = urllib.parse.urlsplit(str(path)).path
    value = re.sub(r"\{\{(?:object|value|probe):[^{}]+\}\}", "{}", value)
    value = re.sub(r"<[^<>]+>", "{}", value)
    value = re.sub(r":([A-Za-z_][A-Za-z0-9_]*)", "{}", value)
    value = re.sub(r"\{[^{}]+\}", "{}", value)
    value = re.sub(r"/{2,}", "/", value)
    return value.rstrip("/") or "/"


def _route_pattern(path):
    """Compile common Flask/FastAPI/Express route parameters into a path matcher."""
    value = urllib.parse.urlsplit(str(path)).path
    token = re.compile(r"\{([^{}]+)\}|<([^<>]+)>|:([A-Za-z_][A-Za-z0-9_]*)")
    parts, end = [], 0
    for match in token.finditer(value):
        parts.append(re.escape(value[end:match.start()]))
        name = next(group for group in match.groups() if group is not None)
        parts.append(".+" if name.startswith("*") or name.endswith("...") else "[^/]+")
        end = match.end()
    parts.append(re.escape(value[end:]))
    pattern = "".join(parts).rstrip("/") or "/"
    return re.compile("^" + pattern + "/?$")


def _request_matches_route(request_spec, route):
    return (request_spec.get("method", "GET").upper() == route.get("method", "GET").upper()
            and _route_shape(request_spec.get("path", "")) == _route_shape(route.get("path", "")))


def _route_parameters_configured(request_path, route_path):
    """Require configured placeholders for every dynamic path segment."""
    request_segments = urllib.parse.urlsplit(str(request_path)).path.split("/")
    route_segments = urllib.parse.urlsplit(str(route_path)).path.split("/")
    if len(request_segments) != len(route_segments):
        return False
    parameter = re.compile(r"\{[^{}]+\}|<[^<>]+>|:[A-Za-z_][A-Za-z0-9_]*")
    return all(not parameter.search(route_segment) or PLACEHOLDER_RE.search(request_segment)
               for request_segment, route_segment in zip(request_segments, route_segments))


def _matches_discovered_route(method, path, routes):
    actual_path = urllib.parse.urlsplit(str(path)).path
    return any(method.upper() == route.get("method", "GET").upper()
               and _route_pattern(route.get("path", "")).match(actual_path)
               for route in routes)


def _origin_key(parsed):
    scheme = (parsed.scheme or "").lower()
    hostname = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80 if scheme == "http" else None
    return scheme, hostname, port


def _resource_name(value):
    """Normalize a resource noun without losing meaningful suffixes."""
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(value or ""))
    value = value.lower().replace("-", "_").replace(" ", "_")
    value = value.rsplit("/", 1)[-1].rsplit("::", 1)[-1]
    return value


def _plural_resource_name(value):
    last = value.rsplit("_", 1)[-1]
    if last.endswith("y") and len(last) > 1 and last[-2] not in "aeiou":
        return value[:-1] + "ies"
    if last.endswith(("s", "x", "z", "ch", "sh")):
        return value + "es"
    return value + "s"


def _path_parameter_segments(path):
    """Return each dynamic route parameter and its parent resource segment."""
    path = str(path or "").split(" (", 1)[0]
    segments = urllib.parse.urlsplit(path).path.strip("/").split("/")
    parameter = re.compile(r"^(?:\{([^{}]+)\}|<([^<>]+)>|:([A-Za-z_][A-Za-z0-9_]*))$")
    bound = []
    for index, segment in enumerate(segments):
        match = parameter.fullmatch(segment)
        if match and index:
            name = next(group for group in match.groups() if group is not None)
            bound.append((name, index, _resource_name(segments[index - 1])))
    return segments, bound


def _object_resource_names(object_data, alias):
    value = object_data.get("type") or alias
    normalized = _resource_name(value)
    return {normalized} if normalized else set()


def _route_object_parameter(endpoint, object_data, alias):
    """Find a path ID bound to this object type by an exact resource segment."""
    _, bound = _path_parameter_segments(endpoint.get("path", ""))
    names = _object_resource_names(object_data, alias)
    route_resources = {form for name in names for form in (name, _plural_resource_name(name))}
    matches = [(name, index) for name, index, resource in bound if resource in route_resources]
    return matches[0] if len(matches) == 1 else None


def _request_uses_object_id(endpoint, request, object_data, alias):
    """Check that the route's matching ID segment uses this configured object's ID."""
    match = _route_object_parameter(endpoint, object_data, alias)
    if not match:
        return False
    _, index = match
    route_segments, _ = _path_parameter_segments(endpoint.get("path", ""))
    request_segments = urllib.parse.urlsplit(str(request.get("path", ""))).path.strip("/").split("/")
    if index >= len(route_segments) or index >= len(request_segments):
        return False
    placeholder = PLACEHOLDER_RE.fullmatch(request_segments[index])
    return bool(placeholder and placeholder.group(1) == "object"
                and placeholder.group(2).split(".", 1)[0] == alias
                and placeholder.group(2).split(".", 1)[1:] == ["id"]
                and object_data.get("id") not in (None, ""))


def _route_object_compatible(endpoint, object_data, alias):
    """Accept an object alias only when a route ID follows its exact resource noun."""
    return _route_object_parameter(endpoint, object_data, alias) is not None
