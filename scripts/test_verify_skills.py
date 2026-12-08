from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from verify_skills import parse_yaml_frontmatter, verify_repo


SCRIPT = Path(__file__).resolve().with_name("verify_skills.py")
REPO_ROOT = SCRIPT.parents[1]
MANIFEST = {"name": "example", "description": "Test plugin"}
HEADER = "---\nname: alpha\ndescription: Alpha skill\n---\n"


class RepositoryVerificationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "repo"
        self.skill = self.root / "skills" / "alpha"
        self.skill.mkdir(parents=True)
        self.doc = self.skill / "SKILL.md"
        self.doc.write_text(HEADER, encoding="utf-8")
        self.manifest = self.root / "plugin.json"
        self.manifest.write_text(json.dumps(MANIFEST), encoding="utf-8")

    def assert_valid(self, *, skills=1, links=0):
        report = verify_repo(self.root)
        self.assertTrue(report.ok, report.issues)
        self.assertEqual((report.skill_count, report.link_count), (skills, links))

    def assert_issue(self, category, path, detail=""):
        report = verify_repo(self.root)
        self.assertFalse(report.ok)
        self.assertTrue(any(issue.category == category and issue.path == path and detail in issue.message
                            for issue in report.issues), report.issues)

    def test_real_repository(self):
        report = verify_repo(REPO_ROOT)
        self.assertTrue(report.ok, report.issues)
        self.assertGreaterEqual(report.skill_count, 57)
        self.assertGreater(report.link_count, 0)

    def test_required_fields_and_invalid_frontmatter(self):
        for content in [
            b"name: alpha\ndescription: Alpha\n---\n",
            b"---\nname: alpha\ndescription: Alpha\n",
            b"---\nname: alpha\n---\n",
            b"---\nname: alpha\ndescription: '   '\n---\n",
            b"---\nname: alpha\ndescription: null\n---\n",
            b"---\nname: alpha\ndescription: false\n---\n",
            b"---\nname: alpha\ndescription: .nan\n---\n",
            b"---\nname: alpha\ndescription: .inf\n---\n",
            b"---\nname: alpha\ndescription: 2026-12-03\n---\n",
            b"---\nname: alpha\ndescription: !!binary /+8=\n---\n",
            b"---\nname: alpha\ndescription:\n  - not a string\n---\n",
            b"---\nname: alpha\ndescription:  # empty\n---\n",
            b"---\ndescription: Alpha\n---\n",
            b"---\nname: ''\ndescription: Alpha\n---\n",
            b"---\nname: beta\ndescription: Alpha\n---\n",
            b"---\nname: alpha\nname: alpha\ndescription: Alpha\n---\n",
            b"---\nname: alpha\n\tdescription: Alpha\n---\n",
            b"---\nname: alpha\ndescription: 'open\n---\n",
            b'---\nname: alpha\ndescription: "open\n---\n',
            b"---\nname: alpha\ndescription: 'closed' junk\n---\n",
            b'---\nname: alpha\ndescription: "closed" junk\n---\n',
            b"---\nname: alpha\ndescription: unquoted: value\n---\n",
            b"---\nname: alpha\ndescription: Alpha\nbroken line\n---\n",
            b"---\nname: alpha\ndescription: Alpha\nmeta:\n  key: 1\n  key: 2\n---\n",
            b'---\nname: alpha\ndescription: Alpha\nmeta: {"key":1, key: 2}\n---\n',
            b"---\nname: alpha\ndescription: Alpha\n@metadata: value\n---\n",
            b"---\nname: alpha\ndescription: \xff\n---\n",
        ]:
            with self.subTest(content=content):
                self.doc.write_bytes(content)
                self.assert_issue("skills-frontmatter", "skills/alpha/SKILL.md")

    def test_quoted_values_comments_and_nested_metadata(self):
        content = (
            "---  \n# metadata\n"
            '"name": "alph\\u0061"  # exact directory name\n'
            "description: 'It''s a skill #1'  # comment\n"
            'escapes: "\\"\\\\\\n\\t"\n'
            "metadata:\n"
            "  label: tag#kept  # ignored\n"
            "  items:\n"
            "    - one\n"
            "    - name: two\n"
            "      enabled: true\n"
            "  tags: [one, 'two #tag'] # comment\n"
            "  note: plain text\n"
            "    on two lines\n"
            "  quote: 'also on\n"
            "    two lines'\n"
            "...\n"
        )
        self.doc.write_text(content, encoding="utf-8")
        self.assert_valid()
        values = parse_yaml_frontmatter(self.doc.read_bytes())
        self.assertEqual(values["description"], "It's a skill #1")
        self.assertEqual(values["escapes"], '"\\\n\t')
        self.assertEqual(values["metadata"], {
            "label": "tag#kept",
            "items": ["one", {"name": "two", "enabled": True}],
            "tags": ["one", "two #tag"],
            "note": "plain text on two lines",
            "quote": "also on two lines",
        })

    def test_block_scalar_folding_and_chomping(self):
        for marker, expected in [
            ("|", "first\nsecond\n"), ("|-", "first\nsecond"), ("|+", "first\nsecond\n\n"),
            ("|2-", "first\nsecond"),
            (">", "first second\n"), (">-", "first second"), (">+", "first second\n\n"),
        ]:
            with self.subTest(marker=marker):
                content = f"---\nname: alpha\ndescription: {marker} # lines\n  first\n  second\n\n\n---\n"
                self.doc.write_text(content, encoding="utf-8")
                self.assert_valid()
                self.assertEqual(parse_yaml_frontmatter(self.doc.read_bytes())["description"], expected)

    def test_catalog_contents_and_uniqueness(self):
        skills = self.skill.parent
        (skills / ".DS_Store").touch()
        dotted = skills / "removed" / "nested"
        dotted.mkdir(parents=True)
        (dotted / ".DS_Store").touch()
        self.assert_valid()

        beta = skills / "beta"
        beta.mkdir()
        self.assert_issue("skills-frontmatter", "skills/beta/SKILL.md")
        (beta / "SKILL.md").write_text(HEADER, encoding="utf-8")
        self.assert_issue("skills-frontmatter", "skills/beta/SKILL.md", "Duplicate name")
        (skills / "unexpected.txt").touch()
        self.assert_issue("skills-frontmatter", "skills/unexpected.txt")

    def test_missing_or_empty_catalog(self):
        self.doc.unlink()
        self.skill.rmdir()
        self.assert_issue("skills-frontmatter", "skills")
        self.skill.parent.rmdir()
        self.assert_issue("skills-frontmatter", "skills")

    def test_broken_links_in_skill_and_playbook(self):
        self.doc.write_text(HEADER + "[missing](./missing.md)\n", encoding="utf-8")
        playbooks = self.skill / "playbooks"
        playbooks.mkdir()
        (playbooks / "run.md").write_text("[missing](../missing.md)", encoding="utf-8")
        report = verify_repo(self.root)
        self.assertEqual(report.link_count, 2)
        self.assertEqual([(issue.category, issue.path) for issue in report.issues], [
            ("relative-links", "skills/alpha/SKILL.md"),
            ("relative-links", "skills/alpha/playbooks/run.md"),
        ])

    def test_code_fences_inline_code_and_external_links(self):
        (self.skill / "references").mkdir()
        target = self.skill / "references" / "real (#1).md"
        target.touch()
        self.doc.write_text(HEADER + (
            "````python\n[x](./missing.md)\n```\n~~~\n[x](./still-missing.md)\n`````\n"
            "~~~\n[x](./missing.md)\n~~~~\n"
            "`[fake](./missing.md)` and `` ` [fake](./missing.md) ``\n"
            "`code spanning\n[fake](missing.md)`\n"
            "[`ref`](<references/real (%231).md?query#part> 'Title')\n"
            '![image](references/real%20(%231).md#part "Title")\n'
            "[dir](references/) [here](#anchor) [root](/absolute.md) "
            "[web](https://example.org) [mail](mailto:hi@example.org)\n"
        ), encoding="utf-8")
        self.assert_valid(links=3)
        target.unlink()
        report = verify_repo(self.root)
        self.assertEqual(len(report.issues), 2)
        self.assertTrue(all("real (#1).md" in issue.message for issue in report.issues))

    def test_reference_style_links(self):
        guide = self.skill / "guide.md"
        guide.write_text("# Guide\n", encoding="utf-8")
        self.doc.write_text(
            HEADER + (
                "See [Guide][guide] and [External][ext].\n\n"
                "[guide]: ./guide.md \"Guide\"\n"
                "[ext]: https://example.org\n"
            ),
            encoding="utf-8",
        )
        self.assert_valid(links=1)

        self.doc.write_text(
            HEADER + (
                "See [Guide][guide].\n\n"
                "[guide]: ./missing-guide.md\n"
            ),
            encoding="utf-8",
        )
        self.assert_issue("relative-links", "skills/alpha/SKILL.md", "missing-guide.md")

        # First-definition precedence: shadowed duplicate definition is ignored.
        self.doc.write_text(
            HEADER + (
                "See [Guide][guide].\n\n"
                "[guide]: ./SKILL.md\n"
                "[GUIDE]: ./missing-guide.md\n"
            ),
            encoding="utf-8",
        )
        self.assert_valid(links=1)

    def test_inline_parenthesized_titles_multiline_and_character_references(self):
        self.doc.write_text(
            HEADER + "[Guide](./S&#75;ILL.md)\n",
            encoding="utf-8",
        )
        self.assert_valid(links=1)

        for body in [
            "[Guide](./missing-guide.md (Guide title))\n",
            "[Guide](\n  ./missing-guide.md\n  \"Guide title\"\n)\n",
        ]:
            with self.subTest(body=body):
                self.doc.write_text(HEADER + body, encoding="utf-8")
                self.assert_issue("relative-links", "skills/alpha/SKILL.md", "missing-guide.md")

    def test_comment_fences_cross_paragraph_backticks_and_playbook_thematic_breaks(self):
        self.doc.write_text(
            HEADER + "<!--\n```\n-->\n\n[Guide](./missing-guide.md)\n",
            encoding="utf-8",
        )
        self.assert_issue("relative-links", "skills/alpha/SKILL.md", "missing-guide.md")

        self.doc.write_text(
            HEADER + "An unmatched ` here.\n\n[Guide](./missing-guide.md)\n\nAnother unmatched ` here.\n",
            encoding="utf-8",
        )
        self.assert_issue("relative-links", "skills/alpha/SKILL.md", "missing-guide.md")

        self.doc.write_text(HEADER, encoding="utf-8")
        playbooks = self.skill / "playbooks"
        playbooks.mkdir()
        (playbooks / "bug-fix.md").write_text(
            "---\n\n[Guide](./missing-guide.md)\n\n---\n",
            encoding="utf-8",
        )
        self.assert_issue("relative-links", "skills/alpha/playbooks/bug-fix.md", "missing-guide.md")

    def test_blockquote_refs_indented_code_blocks_and_percent_encoded_colons(self):
        playbooks = self.skill / "playbooks"
        playbooks.mkdir()
        playbook = playbooks / "guide.md"

        # Reference link definition inside blockquote is validated.
        playbook.write_text(
            "> See [Guide][guide].\n>\n> [guide]: ./missing.md\n",
            encoding="utf-8",
        )
        self.assert_issue("relative-links", "skills/alpha/playbooks/guide.md", "missing.md")

        # Indented code block after blank line is ignored.
        playbook.write_text(
            "Example:\n\n    [example](./missing.md)\n",
            encoding="utf-8",
        )
        self.assert_valid(links=0)

        # Percent-encoded colon is still treated as a relative path, not a URI scheme.
        playbook.unlink()
        self.doc.write_text(HEADER + "[Guide](guide%3Av2.md)\n", encoding="utf-8")
        self.assert_issue("relative-links", "skills/alpha/SKILL.md", "guide:v2.md")

    def test_blockquote_fence_termination_list_fences_and_ref_def_block_context(self):
        # Unclosed fence inside blockquote ends when blockquote ends.
        self.doc.write_text(
            HEADER + "> ```md\n> Example\n\n[Missing](./missing.md)\n",
            encoding="utf-8",
        )
        self.assert_issue("relative-links", "skills/alpha/SKILL.md", "missing.md")

        # Reference definition cannot interrupt a paragraph.
        self.doc.write_text(
            HEADER + (
                "A paragraph.\n"
                "[guide]: ./SKILL.md\n\n"
                "See [Guide][guide].\n\n"
                "[guide]: ./missing.md\n"
            ),
            encoding="utf-8",
        )
        self.assert_issue("relative-links", "skills/alpha/SKILL.md", "missing.md")

        # Fenced code block inside a 4-space ordered list item is masked.
        self.doc.write_text(
            HEADER + "10. Example:\n    ```md\n\n    [example](./missing.md)\n    ```\n",
            encoding="utf-8",
        )
        self.assert_valid(links=0)

    def test_ignores_links_in_frontmatter_and_html_comments(self):
        real = self.skill / "real.md"
        real.write_text("# Real\n", encoding="utf-8")
        self.doc.write_text(
            '---\n'
            'name: alpha\n'
            'description: "Show [Guide](missing-guide.md) as an example"\n'
            '---\n\n'
            '<!-- [Hidden](./missing-hidden.md) -->\n'
            '<!--\n\n[Multi](./missing-multi.md)\n\n-->\n'
            'Literal `<!--` followed by [Real](./real.md).\n',
            encoding="utf-8",
        )
        self.assert_valid(links=1)
        real.unlink()
        self.assert_issue("relative-links", "skills/alpha/SKILL.md", "real.md")

    def test_links_require_the_correct_target_type(self):
        (self.skill / "folder").mkdir()
        for link in ["folder", "SKILL.md/"]:
            with self.subTest(link=link):
                self.doc.write_text(HEADER + f"[bad]({link})\n", encoding="utf-8")
                self.assert_issue("relative-links", "skills/alpha/SKILL.md", link)

    def test_traversal_and_symlinks_outside_repository(self):
        outside = self.root.parent / "outside.md"
        outside.touch()
        (self.skill / "escape.md").symlink_to(outside)
        for target in ("../../../outside.md", "%2e%2e/%2e%2e/%2e%2e/outside.md", "escape.md"):
            with self.subTest(target=target):
                self.doc.write_text(HEADER + f"[bad]({target})\n", encoding="utf-8")
                self.assert_issue("relative-links", "skills/alpha/SKILL.md", "outside the repository")
        self.manifest.write_text(json.dumps({**MANIFEST, "icon": "skills/alpha/escape.md"}), encoding="utf-8")
        self.assert_issue("plugin-manifest", "plugin.json", "outside the repository")

    def test_manifest_must_be_utf8_json_object_and_regular_file(self):
        for content in (b"{invalid", b"\xff", b"[]", b"null", b'{"extra": NaN}'):
            with self.subTest(content=content):
                self.manifest.write_bytes(content)
                self.assert_issue("plugin-manifest", "plugin.json")
        self.manifest.unlink()
        self.assert_issue("plugin-manifest", "plugin.json")
        self.manifest.mkdir()
        self.assert_issue("plugin-manifest", "plugin.json")

    def test_invalid_manifest_fields(self):
        for manifest in [
            {"name": "example"}, {"description": "example"},
            {**MANIFEST, "name": 1}, {**MANIFEST, "description": " "},
            {**MANIFEST, "version": ""}, {**MANIFEST, "version": None},
            {**MANIFEST, "suggestedPrompts": "prompt"}, {**MANIFEST, "suggestedPrompts": [42]},
            {**MANIFEST, "suggestedPrompts": [" "]},
        ]:
            with self.subTest(manifest=manifest):
                self.manifest.write_text(json.dumps(manifest), encoding="utf-8")
                self.assert_issue("plugin-manifest", "plugin.json")

    def test_manifest_paths(self):
        for field, value in [
            ("skills", "./no-such-dir"), ("hooks", "./missing-hooks.json"),
            ("commands", ["commands/missing"]), ("license", "legal/missing"),
            ("settings", [{"nested": ["./missing"]}]),
            ("readme", "../outside"), ("main", ""),
        ]:
            with self.subTest(field=field):
                self.manifest.write_text(json.dumps({**MANIFEST, field: value}), encoding="utf-8")
                self.assert_issue("plugin-manifest", "plugin.json", field)
        manifest = {**MANIFEST, "skills": "./skills", "readme": "skills/alpha/SKILL.md",
                    "license": "Apache-2.0", "version": "1", "suggestedPrompts": ["./prompt text"],
                    "settings": {"nested": ["./skills/alpha"]}}
        self.manifest.write_text(json.dumps(manifest), encoding="utf-8")
        self.assert_valid()

    def test_cli_json_and_exit_status(self):
        for broken in (False, True):
            with self.subTest(broken=broken):
                if broken:
                    self.doc.write_text(HEADER + "[bad](missing.md)\n", encoding="utf-8")
                result = subprocess.run([sys.executable, str(SCRIPT), "--repo-root", str(self.root), "--json"],
                                        cwd=self.root.parent, capture_output=True, text=True)
                self.assertEqual(result.returncode, int(broken), result.stderr)
                data = json.loads(result.stdout)
                self.assertEqual(data["ok"], not broken)
                self.assertEqual(data["skill_count"], 1)
                self.assertEqual(data["link_count"], int(broken))
                self.assertEqual(bool(data["issues"]), broken)
                if broken:
                    self.assertEqual(data["issues"][0]["category"], "relative-links")


if __name__ == "__main__":
    unittest.main()
