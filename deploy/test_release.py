from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

DEPLOY_DIR = Path(__file__).resolve().parent
REPO_ROOT = DEPLOY_DIR.parent
RELEASE_SH = DEPLOY_DIR / "release.sh"

if str(DEPLOY_DIR) not in sys.path:
    sys.path.insert(0, str(DEPLOY_DIR))

import release as release_mod  # noqa: E402


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "core.quotepath=false", "-c", "commit.gpgsign=false", *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


class IsolatedPluginEnv:
    def __init__(self, tmp_root: Path) -> None:
        self.root = tmp_root
        self.origin = tmp_root / "origin-repo"
        self.repo = tmp_root / "deployed-agypo"
        self.plugin_link = tmp_root / "plugins" / "agypo"
        self.plugin_link.parent.mkdir(parents=True, exist_ok=True)

        self.origin.mkdir()
        git(self.origin, "init", "-b", "main")
        git(self.origin, "config", "user.name", "Test Operator")
        git(self.origin, "config", "user.email", "operator@example.com")

        self.v1 = self.commit_upstream(
            "v1: initial plugin and skills",
            {
                ".gitignore": ".DS_Store\n",
                "plugin.json": json.dumps(
                    {
                        "name": "agypo",
                        "description": "Test agypo plugin",
                        "version": "1.0.0",
                    },
                    indent=2,
                )
                + "\n",
                "skills/alpha/SKILL.md": (
                    "---\n"
                    "name: alpha\n"
                    'description: "Alpha skill with \\"quotes\\" and \'apostrophes\'"\n'
                    "---\n\n# Alpha\n"
                ),
                "skills/beta/SKILL.md": (
                    "---\n"
                    "name: beta\n"
                    'description: "Beta scalar: with colon and it\'s fine"\n'
                    "---\n\n# Beta\n"
                ),
            },
        )

        git(self.root, "clone", "--no-hardlinks", "-b", "main", str(self.origin), str(self.repo))
        git(self.repo, "config", "user.name", "Deploy Runtime")
        git(self.repo, "config", "user.email", "deploy@example.com")
        os.symlink(str(self.repo), str(self.plugin_link))

    def commit_upstream(
        self,
        message: str,
        files: dict[str, str | bytes | None],
        *,
        branch: str | None = None,
    ) -> str:
        if branch is not None:
            git(self.origin, "checkout", "-B", branch)
        for rel, content in files.items():
            path = self.origin / rel
            if content is None:
                if path.is_dir():
                    shutil.rmtree(path)
                elif path.exists() or path.is_symlink():
                    path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                if isinstance(content, bytes):
                    path.write_bytes(content)
                else:
                    path.write_text(content, encoding="utf-8")
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "-m", message)
        return git(self.origin, "rev-parse", "HEAD")

    def run_cli(
        self,
        *args: str,
        via_bash: bool = False,
        env_overrides: dict[str, str] | None = None,
    ) -> tuple[int, dict, str]:
        cmd = ["bash", str(RELEASE_SH), *args] if via_bash else [str(RELEASE_SH), *args]
        env = os.environ.copy()
        env["AGYPO_REPO_DIR"] = str(self.repo)
        env["AGYPO_PLUGIN_LINK"] = str(self.plugin_link)
        env["AGYPO_GIT_REMOTE"] = "origin"
        if env_overrides:
            env.update(env_overrides)
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        if len(lines) != 1:
            raise AssertionError(
                f"Expected exactly 1 JSON line on stdout, got {len(lines)}: {proc.stdout!r}\nstderr={proc.stderr!r}"
            )
        payload = json.loads(proc.stdout)
        if not isinstance(payload, dict):
            raise AssertionError(f"Expected JSON object on stdout, got {type(payload)}")
        return proc.returncode, payload, proc.stderr


class FrontmatterParserTests(unittest.TestCase):
    def test_valid_constructs(self) -> None:
        raw = (
            "---\n"
            "# leading comment\n"
            "\"name\": 'single-''quoted'''  # inline comment\n"
            'description: "line1\\n\\t\\"escaped\\" \\u2014 ok"\n'
            'multiline_dq: "line one\n'
            '  line two"\n'
            "multiline_sq: 'part a\n"
            "  part b'\n"
            "plain_para: para one\n"
            "\n"
            "  para two\n"
            "notes: |\n"
            "  first line\n"
            "  second line\n"
            "folded: >-\n"
            "  part one\n"
            "  part two\n"
            "tags: [a, 'b', \"c\"]\n"
            "nan_val: .nan\n"
            "inf_val: .inf\n"
            "blob: !!binary /+8=\n"
            "metadata:\n"
            "  owner: team\n"
            "  released: 2026-12-03\n"
            "...\n"
            "# Body\n"
        ).encode("utf-8")
        fm = release_mod.parse_yaml_frontmatter(raw)
        self.assertEqual(fm["name"], "single-'quoted'")
        self.assertEqual(fm["description"], 'line1\n\t"escaped" \u2014 ok')
        self.assertEqual(fm["multiline_dq"], "line one line two")
        self.assertEqual(fm["multiline_sq"], "part a part b")
        self.assertEqual(fm["plain_para"], "para one\npara two")
        self.assertEqual(fm["notes"], "first line\nsecond line\n")
        self.assertEqual(fm["folded"], "part one part two")
        self.assertEqual(fm["tags"], ["a", "b", "c"])
        self.assertEqual(fm["nan_val"], "NaN")
        self.assertEqual(fm["inf_val"], "Infinity")
        self.assertIsInstance(fm["blob"], str)
        self.assertEqual(fm["metadata"]["owner"], "team")

    def test_rejects_malformed_frontmatter(self) -> None:
        cases = [
            b"name: alpha\ndescription: no opening delimiter\n---\n",
            b"---\nname: alpha\ndescription: missing closing delimiter\n",
            b"---\nname: alpha\n\tdescription: tab indent\n---\n",
            b"---\nname: alpha\ndescription: \"unclosed quote\n---\n",
            b"---\nname: alpha\ndescription: \"closed\" trailing\n---\n",
            b"---\nname: alpha\ndescription: 'unclosed single\n---\n",
            b"---\nname: alpha\ndescription: 'closed' trailing\n---\n",
            b"---\nname: alpha\nname: duplicate\ndescription: ok\n---\n",
            b"---\nname: alpha\ndescription: unquoted: colon value\n---\n",
            b"---\nname: alpha\ndescription: ok\nmeta:\n  bad: \"unclosed\n---\n",
            b"---\nname: alpha\ndescription: ok\ntags: {a: b: c}\n---\n",
            b"---\nname: alpha\ndescription: *undefined_alias\n---\n",
            b"---\nmissing_colon_line\n---\n",
            b"---\n- list_not_mapping\n---\n",
            b"---\nname: alpha\ntags: [unclosed, list\ndescription: ok\n---\n",
            b"\xff\xfeinvalid utf8",
        ]
        for raw in cases:
            with self.assertRaises(release_mod.FrontmatterError, msg=f"Should reject {raw!r}"):
                release_mod.parse_yaml_frontmatter(raw)


class RealRepoValidationTests(unittest.TestCase):
    def test_validates_all_real_skills_and_cdpath_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "agypo"
            os.symlink(str(REPO_ROOT), str(link))
            env = os.environ.copy()
            env["AGYPO_REPO_DIR"] = str(REPO_ROOT)
            env["AGYPO_PLUGIN_LINK"] = str(link)
            env["CDPATH"] = "."

            proc_status = subprocess.run(
                ["bash", str(RELEASE_SH), "status", "--json"],
                cwd=str(REPO_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            self.assertEqual(proc_status.returncode, 0, proc_status.stderr)
            status_json = json.loads(proc_status.stdout)
            self.assertTrue(status_json["healthy"], status_json)
            self.assertRegex(status_json["deployed_sha"], r"^[0-9a-f]{40}$")
            skills_svc = next(s for s in status_json["services"] if s["name"] == "skills-catalog")
            self.assertGreaterEqual(skills_svc["skill_count"], 57)

            proc_health = subprocess.run(
                [str(RELEASE_SH), "health", "--since-ms", "0", "--observe-sec", "0", "--json"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            self.assertEqual(proc_health.returncode, 0, proc_health.stderr)
            health_json = json.loads(proc_health.stdout)
            self.assertTrue(health_json["ok"], health_json)
            self.assertEqual(health_json["checks_run"], 1)
            self.assertEqual(health_json["failed_files"], [])
            self.assertGreaterEqual(health_json["evidence"]["skill_count"], 57)

            isolated_deploy = Path(tmp) / "deploy_copy"
            isolated_deploy.mkdir()
            shutil.copy2(RELEASE_SH, isolated_deploy / "release.sh")
            shutil.copy2(DEPLOY_DIR / "release.py", isolated_deploy / "release.py")
            env_no_flag = {k: v for k, v in env.items() if k != "PYTHONDONTWRITEBYTECODE"}
            proc_copy = subprocess.run(
                [str(isolated_deploy / "release.sh"), "status", "--json"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env_no_flag,
            )
            self.assertEqual(proc_copy.returncode, 0, proc_copy.stderr)
            self.assertFalse((isolated_deploy / "__pycache__").exists())


class ReleaseContractTests(unittest.TestCase):
    def test_status_variants_and_git_env_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = IsolatedPluginEnv(Path(tmp))

            rc, data, _ = env.run_cli(
                "status",
                "--json",
                env_overrides={
                    "GIT_DIR": str(Path(tmp) / "bogus-git-dir"),
                    "RUBYOPT": "-rnonexistent_gem_from_rbenv",
                    "AGYPO_HEALTH_INTERVAL_SEC": "",
                },
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["deployed_sha"], env.v1)
            self.assertTrue(data["healthy"])
            self.assertEqual(
                {s["name"] for s in data["services"]},
                {"plugin-symlink", "plugin-manifest", "skills-catalog"},
            )
            self.assertTrue(any("no background daemon" in n for n in data["notes"]))

            # Symlink pointing to another valid git repo at a different SHA
            other_repo = Path(tmp) / "other-agypo"
            git(Path(tmp), "clone", "--no-hardlinks", "-b", "main", str(env.origin), str(other_repo))
            git(other_repo, "config", "user.name", "Other")
            git(other_repo, "config", "user.email", "other@example.com")
            (other_repo / "README.md").write_text("other\n", encoding="utf-8")
            git(other_repo, "add", "README.md")
            git(other_repo, "commit", "-m", "other commit")
            other_sha = git(other_repo, "rev-parse", "HEAD")

            env.plugin_link.unlink()
            os.symlink(str(other_repo), str(env.plugin_link))
            rc, data, _ = env.run_cli("status", "--json")
            self.assertEqual(rc, 0)
            self.assertEqual(data["deployed_sha"], other_sha)
            self.assertFalse(data["healthy"])
            symlink_svc = next(s for s in data["services"] if s["name"] == "plugin-symlink")
            self.assertFalse(symlink_svc["healthy"])

            # Non-symlink regular directory at plugin_link
            env.plugin_link.unlink()
            env.plugin_link.mkdir()
            rc, data, _ = env.run_cli("status", "--json")
            self.assertEqual(rc, 0)
            self.assertFalse(data["healthy"])
            shutil.rmtree(env.plugin_link)

            # Dangling symlink
            os.symlink(str(Path(tmp) / "does-not-exist"), str(env.plugin_link))
            rc, data, _ = env.run_cli("status", "--json")
            self.assertEqual(rc, 0)
            self.assertEqual(data["deployed_sha"], env.v1)
            self.assertFalse(data["healthy"])

            # Symlink pointing to repo subdirectory should not inspect subdir as repo root
            env.plugin_link.unlink()
            os.symlink(str(env.repo / "skills"), str(env.plugin_link))
            rc, data, _ = env.run_cli("status", "--json")
            self.assertEqual(rc, 0)
            self.assertFalse(data["healthy"])

            # Restore symlink and corrupt plugin.json
            env.plugin_link.unlink()
            os.symlink(str(env.repo), str(env.plugin_link))
            (env.repo / "plugin.json").write_text("{bad json", encoding="utf-8")
            rc, data, _ = env.run_cli("status", "--json")
            self.assertEqual(rc, 0)
            self.assertFalse(data["healthy"])
            manifest_svc = next(s for s in data["services"] if s["name"] == "plugin-manifest")
            self.assertFalse(manifest_svc["healthy"])

            # Bare repo / non-git repo exits 1 with status schema
            bare_repo = Path(tmp) / "bare.git"
            git(Path(tmp), "clone", "--bare", str(env.origin), str(bare_repo))
            rc, data, _ = env.run_cli(
                "status",
                "--json",
                env_overrides={
                    "AGYPO_REPO_DIR": str(bare_repo),
                    "AGYPO_PLUGIN_LINK": str(Path(tmp) / "missing-link"),
                },
            )
            self.assertEqual(rc, 1)
            self.assertIn("deployed_sha", data)
            self.assertIn("healthy", data)
            self.assertIn("services", data)
            self.assertIn("notes", data)
            self.assertFalse(data["healthy"])

            # Git timeout preserves status JSON schema instead of unhandled exception
            rc, data, _ = env.run_cli(
                "status",
                "--json",
                env_overrides={"AGYPO_GIT_TIMEOUT_SEC": "0.00001"},
            )
            self.assertEqual(rc, 1)
            self.assertIn("deployed_sha", data)
            self.assertIn("healthy", data)
            self.assertIn("services", data)
            self.assertIn("notes", data)
            self.assertFalse(data["healthy"])

    def test_deploy_fast_forward_idempotent_dirty_non_ff_fetch_error_and_detached_head(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = IsolatedPluginEnv(Path(tmp))
            v2 = env.commit_upstream(
                "v2: add gamma skill",
                {
                    "skills/gamma/SKILL.md": (
                        "---\nname: gamma\ndescription: Gamma skill\n---\n\n# Gamma\n"
                    )
                },
            )

            # Dirty untracked file refused (even if status.showUntrackedFiles=no in repo config)
            git(env.repo, "config", "status.showUntrackedFiles", "no")
            (env.repo / "untracked.txt").write_text("dirty\n", encoding="utf-8")
            rc, data, _ = env.run_cli("deploy", "--target", v2, "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(data["ok"])
            self.assertEqual(data["previous_sha"], env.v1)
            self.assertEqual(data["deployed_sha"], env.v1)
            self.assertTrue(data["dirty_files"])
            self.assertEqual(git(env.repo, "rev-parse", "HEAD"), env.v1)
            (env.repo / "untracked.txt").unlink()
            git(env.repo, "config", "--unset", "status.showUntrackedFiles")

            # Dirty tracked modification refused
            alpha_md = env.repo / "skills" / "alpha" / "SKILL.md"
            orig_alpha = alpha_md.read_text(encoding="utf-8")
            alpha_md.write_text(orig_alpha + "\nextra\n", encoding="utf-8")
            rc, data, _ = env.run_cli("deploy", "--target", v2, "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(data["ok"])
            self.assertTrue(data["dirty_files"])
            alpha_md.write_text(orig_alpha, encoding="utf-8")

            # Unknown commit SHA refused
            rc, data, _ = env.run_cli("deploy", "--target", "deadbeef1234567", "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(data["ok"])
            self.assertEqual(git(env.repo, "rev-parse", "HEAD"), env.v1)

            # Fetch failure (invalid remote) refused cleanly
            rc, data, _ = env.run_cli(
                "deploy",
                "--target",
                v2,
                "--json",
                env_overrides={"AGYPO_GIT_REMOTE": "nonexistent-remote"},
            )
            self.assertEqual(rc, 1)
            self.assertFalse(data["ok"])
            self.assertEqual(git(env.repo, "rev-parse", "HEAD"), env.v1)

            # Successful fast-forward deploy via bash deploy/release.sh
            rc, data, _ = env.run_cli("deploy", "--target", v2[:12], "--json", via_bash=True)
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            self.assertEqual(data["previous_sha"], env.v1)
            self.assertEqual(data["target_sha"], v2)
            self.assertEqual(data["deployed_sha"], v2)
            self.assertEqual(data["skill_count"], 3)
            self.assertEqual(data["failed_files"], [])
            self.assertEqual(git(env.repo, "rev-parse", "HEAD"), v2)

            # Idempotent re-deploy to same SHA
            rc, data, _ = env.run_cli("deploy", "--target", v2, "--json")
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            self.assertEqual(data["previous_sha"], v2)
            self.assertEqual(data["deployed_sha"], v2)

            # Older commit refused (not fast-forward)
            rc, data, _ = env.run_cli("deploy", "--target", env.v1, "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(data["ok"])
            self.assertEqual(git(env.repo, "rev-parse", "HEAD"), v2)

            # Diverged non-fast-forward commit refused
            git(env.origin, "checkout", env.v1)
            v_diverged = env.commit_upstream(
                "diverged branch commit",
                {"skills/delta/SKILL.md": "---\nname: delta\ndescription: Delta\n---\n"},
                branch="diverged",
            )
            rc, data, _ = env.run_cli("deploy", "--target", v_diverged, "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(data["ok"])
            self.assertEqual(git(env.repo, "rev-parse", "HEAD"), v2)

            # Deploy and rollback work on detached HEAD
            git(env.origin, "checkout", "main")
            v3 = env.commit_upstream(
                "v3: add epsilon skill",
                {"skills/epsilon/SKILL.md": "---\nname: epsilon\ndescription: Epsilon\n---\n"},
            )
            git(env.repo, "checkout", "--detach", v2)
            rc, data, _ = env.run_cli("deploy", "--target", v3, "--json")
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            self.assertEqual(data["deployed_sha"], v3)
            self.assertEqual(git(env.repo, "rev-parse", "HEAD"), v3)

            rc, rb, _ = env.run_cli("rollback", "--to", v2, "--json")
            self.assertEqual(rc, 0)
            self.assertTrue(rb["ok"])
            self.assertEqual(rb["deployed_sha"], v2)
            self.assertEqual(git(env.repo, "rev-parse", "HEAD"), v2)

            # Broken symlink fails deploy validation
            env.plugin_link.unlink()
            rc, data, _ = env.run_cli("deploy", "--target", v2, "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(data["ok"])
            self.assertIn(str(env.plugin_link), data["failed_files"])

    def test_deploy_reports_invalid_skill_and_invalid_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = IsolatedPluginEnv(Path(tmp))
            v_bad_skill = env.commit_upstream(
                "bad skill frontmatter",
                {
                    "skills/broken/SKILL.md": (
                        "---\nname: broken\ndescription: \"unterminated\n---\n"
                    )
                },
            )
            rc, data, _ = env.run_cli("deploy", "--target", v_bad_skill, "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(data["ok"])
            self.assertEqual(data["previous_sha"], env.v1)
            self.assertEqual(data["deployed_sha"], v_bad_skill)
            self.assertIn("skills/broken/SKILL.md", data["failed_files"])

            v_bad_manifest = env.commit_upstream(
                "fix skill but break plugin.json",
                {
                    "skills/broken/SKILL.md": (
                        "---\nname: broken\ndescription: fixed\n---\n"
                    ),
                    "plugin.json": json.dumps({"name": "agypo", "description": ""}),
                },
            )
            rc, data, _ = env.run_cli("deploy", "--target", v_bad_manifest, "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(data["ok"])
            self.assertIn("plugin.json", data["failed_files"])

    def test_health_window_mid_window_failures_and_head_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = IsolatedPluginEnv(Path(tmp))
            v2 = env.commit_upstream(
                "v2: add gamma",
                {"skills/gamma/SKILL.md": "---\nname: gamma\ndescription: Gamma\n---\n"},
            )
            git(env.repo, "fetch", "origin")

            (env.repo / "skills" / ".DS_Store").write_bytes(b"\x00\x00")

            # Zero-second window runs exactly 1 check
            rc, data, _ = env.run_cli(
                "health", "--since-ms", "1234", "--observe-sec", "0", "--json"
            )
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            self.assertEqual(data["since_ms"], 1234)
            self.assertEqual(data["checks_run"], 1)
            self.assertEqual(data["failed_files"], [])

            # Multi-check window runs >= 2 checks
            rc, data, _ = env.run_cli(
                "health",
                "--since-ms",
                "0",
                "--observe-sec",
                "0.4",
                "--json",
                env_overrides={"AGYPO_HEALTH_INTERVAL_SEC": "0.05"},
            )
            self.assertEqual(rc, 0)
            self.assertTrue(data["ok"])
            self.assertGreaterEqual(data["checks_run"], 2)

            # Mid-window SKILL.md corruption returns immediately
            target_skill = env.repo / "skills" / "alpha" / "SKILL.md"
            orig_skill = target_skill.read_text(encoding="utf-8")

            def corrupt_later() -> None:
                time.sleep(0.25)
                target_skill.write_text("---\nname: alpha\n---\n", encoding="utf-8")

            worker = threading.Thread(target=corrupt_later, daemon=True)
            t0 = time.monotonic()
            worker.start()
            rc, data, _ = env.run_cli(
                "health",
                "--since-ms",
                "0",
                "--observe-sec",
                "5",
                "--json",
                env_overrides={"AGYPO_HEALTH_INTERVAL_SEC": "0.05"},
            )
            elapsed = time.monotonic() - t0
            worker.join(timeout=2.0)

            self.assertEqual(rc, 1)
            self.assertFalse(data["ok"])
            self.assertLess(elapsed, 2.5, f"health waited too long after failure: {elapsed:.2f}s")
            self.assertIn("skills/alpha/SKILL.md", data["failed_files"])
            self.assertGreaterEqual(data["checks_run"], 2)

            target_skill.write_text(orig_skill, encoding="utf-8")

            # Mid-window symlink break returns immediately
            def break_symlink_later() -> None:
                time.sleep(0.25)
                env.plugin_link.unlink()

            worker2 = threading.Thread(target=break_symlink_later, daemon=True)
            t0 = time.monotonic()
            worker2.start()
            rc, data, _ = env.run_cli(
                "health",
                "--since-ms",
                "0",
                "--observe-sec",
                "5",
                "--json",
                env_overrides={"AGYPO_HEALTH_INTERVAL_SEC": "0.05"},
            )
            elapsed = time.monotonic() - t0
            worker2.join(timeout=2.0)

            self.assertEqual(rc, 1)
            self.assertFalse(data["ok"])
            self.assertLess(elapsed, 2.5, f"health waited too long after symlink break: {elapsed:.2f}s")
            self.assertIn(str(env.plugin_link), data["failed_files"])
            self.assertGreaterEqual(data["checks_run"], 2)

            os.symlink(str(env.repo), str(env.plugin_link))

            # Mid-window HEAD drift detected immediately
            def mutate_head_later() -> None:
                time.sleep(0.25)
                git(env.repo, "merge", "--ff-only", v2)

            worker3 = threading.Thread(target=mutate_head_later, daemon=True)
            t0 = time.monotonic()
            worker3.start()
            rc, data, _ = env.run_cli(
                "health",
                "--since-ms",
                "0",
                "--observe-sec",
                "5",
                "--json",
                env_overrides={"AGYPO_HEALTH_INTERVAL_SEC": "0.05"},
            )
            elapsed = time.monotonic() - t0
            worker3.join(timeout=2.0)

            self.assertEqual(rc, 1)
            self.assertFalse(data["ok"])
            self.assertLess(elapsed, 2.5)
            self.assertTrue(any("HEAD changed" in e for e in data["errors"]))

    def test_health_detects_all_corruption_classes(self) -> None:
        def check_failure(setup_fn, expected_failed_path: str) -> None:
            with tempfile.TemporaryDirectory() as tmp:
                env = IsolatedPluginEnv(Path(tmp))
                setup_fn(env)
                rc, data, _ = env.run_cli(
                    "health", "--since-ms", "0", "--observe-sec", "0", "--json"
                )
                self.assertEqual(rc, 1, f"Expected failure for {expected_failed_path}, got {data}")
                self.assertFalse(data["ok"])
                self.assertIn(expected_failed_path, data["failed_files"])

        check_failure(
            lambda e: (e.repo / "plugin.json").write_text("not-json", encoding="utf-8"),
            "plugin.json",
        )
        check_failure(
            lambda e: (e.repo / "skills" / "empty-dir").mkdir(),
            "skills/empty-dir/SKILL.md",
        )
        check_failure(
            lambda e: (e.repo / "skills" / "stray.txt").write_text("nope", encoding="utf-8"),
            "skills/stray.txt",
        )
        check_failure(
            lambda e: (e.repo / "skills" / "alpha" / "SKILL.md").write_text(
                '---\nname: alpha\ndescription: "unclosed\n---\n', encoding="utf-8"
            ),
            "skills/alpha/SKILL.md",
        )
        check_failure(
            lambda e: (e.repo / "skills" / "alpha" / "SKILL.md").write_text(
                "---\ndescription: missing name\n---\n", encoding="utf-8"
            ),
            "skills/alpha/SKILL.md",
        )
        check_failure(
            lambda e: (e.repo / "skills" / "alpha" / "SKILL.md").write_text(
                "---\nname: alpha\n---\n", encoding="utf-8"
            ),
            "skills/alpha/SKILL.md",
        )
        check_failure(
            lambda e: (e.repo / "skills" / "alpha" / "SKILL.md").write_text(
                "---\nname: alpha\ndescription: missing close\n", encoding="utf-8"
            ),
            "skills/alpha/SKILL.md",
        )
        check_failure(
            lambda e: (e.repo / "skills" / "beta" / "SKILL.md").write_text(
                "---\nname: alpha\ndescription: duplicate name\n---\n", encoding="utf-8"
            ),
            "skills/beta/SKILL.md",
        )

        with tempfile.TemporaryDirectory() as tmp:
            env = IsolatedPluginEnv(Path(tmp))
            other = Path(tmp) / "other-dir"
            other.mkdir()
            env.plugin_link.unlink()
            os.symlink(str(other), str(env.plugin_link))
            rc, data, _ = env.run_cli("health", "--since-ms", "0", "--observe-sec", "0", "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(data["ok"])
            self.assertIn(str(env.plugin_link), data["failed_files"])

    def test_rollback_guards_ds_store_cleanup_broken_symlink_and_full_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = IsolatedPluginEnv(Path(tmp))

            v2 = env.commit_upstream(
                "v2: add gamma",
                {
                    "skills/gamma/SKILL.md": (
                        "---\nname: gamma\ndescription: Gamma skill\n---\n"
                    )
                },
            )
            v3_broken = env.commit_upstream(
                "v3: broken skill frontmatter",
                {
                    "skills/gamma/SKILL.md": (
                        "---\nname: gamma\ndescription: \"broken quote\n---\n"
                    )
                },
            )

            # 1) deploy v1 -> v2 succeeds
            rc, d2, _ = env.run_cli("deploy", "--target", v2, "--json")
            self.assertEqual(rc, 0)
            self.assertTrue(d2["ok"])
            self.assertEqual(d2["previous_sha"], env.v1)
            self.assertEqual(d2["deployed_sha"], v2)

            # Simulate macOS Finder dropping nested .DS_Store inside skills/gamma/references/
            nested_ref = env.repo / "skills" / "gamma" / "references"
            nested_ref.mkdir(parents=True, exist_ok=True)
            (nested_ref / ".DS_Store").write_bytes(b"\x00\x00")

            # 2) deploy v2 -> v3_broken fails validation with broken file list
            rc, d3, _ = env.run_cli("deploy", "--target", v3_broken, "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(d3["ok"])
            self.assertEqual(d3["previous_sha"], v2)
            self.assertEqual(d3["deployed_sha"], v3_broken)
            self.assertIn("skills/gamma/SKILL.md", d3["failed_files"])

            # 3) health detects the broken state immediately
            rc, h3, _ = env.run_cli("health", "--since-ms", "0", "--observe-sec", "0", "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(h3["ok"])
            self.assertIn("skills/gamma/SKILL.md", h3["failed_files"])

            # 4) rollback refuses dirty working tree
            (env.repo / "dirty.txt").write_text("oops", encoding="utf-8")
            rc, rb_dirty, _ = env.run_cli("rollback", "--to", env.v1, "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(rb_dirty["ok"])
            self.assertEqual(git(env.repo, "rev-parse", "HEAD"), v3_broken)
            (env.repo / "dirty.txt").unlink()

            # 5) rollback refuses unknown target SHA
            rc, rb_unknown, _ = env.run_cli("rollback", "--to", "abcdef0123456", "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(rb_unknown["ok"])
            self.assertEqual(git(env.repo, "rev-parse", "HEAD"), v3_broken)

            # 6) rollback to v1 succeeds even with leftover skills/gamma/.DS_Store
            rc, rb_ok, _ = env.run_cli("rollback", "--to", env.v1, "--json")
            self.assertEqual(rc, 0, rb_ok)
            self.assertTrue(rb_ok["ok"])
            self.assertEqual(rb_ok["previous_sha"], v3_broken)
            self.assertEqual(rb_ok["target_sha"], env.v1)
            self.assertEqual(rb_ok["deployed_sha"], env.v1)
            self.assertEqual(rb_ok["skill_count"], 2)
            self.assertEqual(rb_ok["failed_files"], [])
            self.assertEqual(git(env.repo, "rev-parse", "HEAD"), env.v1)

            # 7) status confirms deployed_sha == v1 and healthy == true
            rc, st, _ = env.run_cli("status", "--json")
            self.assertEqual(rc, 0)
            self.assertEqual(st["deployed_sha"], env.v1)
            self.assertTrue(st["healthy"])

            # 8) rollback to a broken commit fails verification gate
            rc, rb_broken, _ = env.run_cli("rollback", "--to", v3_broken, "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(rb_broken["ok"])
            self.assertEqual(rb_broken["deployed_sha"], v3_broken)
            self.assertIn("skills/gamma/SKILL.md", rb_broken["failed_files"])

            # 9) rollback fails verification gate when symlink is broken
            env.plugin_link.unlink()
            rc, rb_nolink, _ = env.run_cli("rollback", "--to", env.v1, "--json")
            self.assertEqual(rc, 1)
            self.assertFalse(rb_nolink["ok"])
            self.assertEqual(rb_nolink["deployed_sha"], env.v1)
            self.assertIn(str(env.plugin_link), rb_nolink["failed_files"])

    def test_cli_errors_always_emit_single_valid_json_on_stdout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = IsolatedPluginEnv(Path(tmp))
            bad_invocations = [
                (),
                ("unknown-cmd",),
                ("deploy",),
                ("deploy", "--target", "not-a-sha!"),
                ("deploy", "--target=--evil"),
                ("rollback", "--to", "123"),
                ("health", "--observe-sec", "-1"),
                ("health", "--since-ms", "-5"),
                ("health", "--observe-sec", "nan"),
                ("status", "--bogus-flag"),
            ]
            for argv in bad_invocations:
                rc, payload, stderr = env.run_cli(*argv)
                self.assertNotEqual(rc, 0, f"Expected nonzero exit for {argv}")
                self.assertFalse(payload["ok"], f"Expected ok=false for {argv}")
                self.assertTrue(payload.get("errors"), f"Expected errors for {argv}")
                self.assertTrue(stderr.strip(), f"Expected diagnostic stderr for {argv}")


if __name__ == "__main__":
    unittest.main()
