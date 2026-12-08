"""Verify the agypo plugin manifest, skill frontmatter, and local Markdown links."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import html
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Iterator
from urllib.parse import unquote


def _load_release_module():
    module_name = "_agypo_deploy_release"
    existing = sys.modules.get(module_name)
    if existing is not None:
        return existing
    release_path = Path(__file__).resolve().parents[1] / "deploy" / "release.py"
    spec = importlib.util.spec_from_file_location(module_name, release_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load release module from {release_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


_release = _load_release_module()
FrontmatterError = _release.FrontmatterError
extract_frontmatter_text = _release.extract_frontmatter_text
parse_yaml_frontmatter = _release.parse_yaml_frontmatter

_RUBY_TYPED_YAML_BATCH_SCRIPT = r"""
require "yaml"
require "json"
require "date"
require "time"

def check_no_duplicate_keys(node)
  return if node.nil?
  if node.is_a?(Psych::Nodes::Mapping)
    seen = {}
    node.children.each_slice(2) do |k, v|
      if k.is_a?(Psych::Nodes::Scalar)
        if seen.key?(k.value)
          raise Psych::SyntaxError.new("", 0, 0, 0, "duplicate key #{k.value.inspect}", "")
        end
        seen[k.value] = true
      end
      check_no_duplicate_keys(v)
    end
  elsif node.respond_to?(:children) && node.children
    node.children.each { |c| check_no_duplicate_keys(c) }
  end
end

def safe_utf8(str)
  s = str.to_s
  if s.encoding == Encoding::ASCII_8BIT || !s.valid_encoding?
    s.encode("UTF-8", invalid: :replace, undef: :replace, replace: "?")
  else
    s
  end
end

def sanitize_for_json(obj)
  case obj
  when Hash
    out = {}
    obj.each { |k, v| out[safe_utf8(k)] = sanitize_for_json(v) }
    out
  when Array
    obj.map { |v| sanitize_for_json(v) }
  when Date, Time
    obj.iso8601
  when Float
    obj.finite? ? obj : obj.to_s
  when String
    safe_utf8(obj)
  when Integer, TrueClass, FalseClass, NilClass
    obj
  else
    safe_utf8(obj)
  end
end

SAFE_LOAD_USES_KW = YAML.method(:safe_load).parameters.any? { |kind, _| kind == :key }

def safe_load_yaml(text)
  if SAFE_LOAD_USES_KW
    YAML.safe_load(text, permitted_classes: [Date, Time], aliases: false)
  else
    YAML.safe_load(text, [Date, Time], [], false)
  end
end

payload = JSON.parse(STDIN.read)
results = {}

payload.each do |key, text|
  begin
    stream = Psych.parse_stream(text)
    if stream.children.length > 1
      results[key] = { "ok" => false, "error" => "Frontmatter must contain a single YAML document" }
      next
    end
    check_no_duplicate_keys(stream.children.first)
    loaded = safe_load_yaml(text)
    if loaded.nil?
      results[key] = { "ok" => true, "data" => {}, "string_keys" => [] }
    elsif !loaded.is_a?(Hash)
      results[key] = { "ok" => false, "error" => "Frontmatter must be a YAML mapping" }
    else
      string_keys = loaded.each_with_object([]) do |(k, v), acc|
        if k.is_a?(String) && v.is_a?(String) && v.encoding != Encoding::ASCII_8BIT
          acc << safe_utf8(k)
        end
      end
      sanitized = sanitize_for_json(loaded)
      JSON.generate(sanitized)
      results[key] = { "ok" => true, "data" => sanitized, "string_keys" => string_keys }
    end
  rescue Exception => e
    results[key] = { "ok" => false, "error" => safe_utf8(e.message).strip }
  end
end

STDOUT.write(JSON.generate(results))
"""


def _parse_frontmatter_batch_with_types(
    frontmatters: dict[str, str],
) -> dict[str, tuple[dict[str, Any] | None, set[str], str | None]]:
    if not frontmatters:
        return {}
    ruby_bin = _release._find_ruby_binary()
    proc = subprocess.run(
        [ruby_bin, "--disable=gems,rubyopt", "-e", _RUBY_TYPED_YAML_BATCH_SCRIPT],
        input=json.dumps(frontmatters),
        env=_release._sanitized_ruby_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"YAML validator exited {proc.returncode}: {proc.stderr.strip()}")
    parsed = json.loads(proc.stdout)
    results: dict[str, tuple[dict[str, Any] | None, set[str], str | None]] = {}
    for key in frontmatters:
        entry = parsed.get(key)
        if not isinstance(entry, dict):
            results[key] = (None, set(), "YAML validator returned no result")
        elif entry.get("ok"):
            string_keys = set(entry.get("string_keys") or [])
            results[key] = (entry.get("data", {}), string_keys, None)
        else:
            results[key] = (None, set(), str(entry.get("error") or "Invalid YAML frontmatter"))
    return results


@dataclass(frozen=True)
class VerificationIssue:
    category: str
    path: str
    message: str


@dataclass(frozen=True)
class VerificationReport:
    skill_count: int
    link_count: int
    issues: tuple[VerificationIssue, ...]

    @property
    def ok(self) -> bool:
        return not self.issues


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


_PATH_KEYS = {
    "skills", "rules", "hooks", "agents", "commands", "mcpServers",
    "entrypoint", "main", "icon", "logo", "readme",
}
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


def _manifest_paths(value: Any, key: str = "", location: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for field, child in value.items():
            if field != "suggestedPrompts":
                yield from _manifest_paths(child, field, f"{location}.{field}" if location else field)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _manifest_paths(child, key, f"{location}[{index}]")
    elif isinstance(value, str) and not _SCHEME.match(value):
        license_path = key == "license" and (
            "/" in value
            or value.lower().startswith(("license", "copying"))
            or value.lower().endswith((".txt", ".md"))
        )
        if value.startswith(("./", "../")) or key in _PATH_KEYS or license_path:
            yield location, value


def _path_error(root: Path, base: Path, target: str, *, kind: str) -> str | None:
    try:
        path = (base / target).resolve()
        if not path.is_relative_to(root):
            return f"{target!r} resolves outside the repository"
        if kind == "directory":
            exists = path.is_dir()
        elif kind == "file":
            exists = path.is_file()
        else:
            exists = bool(target.strip()) and path.exists()
        if not exists:
            return f"Expected {kind} at {target!r}"
    except (OSError, ValueError, RuntimeError) as exc:
        return f"Cannot resolve {target!r}: {exc}"
    return None


def _invalid_json_constant(token: str) -> Any:
    raise ValueError(f"Invalid JSON constant {token}")


def verify_plugin_manifest(repo_root: Path) -> list[VerificationIssue]:
    def issue(message: str) -> VerificationIssue:
        return VerificationIssue("plugin-manifest", "plugin.json", message)

    root = repo_root.resolve()
    manifest = root / "plugin.json"
    if not manifest.is_file():
        return [issue("Expected a regular file")]
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"), parse_constant=_invalid_json_constant)
    except (OSError, ValueError, RecursionError) as exc:
        return [issue(f"Cannot read UTF-8 JSON: {exc}")]
    if not isinstance(data, dict):
        return [issue("Expected a JSON object")]

    fields = ["name", "description"]
    if "version" in data:
        fields.append("version")
    issues = [issue(f"{field} must be a non-empty string") for field in fields if not _nonempty(data.get(field))]
    prompts = data.get("suggestedPrompts", [])
    if not isinstance(prompts, list) or not all(_nonempty(prompt) for prompt in prompts):
        issues.append(issue("suggestedPrompts must be a list of non-empty strings"))
    for location, target in _manifest_paths(data):
        error = _path_error(root, root, target, kind="path")
        if error:
            issues.append(issue(f"{location}: {error}"))
    return issues


def _only_ds_store(directory: Path) -> bool:
    found = False
    for path in directory.rglob("*"):
        if path.is_symlink():
            return False
        if path.name == ".DS_Store" and path.is_file():
            found = True
        elif not path.is_dir():
            return False
    return found


def verify_skills_frontmatter(repo_root: Path) -> tuple[int, list[VerificationIssue]]:
    def issue(path: Path, message: str) -> VerificationIssue:
        return VerificationIssue("skills-frontmatter", path.relative_to(repo_root).as_posix(), message)

    skills = repo_root / "skills"
    try:
        directories = sorted(skills.iterdir())
    except OSError as exc:
        return 0, [issue(skills, f"Cannot list skill directories: {exc}")]

    issues: list[VerificationIssue] = []
    frontmatters: dict[str, str] = {}
    pending: list[tuple[Path, Path, str]] = []
    count = 0
    for directory in directories:
        if directory.name == ".DS_Store":
            continue
        if not directory.is_dir():
            issues.append(issue(directory, "Unexpected non-directory entry in skills/"))
            continue
        doc = directory / "SKILL.md"
        has_doc = doc.is_file()
        if not has_doc and _only_ds_store(directory):
            continue
        count += 1
        if not has_doc:
            issues.append(issue(doc, "Expected a regular file"))
            continue
        try:
            fm_text = extract_frontmatter_text(doc.read_bytes())
        except (OSError, FrontmatterError) as exc:
            issues.append(issue(doc, str(exc)))
            continue
        rel = doc.relative_to(repo_root).as_posix()
        frontmatters[rel] = fm_text
        pending.append((directory, doc, rel))

    parsed_batch = _parse_frontmatter_batch_with_types(frontmatters)
    names: dict[str, str] = {}
    for directory, doc, rel in pending:
        metadata, string_keys, err = parsed_batch[rel]
        if err is not None or metadata is None:
            issues.append(issue(doc, err or "Invalid YAML frontmatter"))
            continue
        name = metadata.get("name")
        if "name" not in string_keys or not _nonempty(name):
            issues.append(issue(doc, "name must be a non-empty string"))
        else:
            if name != directory.name:
                issues.append(issue(doc, f"name {name!r} must match directory {directory.name!r}"))
            if name in names:
                issues.append(issue(doc, f"Duplicate name {name!r}, also used in skills/{names[name]}"))
            names[name] = directory.name
        if "description" not in string_keys or not _nonempty(metadata.get("description")):
            issues.append(issue(doc, "description must be a non-empty string"))

    if not count:
        issues.append(issue(skills, "Expected at least one skill directory"))
    return count, issues


_BQ_PREFIX = r"(?: {0,3}> ?)*"
_LIST_MARKER = re.compile(r"^( *)([-+*]|\d{1,9}[.)])(?:[ \t]+|$)")
_OPT_WS = r"[ \t]*(?:\n[ \t]*)?"
_TITLE = r'''(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\))'''
_LINK_END = re.compile(rf"(?:(?:[ \t]+|[ \t]*\n[ \t]*){_TITLE})?{_OPT_WS}\)")
_REF_HEAD = re.compile(rf"{_BQ_PREFIX} {{0,3}}\[((?:[^\[\]\\]|\\.)+)\]:[ \t]*(?:\n{_BQ_PREFIX}[ \t]*)?")
_REF_TITLE_TAIL = re.compile(rf"(?:(?:[ \t]+|[ \t]*\n{_BQ_PREFIX}[ \t]*){_TITLE})?[ \t]*(?=\n|$)")
_DEST_UNESCAPE = re.compile(
    r"\\([^\w\s])|(&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});)"
)


def _normalize_relative_target(target: str) -> str | None:
    decoded = _DEST_UNESCAPE.sub(
        lambda m: m[1] if m[1] is not None else html.unescape(m[2]),
        target,
    )
    raw_path = re.split(r"[?#]", decoded, maxsplit=1)[0]
    if raw_path and not raw_path.startswith("/") and not _SCHEME.match(raw_path):
        return unquote(raw_path)
    return None


def _destination(text: str, start: int) -> tuple[str, int] | None:
    """Read an inline link destination and optional title up to its closing paren."""
    pos = start
    ws = re.match(_OPT_WS, text[pos:])
    if ws:
        pos += ws.end()
    if text.startswith("<", pos):
        angle = re.match(r"<((?:\\.|[^<>\\\n])*)>", text[pos:])
        if not angle:
            return None
        target = angle[1]
        pos += angle.end()
    else:
        dest_start = pos
        depth = 0
        while pos < len(text) and not text[pos].isspace():
            char = text[pos]
            if char == "(":
                depth += 1
            elif char == ")":
                if not depth:
                    break
                depth -= 1
            elif char == "\\" and pos + 1 < len(text):
                pos += 1
            pos += 1
        if depth:
            return None
        target = text[dest_start:pos]
    end = _LINK_END.match(text, pos)
    if not end:
        return None
    return target, end.end()


def _ref_definition(text: str, start: int) -> tuple[str, str, int] | None:
    """Read a CommonMark link reference definition at line start."""
    head = _REF_HEAD.match(text, start)
    if not head:
        return None
    label = " ".join(head[1].strip().split()).casefold()
    if not label:
        return None
    pos = head.end()
    if text.startswith("<", pos):
        angle = re.match(r"<((?:\\.|[^<>\\\n])*)>", text[pos:])
        if not angle:
            return None
        target = angle[1]
        pos += angle.end()
    else:
        dest_start = pos
        while pos < len(text) and not text[pos].isspace() and text[pos] not in "<>":
            if text[pos] == "\\" and pos + 1 < len(text) and text[pos + 1] != "\n":
                pos += 1
            pos += 1
        if pos == dest_start:
            return None
        target = text[dest_start:pos]
    tail = _REF_TITLE_TAIL.match(text, pos)
    if not tail:
        return None
    return label, target, tail.end()


def _match_code_span_in_block(text: str, start: int, block_end: int) -> int | None:
    tick_end = start
    while tick_end < block_end and text[tick_end] == "`":
        tick_end += 1
    ticks = tick_end - start
    pos = tick_end
    while pos < block_end:
        if text[pos] == "`":
            close_end = pos
            while close_end < block_end and text[close_end] == "`":
                close_end += 1
            if close_end - pos == ticks:
                return close_end
            pos = close_end
        else:
            pos += 1
    return None


def _mask_spaces(segment: str) -> str:
    return re.sub(r"[^\n]", " ", segment)


def _leading_columns(line: str) -> int:
    cols = 0
    for ch in line:
        if ch == " ":
            cols += 1
        elif ch == "\t":
            cols += 4 - (cols % 4)
        else:
            break
    return cols


def _strip_blockquote_prefix(line: str) -> str:
    return re.sub(rf"^{_BQ_PREFIX}", "", line)


def _blockquote_depth(line: str) -> int:
    pos = 0
    depth = 0
    while True:
        match = re.match(r" {0,3}> ?", line[pos:])
        if not match:
            return depth
        depth += 1
        pos += match.end()


def _strip_leading_columns(line: str, max_cols: int) -> str:
    cols = 0
    idx = 0
    while idx < len(line) and cols < max_cols:
        ch = line[idx]
        if ch == " ":
            cols += 1
            idx += 1
        elif ch == "\t":
            step = 4 - (cols % 4)
            if cols + step > max_cols:
                return " " * (cols + step - max_cols) + line[idx + 1 :]
            cols += step
            idx += 1
        else:
            break
    return line[idx:]


def _match_fence(line: str, min_indent: int = 0) -> re.Match[str] | None:
    inner = _strip_blockquote_prefix(line)
    if min_indent:
        inner = _strip_leading_columns(inner, min_indent)
    return re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", inner)


def _mask_markdown_body(text: str, *, strip_frontmatter: bool) -> str:
    """Mask frontmatter, code blocks, HTML comments, and inline code spans while preserving newlines."""
    lines = text.splitlines()
    start_idx = 0
    if strip_frontmatter and lines and lines[0].rstrip(" ") == "---":
        for idx in range(1, len(lines)):
            if lines[idx].rstrip(" ") in ("---", "..."):
                start_idx = idx + 1
                break

    prefix = "\n" * start_idx
    body = "\n".join(lines[start_idx:])
    out: list[str] = [prefix]
    pos = 0
    length = len(body)
    fence = ""
    fence_bq_depth = 0
    fence_min_indent = 0
    in_comment = False
    can_start_indented_code = True
    in_indented_code = False
    list_indent: int | None = None

    while pos < length:
        at_line_start = pos == 0 or body[pos - 1] == "\n"
        if fence:
            line_end = body.find("\n", pos)
            if line_end == -1:
                line_end = length
            line = body[pos:line_end]
            bq_depth = _blockquote_depth(line)
            if bq_depth < fence_bq_depth:
                fence = ""
                fence_bq_depth = 0
                fence_min_indent = 0
                can_start_indented_code = True
                continue
            marker = _match_fence(line, fence_min_indent)
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
                fence_bq_depth = 0
                fence_min_indent = 0
                can_start_indented_code = True
            out.append(" " * (line_end - pos))
            if line_end < length:
                out.append("\n")
                pos = line_end + 1
            else:
                pos = length
            continue

        if in_comment:
            close = body.find("-->", pos)
            end_pos = length if close == -1 else close + 3
            out.append(_mask_spaces(body[pos:end_pos]))
            if close != -1:
                in_comment = False
            pos = end_pos
            continue

        if at_line_start:
            line_end = body.find("\n", pos)
            if line_end == -1:
                line_end = length
            line = body[pos:line_end]
            inner = _strip_blockquote_prefix(line)
            if not inner.strip():
                can_start_indented_code = True
                out.append(line)
                if line_end < length:
                    out.append("\n")
                    pos = line_end + 1
                else:
                    pos = length
                continue

            indent = _leading_columns(inner)
            base_indent = list_indent or 0
            code_threshold = base_indent + 4
            if (can_start_indented_code or in_indented_code) and indent >= code_threshold:
                in_indented_code = True
                out.append(" " * (line_end - pos))
                if line_end < length:
                    out.append("\n")
                    pos = line_end + 1
                else:
                    pos = length
                continue

            in_indented_code = False
            can_start_indented_code = False

            marker = _match_fence(line, base_indent)
            if marker and not (marker[1][0] == "`" and "`" in marker[2]):
                fence = marker[1]
                fence_bq_depth = _blockquote_depth(line)
                fence_min_indent = base_indent
                out.append(" " * (line_end - pos))
                if line_end < length:
                    out.append("\n")
                    pos = line_end + 1
                else:
                    pos = length
                continue

            list_match = _LIST_MARKER.match(inner)
            if list_match and indent <= (list_indent or 0) + 3:
                marker_prefix = inner[: list_match.end()]
                list_indent = len(marker_prefix.expandtabs(4))
                if not marker_prefix[-1:].isspace():
                    list_indent += 1
            elif list_indent is not None and indent < list_indent:
                list_indent = None

        if body.startswith("<!--", pos):
            close = body.find("-->", pos + 4)
            end_pos = length if close == -1 else close + 3
            out.append(_mask_spaces(body[pos:end_pos]))
            if close == -1:
                in_comment = True
            pos = end_pos
            continue

        char = body[pos]
        if char == "\\" and pos + 1 < length and body[pos + 1] != "\n":
            out.append(body[pos : pos + 2])
            pos += 2
            continue

        if char == "`":
            blank = re.search(r"\n[ \t]*\n", body[pos:])
            block_end = pos + blank.start() if blank else length
            span_end = _match_code_span_in_block(body, pos, block_end)
            if span_end is not None:
                out.append(_mask_spaces(body[pos:span_end]))
                pos = span_end
                continue
            tick_end = pos
            while tick_end < length and body[tick_end] == "`":
                tick_end += 1
            out.append(body[pos:tick_end])
            pos = tick_end
            continue

        out.append(char)
        pos += 1

    return "".join(out)


def extract_markdown_links(text: str, *, strip_frontmatter: bool = True) -> list[tuple[int, str]]:
    masked = _mask_markdown_body(text, strip_frontmatter=strip_frontmatter)
    links: list[tuple[int, str]] = []
    seen_refs: set[str] = set()
    brackets: list[int] = []
    in_paragraph = False
    line = 1
    pos = 0
    length = len(masked)

    while pos < length:
        at_line_start = pos == 0 or masked[pos - 1] == "\n"
        if at_line_start:
            line_end = masked.find("\n", pos)
            if line_end == -1:
                line_end = length
            if not _strip_blockquote_prefix(masked[pos:line_end]).strip():
                brackets.clear()
                in_paragraph = False
                line += 1 if line_end < length else 0
                pos = line_end + 1 if line_end < length else length
                continue
            if not in_paragraph:
                ref = _ref_definition(masked, pos)
                if ref is not None:
                    label, target, end_pos = ref
                    if label not in seen_refs:
                        seen_refs.add(label)
                        rel = _normalize_relative_target(target)
                        if rel:
                            links.append((line, rel))
                    line += masked.count("\n", pos, end_pos)
                    brackets.clear()
                    pos = end_pos
                    continue
            in_paragraph = True

        char = masked[pos]
        if char == "\n":
            line += 1
            pos += 1
            continue
        if char == "\\" and pos + 1 < length and masked[pos + 1] != "\n":
            pos += 2
            continue
        if char == "[":
            brackets.append(line)
        elif char == "]" and brackets:
            label_line = brackets.pop()
            if masked.startswith("(", pos + 1):
                destination = _destination(masked, pos + 2)
                if destination is not None:
                    target, end_pos = destination
                    rel = _normalize_relative_target(target)
                    if rel:
                        links.append((label_line, rel))
                    line += masked.count("\n", pos, end_pos)
                    pos = end_pos
                    continue
        pos += 1

    return links


def verify_relative_links(repo_root: Path) -> tuple[int, list[VerificationIssue]]:
    root = repo_root.resolve()
    skills = root / "skills"
    files = set(skills.rglob("SKILL.md")) | set(skills.glob("**/playbooks/*.md"))
    issues: list[VerificationIssue] = []
    count = 0
    for doc in sorted(files):
        if doc.is_dir():
            continue
        relative = doc.relative_to(root).as_posix()
        try:
            if not doc.is_file():
                raise ValueError("Expected a regular Markdown file")
            text = doc.read_text(encoding="utf-8")
        except (OSError, ValueError) as exc:
            issues.append(VerificationIssue("relative-links", relative, str(exc)))
            continue
        for number, target in extract_markdown_links(text, strip_frontmatter=(doc.name == "SKILL.md")):
            count += 1
            kind = "directory" if target.endswith("/") else "file"
            error = _path_error(root, doc.parent, target, kind=kind)
            if error:
                issues.append(VerificationIssue("relative-links", relative, f"Line {number}: {error}"))
    return count, issues


def verify_repo(repo_root: Path) -> VerificationReport:
    manifest = verify_plugin_manifest(repo_root)
    skill_count, skills = verify_skills_frontmatter(repo_root)
    link_count, links = verify_relative_links(repo_root)
    return VerificationReport(skill_count, link_count, tuple(manifest + skills + links))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--json", action="store_true", help="Print the verification report as JSON")
    args = parser.parse_args(argv)
    report = verify_repo(args.repo_root)
    if args.json:
        print(json.dumps({"ok": report.ok, **asdict(report)}))
    else:
        print(
            f"Checked {report.skill_count} skills and {report.link_count} relative links. "
            f"{len(report.issues)} issues."
        )
        for issue in report.issues:
            print(f"{issue.category}: {issue.path}: {issue.message}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
