"""v2.0.0 feature tests: .slnx/lockfile, package GUIDs, YAML/C# token diet, scan/init, uwk CLI, MCP, bundles."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT / "tools"))
import bundle  # noqa: E402
import context as task_context  # noqa: E402
import mcp_server  # noqa: E402
import scan_unity  # noqa: E402
import suspects  # noqa: E402
import uwk  # noqa: E402
import validate_pack  # noqa: E402
import verify_compile  # noqa: E402


def _make_unity6_repo(root):
    """Create a minimal realistic Unity 6.3 + URP project without a pack."""
    root = Path(root)
    (root / "ProjectSettings").mkdir(parents=True)
    (root / "Packages").mkdir(parents=True)
    (root / "Assets/Scripts/Core").mkdir(parents=True)
    (root / "Assets/Scenes").mkdir(parents=True)
    (root / "Assets/Tests/EditMode").mkdir(parents=True)
    (root / "ProjectSettings/ProjectVersion.txt").write_text(
        "m_EditorVersion: 6000.3.8f1\n", encoding="utf-8")
    (root / "ProjectSettings/EditorSettings.asset").write_text(
        "%YAML 1.1\n--- !u!159 &1\nEditorSettings:\n  m_SerializationMode: 2\n",
        encoding="utf-8")
    (root / "Packages/manifest.json").write_text(json.dumps({
        "dependencies": {
            "com.unity.render-pipelines.universal": "17.3.0",
            "com.unity.inputsystem": "1.18.0",
        }
    }), encoding="utf-8")
    (root / "Game.slnx").write_text("<Solution />\n", encoding="utf-8")
    (root / "Game.sln").write_text("", encoding="utf-8")

    # Meta files for folders and assets
    for d in ("Assets/Scripts", "Assets/Scripts/Core", "Assets/Scenes",
              "Assets/Tests", "Assets/Tests/EditMode"):
        guid = f"{abs(hash(d)) & 0xffffffff:08x}" + "0" * 24
        (root / f"{d}.meta").write_text(f"fileFormatVersion: 2\nguid: {guid}\n", encoding="utf-8")

    boot_cs = root / "Assets/Scripts/Core/GameManager.cs"
    boot_cs.write_text(
        "using UnityEngine;\nnamespace Game.Core {\n"
        "  public sealed class GameManager : MonoBehaviour {\n"
        "    [SerializeField] private int _lives = 3;\n"
        "    private int _hidden = 0;\n"
        "    public void StartRun() { _lives = 3; }\n  }\n}\n", encoding="utf-8")
    boot_guid = "aaaa1111aaaa1111aaaa1111aaaa1111"
    (root / "Assets/Scripts/Core/GameManager.cs.meta").write_text(
        f"fileFormatVersion: 2\nguid: {boot_guid}\n", encoding="utf-8")

    scene_path = root / "Assets/Scenes/Main.unity"
    scene_path.write_text(
        "%YAML 1.1\n--- !u!1 &10\nGameObject:\n  m_Name: GameRoot\n  m_IsActive: 1\n  m_TagString: Untagged\n"
        "--- !u!4 &11\nTransform:\n  m_GameObject: {fileID: 10}\n  m_LocalPosition: {x: 0, y: 0, z: 0}\n"
        "  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}\n  m_LocalScale: {x: 1, y: 1, z: 1}\n"
        "  m_Children: []\n  m_Father: {fileID: 0}\n"
        "--- !u!114 &12\nMonoBehaviour:\n  m_GameObject: {fileID: 10}\n"
        f"  m_Script: {{fileID: 11500000, guid: {boot_guid}, type: 3}}\n  _lives: 5\n",
        encoding="utf-8")
    scene_guid = "bbbb2222bbbb2222bbbb2222bbbb2222"
    (root / "Assets/Scenes/Main.unity.meta").write_text(
        f"fileFormatVersion: 2\nguid: {scene_guid}\n", encoding="utf-8")
    (root / "ProjectSettings/EditorBuildSettings.asset").write_text(
        "%YAML 1.1\n--- !u!1045 &1\nEditorBuildSettings:\n  m_Scenes:\n"
        f"  - enabled: 1\n    path: Assets/Scenes/Main.unity\n    guid: {scene_guid}\n",
        encoding="utf-8")
    (root / "Assets/Scripts/Core/Game.Core.asmdef").write_text(
        json.dumps({"name": "Game.Core", "rootNamespace": "Game.Core"}), encoding="utf-8")
    (root / "Assets/Scripts/Core/Game.Core.asmdef.meta").write_text(
        "fileFormatVersion: 2\nguid: cccc3333cccc3333cccc3333cccc3333\n", encoding="utf-8")
    (root / "Assets/Tests/EditMode/Game.Tests.asmdef").write_text(
        json.dumps({"name": "Game.Tests", "defineConstraints": ["UNITY_INCLUDE_TESTS"]}),
        encoding="utf-8")
    (root / "Assets/Tests/EditMode/Game.Tests.asmdef.meta").write_text(
        "fileFormatVersion: 2\nguid: dddd4444dddd4444dddd4444dddd4444\n", encoding="utf-8")
    (root / "AGENTS.md").write_text("# Team Rules\nKeep these.\n", encoding="utf-8")


class CompileTestsV2(unittest.TestCase):
    def test_slnx_preferred_over_sln_and_csproj_and_lockfile_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Game.slnx").write_text("<Solution />", encoding="utf-8")
            (root / "Game.sln").write_text("", encoding="utf-8")
            (root / "Temp").mkdir()
            (root / "Temp/UnityLockfile").write_text("", encoding="utf-8")
            fake = subprocess.CompletedProcess([], 0, stdout="", stderr="")
            with mock.patch.object(verify_compile.shutil, "which", return_value="dotnet"), \
                    mock.patch.object(verify_compile.subprocess, "run", return_value=fake):
                res = verify_compile.run_compile(root)
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["project"], "Game.slnx")
            self.assertTrue(res["unity_locked"])


class ValidateTestsV2(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "repo"
        shutil.copytree(KIT / "tests/fixtures/good-pack", self.root)
        self.pack = self.root / "docs/ai-workflow"

    def test_package_guids_suppress_false_warnings_and_binary_mode_warns(self):
        pkg_guid = "77777777777777777777777777777777"
        (self.root / "Packages/com.example.pkg").mkdir(parents=True)
        (self.root / "Packages/com.example.pkg/Foo.cs.meta").write_text(
            f"guid: {pkg_guid}\n", encoding="utf-8")
        scene = self.root / "Assets/Scenes/Dev.unity"
        scene.write_text(
            scene.read_text(encoding="utf-8") +
            f"\n--- !u!114 &99\nMonoBehaviour:\n  m_Script: {{fileID: 11500000, guid: {pkg_guid}, type: 3}}\n",
            encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = validate_pack.main(["validate_pack.py", str(self.root)])
        self.assertEqual(code, 0)
        self.assertIn("0 error(s), 0 warning(s)", out.getvalue())

        (self.root / "ProjectSettings/EditorSettings.asset").write_text(
            "m_SerializationMode: 1\n", encoding="utf-8")
        out2 = io.StringIO()
        with contextlib.redirect_stdout(out2):
            validate_pack.main(["validate_pack.py", str(self.root), "--json"])
        payload = json.loads(out2.getvalue())
        self.assertTrue(any("Force Binary" in w for w in payload["warnings"]))

    def test_warning_capping_and_fix_index(self):
        rd = self.pack / "README.md"
        rd.write_text(rd.read_text(encoding="utf-8") + "\n" + "\n".join(
            f"See Assets/Missing/F{i}.cs." for i in range(25)), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            validate_pack.main(["validate_pack.py", str(self.root)])
        self.assertIn("(+5 more documented path not found warnings; pass --verbose", out.getvalue())
        out_v = io.StringIO()
        with contextlib.redirect_stdout(out_v):
            validate_pack.main(["validate_pack.py", str(self.root), "--verbose"])
        self.assertNotIn("pass --verbose", out_v.getvalue())

        (self.pack / "extra.md").write_text("# Extra\n", encoding="utf-8")
        out_f = io.StringIO()
        with contextlib.redirect_stdout(out_f):
            code = validate_pack.main(["validate_pack.py", str(self.root), "--fix-index"])
        self.assertEqual(code, 0)
        idx = json.loads((self.pack / "index.json").read_text(encoding="utf-8"))
        self.assertIn("docs/ai-workflow/extra.md", {d["path"] for d in idx["documents"]})


class SuspectsTestsV2(unittest.TestCase):
    def test_guid_reference_catches_unlinked_serialized_claim_and_since_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            shutil.copytree(KIT / "tests/fixtures/good-pack", root)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = suspects.main([
                    "suspects.py", str(root), "--changed",
                    "Assets/Scripts/Game/Bootstrap.cs", "--json"])
            self.assertEqual(code, 0)
            data = json.loads(out.getvalue())
            self.assertIn("Assets/Scenes/Dev.unity", data["guid_references"])
            self.assertEqual(data["direct"]["C-007"], "guid_reference")
            self.assertIn("C-002", data["transitive"])

            if shutil.which("git"):
                g = ["git", "-C", str(root), "-c", "user.name=T", "-c", "user.email=t@t"]
                subprocess.run(g + ["init", "-q"], check=True)
                subprocess.run(g + ["add", "-A"], check=True)
                subprocess.run(g + ["commit", "-qm", "init"], check=True)
                rev = subprocess.check_output(g + ["rev-parse", "HEAD"], text=True).strip()
                idx_p = root / "docs/ai-workflow/index.json"
                idx = json.loads(idx_p.read_text(encoding="utf-8"))
                idx["snapshot"]["revision"] = rev
                idx_p.write_text(json.dumps(idx), encoding="utf-8")
                hp = root / "Assets/Scripts/Game/Health.cs"
                hp.write_text(hp.read_text(encoding="utf-8") + "\n// edit\n", encoding="utf-8")
                out2 = io.StringIO()
                with contextlib.redirect_stdout(out2):
                    c2 = suspects.main(["suspects.py", str(root), "--since-index", "--json"])
                self.assertEqual(c2, 0)
                self.assertIn("C-004", json.loads(out2.getvalue())["direct"])


class TokenDietTestsV2(unittest.TestCase):
    def test_rect_transform_prefab_instance_asset_filter_and_csharp_features(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            _make_unity6_repo(root)
            prefab_guid = "eeee5555eeee5555eeee5555eeee5555"
            (root / "Assets/HUD.prefab.meta").write_text(
                f"fileFormatVersion: 2\nguid: {prefab_guid}\n", encoding="utf-8")
            (root / "Assets/UI.unity").write_text(
                "%YAML 1.1\n"
                "--- !u!1 &1\nGameObject:\n  m_Name: Canvas\n  m_IsActive: 1\n  m_TagString: Untagged\n"
                "--- !u!224 &2\nRectTransform:\n  m_GameObject: {fileID: 1}\n  m_Father: {fileID: 0}\n"
                "  m_Children: [{fileID: 4}]\n  m_AnchoredPosition: {x: 0, y: 0}\n"
                "  m_SizeDelta: {x: 800, y: 600}\n  m_AnchorMin: {x: 0, y: 0}\n  m_AnchorMax: {x: 1, y: 1}\n"
                "  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}\n  m_LocalScale: {x: 1, y: 1, z: 1}\n"
                "--- !u!1 &3\nGameObject:\n  m_Name: Title\n  m_IsActive: 1\n  m_TagString: Untagged\n"
                "--- !u!224 &4\nRectTransform:\n  m_GameObject: {fileID: 3}\n  m_Father: {fileID: 2}\n"
                "  m_Children: []\n  m_AnchoredPosition: {x: 10, y: 20}\n  m_SizeDelta: {x: 0, y: 0}\n"
                "  m_AnchorMin: {x: 0.5, y: 0.5}\n  m_AnchorMax: {x: 0.5, y: 0.5}\n"
                "  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}\n  m_LocalScale: {x: 1, y: 1, z: 1}\n"
                "--- !u!1001 &5\nPrefabInstance:\n  m_TransformParent: {fileID: 2}\n"
                f"  m_SourcePrefab: {{fileID: 100100000, guid: {prefab_guid}, type: 3}}\n"
                "  m_Modification:\n    m_Modifications:\n"
                "    - target: {fileID: 1}\n      propertyPath: m_Name\n      value: TopHUD\n"
                "    - target: {fileID: 2}\n      propertyPath: m_Enabled\n      value: 1\n",
                encoding="utf-8")
            (root / "Assets/Tuning.asset").write_text(
                "%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  m_Name: Tuning\n"
                "  m_Script: {fileID: 11500000, guid: aaaa1111aaaa1111aaaa1111aaaa1111, type: 3}\n"
                "  maxLives: 5\n  hudPrefab: {fileID: 100100000, guid: eeee5555eeee5555eeee5555eeee5555, type: 3}\n",
                encoding="utf-8")

            scene_out = task_context.file_context(root, "Assets/UI.unity")
            self.assertIn("RectTransform (Size: 800, 600 | Anchors: 0, 0..1, 1)", scene_out)
            self.assertIn("PrefabInstance: TopHUD (source: HUD.prefab", scene_out)
            filtered = task_context.file_context(root, "Assets/UI.unity", filter_term="TopHUD")
            self.assertIn("GameObject: Canvas", filtered)
            self.assertNotIn("GameObject: Title", filtered)

            asset_out = task_context.file_context(root, "Assets/Tuning.asset")
            self.assertIn("ScriptableObject: GameManager.cs", asset_out)
            self.assertIn("hudPrefab: -> HUD.prefab", asset_out)

            cs_skel = task_context.csharp_skeleton(
                (root / "Assets/Scripts/Core/GameManager.cs").read_text(encoding="utf-8"),
                include_lines=True, public_only=True, compact_usings=True)
            self.assertIn("// usings: UnityEngine", cs_skel)
            self.assertIn("_lives", cs_skel)
            self.assertIn("public void StartRun() { ... } // L6", cs_skel)
            self.assertNotIn("_hidden", cs_skel)

            sym = task_context.search_symbols(root, ["StartRun"])
            self.assertIn("D Assets/Scripts/Core/GameManager.cs:6:", sym)


class AutoScanAndCliTestsV2(unittest.TestCase):
    def test_scan_init_validate_and_uwk_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "u6"
            _make_unity6_repo(root)
            data = scan_unity.scan_project(root, focus="manager")
            self.assertEqual(data["unity_version"], "6000.3.8f1")
            self.assertEqual(data["render_pipeline"]["name"], "URP")
            self.assertEqual(data["projects"][0], "Game.slnx")
            self.assertIn("Assets/Scripts/Core/GameManager.cs", data["focus_matches"])

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = uwk.main(["uwk.py", "init", str(root), "--focus", "manager"])
            self.assertEqual(code, 0, out.getvalue())
            self.assertIn("0 error(s), 0 warning(s)", out.getvalue())
            agents = (root / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("# Team Rules\nKeep these.", agents)
            self.assertIn("<!-- ai-workflow:begin -->", agents)

            # Refuses overwrite without --force
            with self.assertRaises(ValueError):
                scan_unity.bootstrap_pack(root)

            # uwk context & refresh & handoff
            ctx_out = io.StringIO()
            with contextlib.redirect_stdout(ctx_out):
                c_code = uwk.main(["uwk.py", "context", str(root), "--route", "R-001", "--compact"])
            self.assertEqual(c_code, 0)
            self.assertIn("# Task context", ctx_out.getvalue())

            ho_file = root / "ho.md"
            ho_file.write_text("# Session\nCoverage: see validation matrix\n", encoding="utf-8")
            ho_out = io.StringIO()
            with contextlib.redirect_stdout(ho_out):
                h_code = uwk.main(["uwk.py", "handoff", str(root), "--content-file", str(ho_file),
                                   "--branch", "main", "--actor", "dev"])
            self.assertEqual(h_code, 0)
            self.assertTrue((root / "docs/ai-workflow/sessions/main__dev.md").is_file())


class McpAndBundleTestsV2(unittest.TestCase):
    def test_new_mcp_tools_and_dual_bundles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "u6"
            _make_unity6_repo(root)
            r_scan = mcp_server.call_tool("uwk_scan_project", {"root": str(root), "format": "json"})
            self.assertFalse(r_scan["isError"])
            self.assertEqual(json.loads(r_scan["content"][0]["text"])["unity_version"], "6000.3.8f1")

            r_init = mcp_server.call_tool("uwk_init_pack", {"root": str(root), "focus": "manager"})
            self.assertFalse(r_init["isError"])
            self.assertIn("0 error(s)", r_init["content"][0]["text"])

            r_sym = mcp_server.call_tool("uwk_search_symbols", {"root": str(root), "symbols": "StartRun"})
            self.assertFalse(r_sym["isError"])
            self.assertIn("GameManager.cs:6:", r_sym["content"][0]["text"])

            with mock.patch.object(verify_compile.shutil, "which", return_value=None):
                r_cmp = mcp_server.call_tool("uwk_verify_compile", {"root": str(root)})
            self.assertFalse(r_cmp["isError"])
            self.assertIn("COMPILE_STATUS: NOT_RUN", r_cmp["content"][0]["text"])

        full_text = bundle.build(bundle.collect(), bundle.HEADER)
        lite_text = bundle.build(bundle.collect_lite(), bundle.LITE_HEADER)
        self.assertIn("BEGIN file: tools/uwk.py", full_text)
        self.assertIn("BEGIN file: tools/scan_unity.py", full_text)
        self.assertNotIn("BEGIN file: tools/", lite_text)
        self.assertLess(len(lite_text), len(full_text) * 0.4)


if __name__ == "__main__":
    unittest.main()
