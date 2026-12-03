from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import traceback
from typing import Any

SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")

GIT_SCRUB_ENV_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
)

RUBY_SCRUB_ENV_VARS = (
    "RUBYOPT",
    "RUBYLIB",
    "RUBYPATH",
    "GEM_HOME",
    "GEM_PATH",
)

RUBY_YAML_BATCH_SCRIPT = r"""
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
      results[key] = { "ok" => true, "data" => {} }
    elsif !loaded.is_a?(Hash)
      results[key] = { "ok" => false, "error" => "Frontmatter must be a YAML mapping" }
    else
      sanitized = sanitize_for_json(loaded)
      JSON.generate(sanitized)
      results[key] = { "ok" => true, "data" => sanitized }
    end
  rescue Exception => e
    results[key] = { "ok" => false, "error" => safe_utf8(e.message).strip }
  end
end

STDOUT.write(JSON.generate(results))
"""


class CliUsageError(Exception):
    pass


class FrontmatterError(ValueError):
    pass


class GitCommandError(RuntimeError):
    def __init__(self, args: list[str], returncode: int, stderr: str) -> None:
        self.args_list = args
        self.returncode = returncode
        self.stderr = stderr.strip()
        super().__init__(f"git {' '.join(args)} failed (exit {returncode}): {self.stderr}")


def _parse_positive_float_env(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError as exc:
        raise CliUsageError(f"Invalid {name}={raw!r}: must be a positive number") from exc
    if not math.isfinite(val) or val <= 0:
        raise CliUsageError(f"Invalid {name}={raw!r}: must be finite and > 0")
    return val


@dataclass(frozen=True)
class RuntimeConfig:
    repo_dir: Path
    plugin_link: Path
    git_remote: str
    health_interval_sec: float
    git_timeout_sec: float = 60.0

    @classmethod
    def from_env(cls) -> RuntimeConfig:
        repo_env = os.environ.get("AGYPO_REPO_DIR", "").strip()
        repo_dir = (
            Path(repo_env).expanduser()
            if repo_env
            else Path(__file__).resolve().parent.parent
        )

        link_env = os.environ.get("AGYPO_PLUGIN_LINK", "").strip()
        plugin_link = (
            Path(link_env).expanduser()
            if link_env
            else Path.home() / ".gemini" / "config" / "plugins" / "agypo"
        )

        remote = os.environ.get("AGYPO_GIT_REMOTE", "").strip() or "origin"
        interval = _parse_positive_float_env("AGYPO_HEALTH_INTERVAL_SEC", 1.0)
        git_timeout = _parse_positive_float_env("AGYPO_GIT_TIMEOUT_SEC", 60.0)

        return cls(
            repo_dir=repo_dir,
            plugin_link=plugin_link,
            git_remote=remote,
            health_interval_sec=interval,
            git_timeout_sec=git_timeout,
        )


@dataclass(frozen=True)
class ValidationIssue:
    component: str
    path: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "component": self.component,
            "path": self.path,
            "message": self.message,
        }


@dataclass(frozen=True)
class IntegrityReport:
    ok: bool
    skill_count: int
    symlink_target: str | None
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def failed_files(self) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for issue in self.issues:
            if issue.path and issue.path not in seen:
                seen.add(issue.path)
                out.append(issue.path)
        return out

    @property
    def errors(self) -> list[str]:
        return [f"{issue.path}: {issue.message}" for issue in self.issues]

    def issues_for(self, component: str) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.component == component]


@dataclass(frozen=True)
class CommandResult:
    payload: dict[str, Any]
    exit_code: int


def log_err(message: str) -> None:
    sys.stderr.write(f"[agypo-release] {message}\n")
    sys.stderr.flush()


def extract_frontmatter_text(raw_bytes: bytes) -> str:
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FrontmatterError(f"Invalid UTF-8 encoding: {exc}") from exc

    lines = text.splitlines()
    if not lines or lines[0].rstrip(" ") != "---":
        raise FrontmatterError("Frontmatter must start on line 1 with '---'")

    for idx in range(1, len(lines)):
        if lines[idx].rstrip(" ") in ("---", "..."):
            return "\n".join(lines[1:idx])

    raise FrontmatterError("Missing closing frontmatter delimiter ('---' or '...')")


def _find_ruby_binary() -> str:
    if os.path.isfile("/usr/bin/ruby") and os.access("/usr/bin/ruby", os.X_OK):
        return "/usr/bin/ruby"
    found = shutil.which("ruby")
    if found:
        return found
    raise RuntimeError("macOS built-in /usr/bin/ruby is required for YAML frontmatter validation")


def _sanitized_ruby_env() -> dict[str, str]:
    return {
        k: v
        for k, v in os.environ.items()
        if k not in RUBY_SCRUB_ENV_VARS and not k.startswith("BUNDLE_")
    }


def parse_yaml_frontmatter_batch(
    frontmatters: dict[str, str],
) -> dict[str, tuple[dict[str, Any] | None, str | None]]:
    if not frontmatters:
        return {}
    ruby_bin = _find_ruby_binary()
    proc = subprocess.run(
        [ruby_bin, "--disable=gems,rubyopt", "-e", RUBY_YAML_BATCH_SCRIPT],
        input=json.dumps(frontmatters),
        env=_sanitized_ruby_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"YAML validator exited {proc.returncode}: {proc.stderr.strip()}")
    parsed = json.loads(proc.stdout)
    results: dict[str, tuple[dict[str, Any] | None, str | None]] = {}
    for key in frontmatters:
        entry = parsed.get(key)
        if not isinstance(entry, dict):
            results[key] = (None, "YAML validator returned no result")
        elif entry.get("ok"):
            results[key] = (entry.get("data", {}), None)
        else:
            results[key] = (None, str(entry.get("error") or "Invalid YAML frontmatter"))
    return results


def parse_yaml_frontmatter(raw_bytes: bytes) -> dict[str, Any]:
    fm_text = extract_frontmatter_text(raw_bytes)
    data, err = parse_yaml_frontmatter_batch({"single": fm_text})["single"]
    if err is not None or data is None:
        raise FrontmatterError(err or "Invalid YAML frontmatter")
    return data


def validate_plugin_manifest(plugin_json_path: Path) -> list[ValidationIssue]:
    rel = "plugin.json"
    if not plugin_json_path.exists() or not plugin_json_path.is_file():
        return [ValidationIssue("plugin-manifest", rel, "plugin.json is missing or not a regular file")]

    try:
        raw = plugin_json_path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [ValidationIssue("plugin-manifest", rel, f"Failed to read UTF-8 plugin.json: {exc}")]

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return [ValidationIssue("plugin-manifest", rel, f"Invalid JSON in plugin.json: {exc}")]

    if not isinstance(data, dict):
        return [ValidationIssue("plugin-manifest", rel, "plugin.json must contain a JSON object")]

    issues: list[ValidationIssue] = []
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        issues.append(
            ValidationIssue("plugin-manifest", rel, "plugin.json requires a non-empty string 'name'")
        )

    description = data.get("description")
    if not isinstance(description, str) or not description.strip():
        issues.append(
            ValidationIssue(
                "plugin-manifest", rel, "plugin.json requires a non-empty string 'description'"
            )
        )

    if "version" in data:
        version = data["version"]
        if not isinstance(version, str) or not version.strip():
            issues.append(
                ValidationIssue(
                    "plugin-manifest",
                    rel,
                    "plugin.json 'version' must be a non-empty string when present",
                )
            )

    return issues


def _is_ds_store_only_dir(subdir: Path) -> bool:
    has_ds_store = False
    try:
        for dirpath, dirnames, filenames in os.walk(subdir, followlinks=False):
            dp = Path(dirpath)
            for d in dirnames:
                if (dp / d).is_symlink():
                    return False
            for name in filenames:
                p = dp / name
                if name == ".DS_Store" and not p.is_symlink() and p.is_file():
                    has_ds_store = True
                else:
                    return False
    except OSError:
        return False
    return has_ds_store


def validate_skills_catalog(skills_dir: Path) -> tuple[int, list[ValidationIssue]]:
    if not skills_dir.exists() or not skills_dir.is_dir():
        return (
            0,
            [ValidationIssue("skills-catalog", "skills", "skills/ directory is missing or not a directory")],
        )

    issues: list[ValidationIssue] = []
    try:
        entries = sorted(skills_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        return (0, [ValidationIssue("skills-catalog", "skills", f"Unable to list skills/: {exc}")])

    skill_dirs: list[Path] = []
    for entry in entries:
        if entry.name == ".DS_Store":
            continue
        if entry.is_dir():
            if _is_ds_store_only_dir(entry):
                continue
            skill_dirs.append(entry)
        else:
            issues.append(
                ValidationIssue(
                    "skills-catalog",
                    f"skills/{entry.name}",
                    f"Unexpected non-directory entry in skills/: {entry.name}",
                )
            )

    if not skill_dirs:
        issues.append(
            ValidationIssue(
                "skills-catalog", "skills", "skills/ must contain at least one skill subdirectory"
            )
        )
        return (0, issues)

    frontmatters_to_parse: dict[str, str] = {}
    ordered_rel_paths: list[str] = []
    for subdir in skill_dirs:
        rel_skill_md = f"skills/{subdir.name}/SKILL.md"
        skill_md = subdir / "SKILL.md"
        if not skill_md.exists() or not skill_md.is_file():
            issues.append(
                ValidationIssue(
                    "skills-catalog", rel_skill_md, "Missing required regular file SKILL.md"
                )
            )
            continue

        try:
            fm_text = extract_frontmatter_text(skill_md.read_bytes())
        except (OSError, FrontmatterError) as exc:
            issues.append(ValidationIssue("skills-catalog", rel_skill_md, str(exc)))
            continue

        frontmatters_to_parse[rel_skill_md] = fm_text
        ordered_rel_paths.append(rel_skill_md)

    parsed_batch = parse_yaml_frontmatter_batch(frontmatters_to_parse)

    seen_names: dict[str, str] = {}
    valid_skills = 0
    for rel_skill_md in ordered_rel_paths:
        fm, err = parsed_batch[rel_skill_md]
        if err is not None or fm is None:
            issues.append(ValidationIssue("skills-catalog", rel_skill_md, err or "Invalid YAML frontmatter"))
            continue

        skill_issues = 0
        name = fm.get("name")
        if not isinstance(name, str) or not name.strip():
            issues.append(
                ValidationIssue(
                    "skills-catalog", rel_skill_md, "SKILL.md frontmatter requires non-empty string 'name'"
                )
            )
            skill_issues += 1
        else:
            normalized = name.strip()
            if normalized in seen_names:
                issues.append(
                    ValidationIssue(
                        "skills-catalog",
                        rel_skill_md,
                        f"Duplicate skill name '{normalized}' (already defined in {seen_names[normalized]})",
                    )
                )
                skill_issues += 1
            else:
                seen_names[normalized] = rel_skill_md

        description = fm.get("description")
        if not isinstance(description, str) or not description.strip():
            issues.append(
                ValidationIssue(
                    "skills-catalog",
                    rel_skill_md,
                    "SKILL.md frontmatter requires non-empty string 'description'",
                )
            )
            skill_issues += 1

        if skill_issues == 0:
            valid_skills += 1

    return (valid_skills, issues)


def validate_plugin_symlink(
    plugin_link: Path, repo_dir: Path
) -> tuple[str | None, list[ValidationIssue]]:
    link_str = str(plugin_link)
    if not os.path.islink(link_str):
        if os.path.exists(link_str):
            return (
                None,
                [
                    ValidationIssue(
                        "plugin-symlink",
                        link_str,
                        f"Plugin path exists but is not a symlink: {link_str}",
                    )
                ],
            )
        return (
            None,
            [ValidationIssue("plugin-symlink", link_str, f"Plugin symlink does not exist: {link_str}")],
        )

    raw_target = os.readlink(link_str)
    if not os.path.exists(link_str):
        return (
            raw_target,
            [
                ValidationIssue(
                    "plugin-symlink",
                    link_str,
                    f"Plugin symlink is dangling (points to missing target {raw_target})",
                )
            ],
        )

    resolved_link = os.path.realpath(link_str)
    resolved_repo = os.path.realpath(str(repo_dir))
    if resolved_link != resolved_repo:
        return (
            resolved_link,
            [
                ValidationIssue(
                    "plugin-symlink",
                    link_str,
                    f"Plugin symlink resolves to {resolved_link}, expected {resolved_repo}",
                )
            ],
        )

    return (resolved_link, [])


def run_integrity_check(
    repo_dir: Path, plugin_link: Path, *, check_dir: Path | None = None
) -> IntegrityReport:
    target_dir = check_dir if check_dir is not None else repo_dir
    symlink_target, symlink_issues = validate_plugin_symlink(plugin_link, repo_dir)
    manifest_issues = validate_plugin_manifest(target_dir / "plugin.json")
    skill_count, skill_issues = validate_skills_catalog(target_dir / "skills")
    all_issues = [*symlink_issues, *manifest_issues, *skill_issues]
    return IntegrityReport(
        ok=len(all_issues) == 0,
        skill_count=skill_count,
        symlink_target=symlink_target,
        issues=all_issues,
    )


def _sanitized_git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in GIT_SCRUB_ENV_VARS}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def run_git(
    repo_dir: Path,
    args: list[str],
    *,
    check: bool = True,
    timeout: float = 60.0,
) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-c", "core.quotepath=false", *args]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(repo_dir),
            env=_sanitized_git_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        msg = f"git {' '.join(args)} timed out after {timeout}s"
        if check:
            raise GitCommandError(args, 124, f"timed out after {timeout}s") from exc
        return subprocess.CompletedProcess(cmd, 124, stdout="", stderr=msg)
    if check and proc.returncode != 0:
        raise GitCommandError(args, proc.returncode, proc.stderr)
    return proc


def git_head_sha(repo_dir: Path, *, timeout: float = 60.0) -> str:
    proc = run_git(repo_dir, ["rev-parse", "--verify", "HEAD"], timeout=timeout)
    return proc.stdout.strip()


def git_dirty_files(repo_dir: Path, *, timeout: float = 60.0) -> list[str]:
    proc = run_git(
        repo_dir, ["status", "--porcelain", "--untracked-files=normal"], timeout=timeout
    )
    return [line for line in proc.stdout.splitlines() if line.strip()]


def validate_sha_arg(value: str, flag_name: str) -> str:
    if not SHA_RE.match(value):
        raise CliUsageError(
            f"Invalid {flag_name} SHA {value!r}: must match ^[0-9a-fA-F]{{7,40}}$"
        )
    return value


def _mutation_result(
    *,
    ok: bool,
    deployed_sha: str | None,
    previous_sha: str | None,
    target_sha: str | None,
    skill_count: int = 0,
    symlink_target: str | None = None,
    failed_files: list[str] | None = None,
    errors: list[str] | None = None,
    dirty_files: list[str] | None = None,
) -> CommandResult:
    payload: dict[str, Any] = {
        "ok": ok,
        "deployed_sha": deployed_sha,
        "previous_sha": previous_sha,
        "target_sha": target_sha,
        "skill_count": skill_count,
        "symlink_target": symlink_target,
        "failed_files": list(failed_files) if failed_files else [],
        "errors": list(errors) if errors else [],
    }
    if dirty_files is not None:
        payload["dirty_files"] = dirty_files
    return CommandResult(payload=payload, exit_code=0 if ok else 1)


def _is_git_worktree_root(path: Path, *, timeout: float) -> bool:
    if not path.is_dir():
        return False
    inside = run_git(path, ["rev-parse", "--is-inside-work-tree"], check=False, timeout=timeout)
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return False
    top = run_git(path, ["rev-parse", "--show-toplevel"], check=False, timeout=timeout)
    if top.returncode != 0:
        return False
    return os.path.realpath(top.stdout.strip()) == os.path.realpath(str(path))


def _resolve_status_inspect_dir(config: RuntimeConfig) -> Path:
    link_str = str(config.plugin_link)
    if os.path.islink(link_str) and os.path.exists(link_str):
        resolved = Path(os.path.realpath(link_str))
        if _is_git_worktree_root(resolved, timeout=config.git_timeout_sec):
            return resolved
    return config.repo_dir


def handle_status(config: RuntimeConfig) -> CommandResult:
    inspect_dir = config.repo_dir
    try:
        inspect_dir = _resolve_status_inspect_dir(config)
        log_err(f"status: inspecting {inspect_dir}")
        if not _is_git_worktree_root(inspect_dir, timeout=config.git_timeout_sec):
            raise GitCommandError(
                ["rev-parse", "--show-toplevel"], 128, f"{inspect_dir} is not a git working tree root"
            )
        deployed_sha = git_head_sha(inspect_dir, timeout=config.git_timeout_sec)
        dirty_files = git_dirty_files(inspect_dir, timeout=config.git_timeout_sec)
    except (GitCommandError, OSError) as exc:
        return CommandResult(
            payload={
                "deployed_sha": None,
                "healthy": False,
                "services": [],
                "notes": [f"Unable to inspect git repository at {inspect_dir}: {exc}"],
            },
            exit_code=1,
        )

    report = run_integrity_check(config.repo_dir, config.plugin_link, check_dir=inspect_dir)

    symlink_issues = report.issues_for("plugin-symlink")
    manifest_issues = report.issues_for("plugin-manifest")
    skills_issues = report.issues_for("skills-catalog")

    services = [
        {
            "name": "plugin-symlink",
            "status": "ok" if not symlink_issues else "error",
            "healthy": not symlink_issues,
            "target": report.symlink_target,
            "detail": (
                f"points to {report.symlink_target}"
                if not symlink_issues
                else "; ".join(i.message for i in symlink_issues)
            ),
        },
        {
            "name": "plugin-manifest",
            "status": "ok" if not manifest_issues else "error",
            "healthy": not manifest_issues,
            "detail": (
                "plugin.json valid"
                if not manifest_issues
                else "; ".join(i.message for i in manifest_issues)
            ),
        },
        {
            "name": "skills-catalog",
            "status": "ok" if not skills_issues else "error",
            "healthy": not skills_issues,
            "skill_count": report.skill_count,
            "detail": (
                f"{report.skill_count} skills validated"
                if not skills_issues
                else f"{len(skills_issues)} issue(s) across skills/"
            ),
        },
    ]

    notes: list[str] = ["skills-only plugin; no background daemon managed"]
    if dirty_files:
        notes.append(f"working tree dirty ({len(dirty_files)} change(s)): {', '.join(dirty_files[:5])}")
    notes.extend(report.errors)

    return CommandResult(
        payload={
            "deployed_sha": deployed_sha,
            "healthy": report.ok,
            "services": services,
            "notes": notes,
        },
        exit_code=0,
    )


def handle_deploy(config: RuntimeConfig, raw_target: str) -> CommandResult:
    target_input = validate_sha_arg(raw_target, "--target")
    log_err(f"deploy: target={target_input} repo={config.repo_dir} remote={config.git_remote}")

    symlink_target, _ = validate_plugin_symlink(config.plugin_link, config.repo_dir)
    timeout = config.git_timeout_sec

    try:
        previous_sha = git_head_sha(config.repo_dir, timeout=timeout)
        dirty_files = git_dirty_files(config.repo_dir, timeout=timeout)
    except (GitCommandError, OSError) as exc:
        return _mutation_result(
            ok=False,
            deployed_sha=None,
            previous_sha=None,
            target_sha=None,
            symlink_target=symlink_target,
            errors=[f"Unable to inspect repository before deploy: {exc}"],
        )

    if dirty_files:
        return _mutation_result(
            ok=False,
            deployed_sha=previous_sha,
            previous_sha=previous_sha,
            target_sha=None,
            symlink_target=symlink_target,
            dirty_files=dirty_files,
            errors=[f"Working tree is dirty ({len(dirty_files)} uncommitted change(s)); refusing to deploy"],
        )

    try:
        run_git(config.repo_dir, ["fetch", config.git_remote], timeout=timeout)
    except GitCommandError as exc:
        return _mutation_result(
            ok=False,
            deployed_sha=previous_sha,
            previous_sha=previous_sha,
            target_sha=None,
            symlink_target=symlink_target,
            errors=[str(exc)],
        )

    resolve_proc = run_git(
        config.repo_dir,
        ["rev-parse", "--verify", f"{target_input}^{{commit}}"],
        check=False,
        timeout=timeout,
    )
    if resolve_proc.returncode != 0:
        run_git(config.repo_dir, ["fetch", config.git_remote, target_input], check=False, timeout=timeout)
        resolve_proc = run_git(
            config.repo_dir,
            ["rev-parse", "--verify", f"{target_input}^{{commit}}"],
            check=False,
            timeout=timeout,
        )
    if resolve_proc.returncode != 0:
        detail = resolve_proc.stderr.strip() or f"Target commit not found: {target_input}"
        return _mutation_result(
            ok=False,
            deployed_sha=previous_sha,
            previous_sha=previous_sha,
            target_sha=None,
            symlink_target=symlink_target,
            errors=[detail],
        )
    target_sha = resolve_proc.stdout.strip()

    if target_sha != previous_sha:
        ancestor_proc = run_git(
            config.repo_dir,
            ["merge-base", "--is-ancestor", previous_sha, target_sha],
            check=False,
            timeout=timeout,
        )
        if ancestor_proc.returncode != 0:
            return _mutation_result(
                ok=False,
                deployed_sha=previous_sha,
                previous_sha=previous_sha,
                target_sha=target_sha,
                symlink_target=symlink_target,
                errors=[
                    f"Target {target_sha} is not a fast-forward descendant of {previous_sha}"
                ],
            )

        try:
            run_git(config.repo_dir, ["merge", "--ff-only", target_sha], timeout=timeout)
        except GitCommandError as exc:
            try:
                current_sha: str | None = git_head_sha(config.repo_dir, timeout=timeout)
            except (GitCommandError, OSError):
                current_sha = previous_sha
            return _mutation_result(
                ok=False,
                deployed_sha=current_sha,
                previous_sha=previous_sha,
                target_sha=target_sha,
                symlink_target=symlink_target,
                errors=[str(exc)],
            )

    try:
        deployed_sha = git_head_sha(config.repo_dir, timeout=timeout)
    except (GitCommandError, OSError) as exc:
        return _mutation_result(
            ok=False,
            deployed_sha=None,
            previous_sha=previous_sha,
            target_sha=target_sha,
            symlink_target=symlink_target,
            errors=[f"Unable to verify HEAD after deploy: {exc}"],
        )
    report = run_integrity_check(config.repo_dir, config.plugin_link)
    errors = list(report.errors)
    if deployed_sha != target_sha:
        errors.insert(0, f"HEAD {deployed_sha} does not match expected target {target_sha}")

    ok = deployed_sha == target_sha and report.ok
    return _mutation_result(
        ok=ok,
        deployed_sha=deployed_sha,
        previous_sha=previous_sha,
        target_sha=target_sha,
        skill_count=report.skill_count,
        symlink_target=report.symlink_target,
        failed_files=report.failed_files,
        errors=errors,
    )


def handle_health(config: RuntimeConfig, since_ms: int, observe_sec: float) -> CommandResult:
    if since_ms < 0:
        raise CliUsageError(f"--since-ms must be >= 0, got {since_ms}")
    if not math.isfinite(observe_sec) or observe_sec < 0:
        raise CliUsageError(f"--observe-sec must be finite and >= 0, got {observe_sec}")

    log_err(f"health: since_ms={since_ms} observe_sec={observe_sec} interval={config.health_interval_sec}")
    start_mono = time.monotonic()
    deadline = start_mono + observe_sec

    initial_sha: str | None = None
    last_sha: str | None = None
    checks_run = 0
    last_report: IntegrityReport | None = None

    while True:
        checks_run += 1
        head_error: str | None = None
        try:
            observed_sha = git_head_sha(config.repo_dir, timeout=config.git_timeout_sec)
            last_sha = observed_sha
            if initial_sha is None:
                initial_sha = observed_sha
            elif observed_sha != initial_sha:
                head_error = (
                    f"HEAD changed during observation window: {initial_sha} -> {observed_sha}"
                )
        except (GitCommandError, OSError) as exc:
            observed_sha = None
            head_error = f"Unable to resolve git HEAD: {exc}"

        report = run_integrity_check(config.repo_dir, config.plugin_link)
        last_report = report

        failed_files = list(report.failed_files)
        errors = list(report.errors)
        issues_dicts = [issue.to_dict() for issue in report.issues]
        if head_error is not None:
            errors.insert(0, head_error)
            repo_path = str(config.repo_dir)
            if repo_path not in failed_files:
                failed_files.insert(0, repo_path)
            issues_dicts.insert(0, {"component": "git-head", "path": repo_path, "message": head_error})

        if head_error is not None or not report.ok:
            elapsed_ms = int(round((time.monotonic() - start_mono) * 1000))
            return CommandResult(
                payload={
                    "ok": False,
                    "deployed_sha": last_sha,
                    "since_ms": since_ms,
                    "observe_sec": observe_sec,
                    "elapsed_ms": elapsed_ms,
                    "checks_run": checks_run,
                    "failed_files": failed_files,
                    "errors": errors,
                    "evidence": {
                        "check_index": checks_run,
                        "initial_sha": initial_sha,
                        "observed_sha": observed_sha,
                        "skill_count": report.skill_count,
                        "symlink_target": report.symlink_target,
                        "issues": issues_dicts,
                    },
                },
                exit_code=1,
            )

        remaining = deadline - time.monotonic()
        if observe_sec <= 0 or remaining <= 0:
            break
        time.sleep(min(config.health_interval_sec, remaining))

    elapsed_ms = int(round((time.monotonic() - start_mono) * 1000))
    return CommandResult(
        payload={
            "ok": True,
            "deployed_sha": last_sha,
            "since_ms": since_ms,
            "observe_sec": observe_sec,
            "elapsed_ms": elapsed_ms,
            "checks_run": checks_run,
            "failed_files": [],
            "errors": [],
            "evidence": {
                "check_index": checks_run,
                "initial_sha": initial_sha,
                "observed_sha": last_sha,
                "skill_count": last_report.skill_count if last_report else 0,
                "symlink_target": last_report.symlink_target if last_report else None,
                "issues": [],
            },
        },
        exit_code=0,
    )


def handle_rollback(config: RuntimeConfig, raw_to: str) -> CommandResult:
    target_input = validate_sha_arg(raw_to, "--to")
    log_err(f"rollback: to={target_input} repo={config.repo_dir}")

    symlink_target, _ = validate_plugin_symlink(config.plugin_link, config.repo_dir)
    timeout = config.git_timeout_sec

    try:
        previous_sha = git_head_sha(config.repo_dir, timeout=timeout)
        dirty_files = git_dirty_files(config.repo_dir, timeout=timeout)
    except (GitCommandError, OSError) as exc:
        return _mutation_result(
            ok=False,
            deployed_sha=None,
            previous_sha=None,
            target_sha=None,
            symlink_target=symlink_target,
            errors=[f"Unable to inspect repository before rollback: {exc}"],
        )

    if dirty_files:
        return _mutation_result(
            ok=False,
            deployed_sha=previous_sha,
            previous_sha=previous_sha,
            target_sha=None,
            symlink_target=symlink_target,
            dirty_files=dirty_files,
            errors=[f"Working tree is dirty ({len(dirty_files)} uncommitted change(s)); refusing to rollback"],
        )

    resolve_proc = run_git(
        config.repo_dir,
        ["rev-parse", "--verify", f"{target_input}^{{commit}}"],
        check=False,
        timeout=timeout,
    )
    if resolve_proc.returncode != 0:
        detail = resolve_proc.stderr.strip() or f"Rollback target commit not found: {target_input}"
        return _mutation_result(
            ok=False,
            deployed_sha=previous_sha,
            previous_sha=previous_sha,
            target_sha=None,
            symlink_target=symlink_target,
            errors=[detail],
        )
    target_sha = resolve_proc.stdout.strip()

    try:
        run_git(config.repo_dir, ["reset", "--keep", target_sha], timeout=timeout)
    except GitCommandError as exc:
        try:
            current_sha: str | None = git_head_sha(config.repo_dir, timeout=timeout)
        except (GitCommandError, OSError):
            current_sha = previous_sha
        return _mutation_result(
            ok=False,
            deployed_sha=current_sha,
            previous_sha=previous_sha,
            target_sha=target_sha,
            symlink_target=symlink_target,
            errors=[str(exc)],
        )

    try:
        deployed_sha = git_head_sha(config.repo_dir, timeout=timeout)
    except (GitCommandError, OSError) as exc:
        return _mutation_result(
            ok=False,
            deployed_sha=None,
            previous_sha=previous_sha,
            target_sha=target_sha,
            symlink_target=symlink_target,
            errors=[f"Unable to verify HEAD after rollback: {exc}"],
        )
    report = run_integrity_check(config.repo_dir, config.plugin_link)
    errors = list(report.errors)
    if deployed_sha != target_sha:
        errors.insert(0, f"HEAD {deployed_sha} does not match expected rollback target {target_sha}")

    ok = deployed_sha == target_sha and report.ok
    return _mutation_result(
        ok=ok,
        deployed_sha=deployed_sha,
        previous_sha=previous_sha,
        target_sha=target_sha,
        skill_count=report.skill_count,
        symlink_target=report.symlink_target,
        failed_files=report.failed_files,
        errors=errors,
    )


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise CliUsageError(message)

    def exit(self, status: int = 0, message: str | None = None) -> None:
        raise CliUsageError(message.strip() if message else "Invalid CLI arguments")


def build_parser() -> JsonArgumentParser:
    parser = JsonArgumentParser(
        prog="release.sh",
        add_help=False,
        description="Unified release, health, and rollback contract for agypo",
    )
    sub = parser.add_subparsers(dest="command")

    p_status = sub.add_parser("status", add_help=False)
    p_status.add_argument("--json", action="store_true")

    p_deploy = sub.add_parser("deploy", add_help=False)
    p_deploy.add_argument("--target", required=True)
    p_deploy.add_argument("--json", action="store_true")

    p_health = sub.add_parser("health", add_help=False)
    p_health.add_argument("--since-ms", type=int, default=0)
    p_health.add_argument("--observe-sec", type=float, default=0.0)
    p_health.add_argument("--json", action="store_true")

    p_rollback = sub.add_parser("rollback", add_help=False)
    p_rollback.add_argument("--to", required=True)
    p_rollback.add_argument("--json", action="store_true")

    return parser


def dispatch(argv: list[str]) -> CommandResult:
    parser = build_parser()
    if not argv:
        raise CliUsageError("Missing subcommand (expected one of: status, deploy, health, rollback)")
    args = parser.parse_args(argv)
    if not args.command:
        raise CliUsageError("Missing subcommand (expected one of: status, deploy, health, rollback)")

    config = RuntimeConfig.from_env()
    if args.command == "status":
        return handle_status(config)
    if args.command == "deploy":
        return handle_deploy(config, args.target)
    if args.command == "health":
        return handle_health(config, args.since_ms, args.observe_sec)
    if args.command == "rollback":
        return handle_rollback(config, args.to)
    raise CliUsageError(f"Unknown subcommand: {args.command}")


def emit_json(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    try:
        result = dispatch(sys.argv[1:] if argv is None else argv)
    except CliUsageError as exc:
        log_err(f"usage error: {exc}")
        emit_json({"ok": False, "errors": [str(exc)]})
        return 2
    except Exception as exc:
        log_err(f"unexpected error: {exc}\n{traceback.format_exc()}")
        emit_json({"ok": False, "errors": [f"Unexpected internal error: {exc}"]})
        return 1

    emit_json(result.payload)
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
