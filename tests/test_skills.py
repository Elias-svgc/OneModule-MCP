#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pruebas del cargador seguro e instalador desde GitHub de Skills (skills/)."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bridge  # noqa: E402
import mod_loader  # noqa: E402
import pc_agent_mcp  # noqa: E402
import skill_loader  # noqa: E402


def _make_zip_bytes(entries: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, content in entries.items():
            zf.writestr(path, content)
    return buf.getvalue()


class SkillLoaderTests(unittest.TestCase):
    def test_single_file_and_folder_skills_with_frontmatter_and_resources(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "skills"
            sdir.mkdir()
            (sdir / "README.md").write_text("# Docs ignored\n", encoding="utf-8")
            (sdir / "quick-note.md").write_text(
                "---\nname: Quick Note\ndescription: Short single-file skill\n---\nFollow quick note steps.\n",
                encoding="utf-8",
            )
            fskill = sdir / "UI Design"
            (fskill / "templates").mkdir(parents=True)
            (fskill / "SKILL.md").write_text(
                "---\nname: UI Design Pro\ndescription: >\n  Clean component\n  guidelines.\n---\n# UI\nUse tokens.\n",
                encoding="utf-8",
            )
            (fskill / "templates" / "card.html").write_text("<div class='card'></div>\n", encoding="utf-8")

            approvals = Path(tmp) / "approvals.json"
            found, errors = skill_loader.discover_active_skills(sdir, approvals, lambda *_: True)
            self.assertEqual(errors, [])
            self.assertEqual(set(found), {"quick-note", "ui-design"})
            self.assertEqual(found["quick-note"].name, "Quick Note")
            self.assertEqual(found["ui-design"].description, "Clean component guidelines.")
            self.assertEqual(found["ui-design"].resources, ("templates/card.html",))

            main_text = skill_loader.read_skill_content(found["ui-design"])
            self.assertIn("Use tokens.", main_text)
            self.assertIn("templates/card.html", main_text)

            res_text = skill_loader.read_skill_content(found["ui-design"], resource="templates/card.html")
            self.assertIn("<div class='card'>", res_text)

            with self.assertRaisesRegex(ValueError, "resource not found"):
                skill_loader.read_skill_content(found["ui-design"], resource="../../outside.txt")

            # Editing SKILL.md invalidates previous approval.
            (fskill / "SKILL.md").write_text("# Modified\nNew instructions.\n", encoding="utf-8")
            found2, errors2 = skill_loader.discover_active_skills(sdir, approvals, lambda *_: False)
            self.assertEqual(set(found2), {"quick-note"})
            self.assertTrue(any("UI Design: not approved" in e for e in errors2))

    def test_parse_github_skill_url_supports_tree_subpaths_and_rejects_bad_urls(self):
        self.assertEqual(
            skill_loader.parse_github_skill_url("https://github.com/anthropics/skills/tree/main/skills/frontend-design"),
            ("anthropics", "skills", ("main", "skills", "frontend-design")),
        )
        self.assertEqual(
            skill_loader.parse_github_skill_url("https://github.com/anthropics/skills/blob/main/skills/pdf/SKILL.md"),
            ("anthropics", "skills", ("main", "skills", "pdf")),
        )
        self.assertEqual(
            skill_loader.parse_github_skill_url("owner/my-skill"),
            ("owner", "my-skill", ()),
        )
        for bad in (
            "http://github.com/owner/skill",
            "https://evil.example/owner/skill",
            "https://github.com/owner/skill/tree/main/../etc",
            "https://github.com/owner/skill?foo=1",
        ):
            self.assertIsNone(skill_loader.parse_github_skill_url(bad), bad)

    def test_install_github_skill_supports_subpath_and_multi_skill_collection(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "skills"
            pack_zip = _make_zip_bytes({
                "anthropics-skills-111/README.md": "# Pack\n",
                "anthropics-skills-111/skills/pdf/SKILL.md": "---\nname: PDF\ndescription: PDF tools\n---\nPDF body\n",
                "anthropics-skills-111/skills/pdf/helpers/template.txt": "tpl\n",
                "anthropics-skills-111/skills/xlsx/SKILL.md": "---\nname: XLSX\ndescription: Sheets\n---\nXLSX body\n",
            })

            def _fake_download(owner, repo, ref, stage_dir):
                zpath = stage_dir.parent / "pack.zip"
                zpath.write_bytes(pack_zip)
                mod_loader._extract_github_zip_safely(zpath, stage_dir)

            with (
                mock.patch.object(skill_loader, "find_external_tool", return_value=None),
                mock.patch.object(skill_loader, "_download_github_zipball", side_effect=_fake_download),
            ):
                # 1. Subfolder `/tree/main/skills/pdf` installs ONLY `pdf`.
                installed_one = skill_loader.install_github_skill(
                    "https://github.com/anthropics/skills/tree/main/skills/pdf",
                    skills_dir=sdir,
                    prefer_git=False,
                )
                self.assertEqual([p.name for p in installed_one], ["pdf"])
                self.assertTrue((sdir / "pdf" / "SKILL.md").is_file())
                self.assertTrue((sdir / "pdf" / "helpers" / "template.txt").is_file())
                self.assertFalse((sdir / "xlsx").exists())

                # 2. Root collection URL installs all discovered skills (with overwrite=True).
                installed_all = skill_loader.install_github_skill(
                    "https://github.com/anthropics/skills",
                    skills_dir=sdir,
                    overwrite=True,
                    prefer_git=False,
                )
                self.assertEqual([p.name for p in installed_all], ["pdf", "xlsx"])
                self.assertTrue((sdir / "xlsx" / "SKILL.md").is_file())

    def test_github_skill_manifest_two_stage_approval_and_pc_agent_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            sdir = base / "skills"
            gh_folder = sdir / "godot_guide"
            gh_folder.mkdir(parents=True)
            (gh_folder / "skill.json").write_text(
                json.dumps({
                    "enabled": True,
                    "github": "https://github.com/owner/godot-skill",
                }),
                encoding="utf-8",
            )

            single_zip = _make_zip_bytes({
                "owner-godot-skill-abc/SKILL.md": "---\nname: Godot Guide\ndescription: GDScript best practices\n---\nUse signals.\n",
            })

            def _fake_download(owner, repo, ref, stage_dir):
                zpath = stage_dir.parent / "single.zip"
                zpath.write_bytes(single_zip)
                mod_loader._extract_github_zip_safely(zpath, stage_dir)

            prompts: list[str] = []

            def _approve(skill_id, target_path, digest, *, spec=None, previous_digest=None, download_url=None):
                prompts.append(
                    skill_loader.format_skill_approval_prompt(
                        skill_id,
                        target_path,
                        digest,
                        spec=spec,
                        previous_digest=previous_digest,
                        download_url=download_url,
                    )
                )
                return True

            with (
                mock.patch.object(skill_loader, "find_external_tool", return_value=None),
                mock.patch.object(skill_loader, "_download_github_zipball", side_effect=_fake_download),
            ):
                found, errors = skill_loader.discover_active_skills(sdir, approve=_approve)
            self.assertEqual(errors, [])
            self.assertIn("godot_guide", found)
            self.assertEqual(len(prompts), 2)
            self.assertIn("Descarga pendiente desde GitHub", prompts[0])
            self.assertIn("Godot Guide", prompts[1])

            # Verify pc_agent_mcp skill_list, skill_read, and bridge MCPManager integration.
            with mock.patch.dict(os.environ, {"ZS_SKILLS_DIR": str(sdir)}, clear=False):
                listing = pc_agent_mcp.tool_skill_list({})
                self.assertIn("godot_guide (Godot Guide): GDScript best practices", listing)
                content = pc_agent_mcp.tool_skill_read({"name": "godot_guide"})
                self.assertIn("Use signals.", content)
                sys_info = pc_agent_mcp.tool_system_info()
                self.assertIn("godot_guide", sys_info)

            cfg_path = base / "config.json"
            cfg_path.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
            mods_dir = base / "mods"
            mods_dir.mkdir()
            mgr = bridge.MCPManager(
                cfg_path,
                mods_dir,
                lambda *_: True,
                mod_error_notify=None,
                skills_dir=sdir,
                skill_approve=lambda *_: False,
                skill_error_notify=None,
            )
            mgr.load_config()
            self.assertIn("godot_guide", mgr.skills)


if __name__ == "__main__":
    unittest.main()
