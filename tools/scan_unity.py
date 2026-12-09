#!/usr/bin/env python3
"""Ground a Unity project from its real files and bootstrap a compact workflow pack.

Usage:
    python scan_unity.py [ROOT] [--focus TEXT] [--json]
    python scan_unity.py [ROOT] --init [--pack DIR] [--profile compact|standard]
                         [--focus TEXT] [--force] [--dry-run]

Scan mode prints a short digest (Unity version, render pipeline, build scenes,
assemblies, solution, VCS, subsystems, protected candidates). Every fact comes
from a file under ROOT; nothing is invented. --init writes a starter pack whose
claims cite only what the scan observed and whose checks all start as not_run.
Runtime behavior, scene contents, and gameplay are never claimed.
Exit 0 = success, 1 = invalid project or existing pack without --force.
"""
import argparse
import json
import os
import re
import shutil
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import packlib as P  # noqa: E402
import verify_compile as V  # noqa: E402

KIT_TOOLS = Path(__file__).resolve().parent
MAX_TEXT_BYTES = 5 * 1024 * 1024
MAX_SCRIPT_BYTES = 512 * 1024
MAX_SCAN_SCRIPTS = 4000
CS_PER_TIER = (150, 800)
KEY_PACKAGES = (
    ("com.unity.render-pipelines.universal", "URP"),
    ("com.unity.render-pipelines.high-definition", "HDRP"),
    ("com.unity.visualeffectgraph", "VFX Graph"),
    ("com.unity.inputsystem", "Input System"),
    ("com.unity.ugui", "uGUI"),
    ("com.unity.textmeshpro", "TextMeshPro"),
    ("com.unity.timeline", "Timeline"),
    ("com.unity.test-framework", "Test Framework"),
    ("com.unity.netcode.gameobjects", "Netcode GO"),
    ("com.unity.addressables", "Addressables"),
    ("com.unity.localization", "Localization"),
    ("com.unity.cinemachine", "Cinemachine"),
    ("com.unity.visualscripting", "Visual Scripting"),
)
SERIALIZATION = {"0": "mixed", "1": "force_binary", "2": "force_text"}
PROTECTED_DIRS = (
    ("Assets/Plugins", "third-party native/managed plugins"),
    ("Assets/TextMesh Pro", "imported TextMeshPro resources"),
    ("Assets/ThirdParty", "third-party code and assets"),
    ("Assets/Third Party", "third-party code and assets"),
    ("Assets/Vendor", "third-party code and assets"),
    ("Assets/AssetStoreTools", "Asset Store tooling"),
)
DESIGN_DOC = re.compile(r"(gdd|design|spec|readme|overview)", re.I)
SCRIPT_REF = re.compile(r"m_Script:\s*\{fileID:\s*11500000,\s*guid:\s*([0-9a-fA-F]{32})")
GUID_LINE = re.compile(r"^guid:\s*([0-9a-fA-F]{32})\s*$", re.M)
TRIGGERS = ["package_or_unity_version_changed", "entry_path_changed", "source_changed",
            "serialized_dependency_changed", "build_configuration_changed"]


def _read(path, limit=MAX_TEXT_BYTES):
    try:
        path = Path(path)
        if path.stat().st_size > limit:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _asset_files(root):
    assets = Path(root) / "Assets"
    if not assets.is_dir():
        return
    for cur, dirs, files in os.walk(assets):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not d.endswith("~"))
        for name in sorted(files):
            if name.endswith((".meta", "~")) or name.startswith("."):
                continue
            path = Path(cur) / name
            yield path.relative_to(root).as_posix(), path


def _guid_of(path):
    text = _read(str(path) + ".meta", 64 * 1024)
    match = GUID_LINE.search(text) if text else None
    return match.group(1).lower() if match else None


def _manifest(root):
    text = _read(Path(root) / "Packages" / "manifest.json")
    if not text:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    deps = data.get("dependencies") if isinstance(data, dict) else None
    return deps if isinstance(deps, dict) else None


def _build_scenes(root, guid_paths):
    text = _read(Path(root) / "ProjectSettings" / "EditorBuildSettings.asset")
    if text is None:
        return None
    scenes = []
    for block in re.finditer(r"^\s*- enabled:\s*(\d)\s*\n((?:\s{4,}.*\n?)*)", text, re.M):
        body = block.group(2)
        path = re.search(r"^\s+path:[ \t]*(.*)$", body, re.M)
        guid = re.search(r"^\s+guid:[ \t]*([0-9a-fA-F]{32})", body, re.M)
        rel = path.group(1).strip() if path else ""
        if not rel and guid:
            rel = guid_paths.get(guid.group(1).lower(), "")
        scenes.append({"path": rel, "enabled": block.group(1) == "1",
                       "exists": bool(rel) and (Path(root) / rel).is_file()})
    index = 0
    for scene in scenes:
        scene["build_index"] = index if scene["enabled"] else None
        index += 1 if scene["enabled"] else 0
    return scenes


def _assemblies(root, files):
    out = []
    for rel, path in files:
        if not rel.endswith(".asmdef"):
            continue
        text = _read(path, 256 * 1024)
        try:
            data = json.loads(text) if text else {}
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict) or not data.get("name"):
            continue
        platforms = data.get("includePlatforms") or []
        constraints = data.get("defineConstraints") or []
        is_test = ("UNITY_INCLUDE_TESTS" in constraints
                   or "TestAssemblies" in (data.get("optionalUnityReferences") or []))
        out.append({"name": data["name"], "path": rel,
                    "root_namespace": data.get("rootNamespace") or "",
                    "references": len(data.get("references") or []),
                    "editor_only": platforms == ["Editor"], "is_test": is_test})
    return out[:60]


def _vcs(root):
    rev = P.git_output(root, "rev-parse", "HEAD")
    if rev is not None:
        branch = P.git_output(root, "rev-parse", "--abbrev-ref", "HEAD") or "detached"
        dirty = bool(P.git_output(root, "status", "--porcelain"))
        return {"kind": "git", "branch": branch, "revision": rev, "dirty": dirty}
    if (Path(root) / ".plastic").is_dir():
        return {"kind": "plastic", "branch": None, "revision": None, "dirty": None}
    return {"kind": "none", "branch": None, "revision": None, "dirty": None}


def _subsystems(root, files):
    scripts_root = None
    for candidate in ("Assets/_Project/Scripts", "Assets/Scripts"):
        if (Path(root) / candidate).is_dir():
            scripts_root = candidate
            break
    base = scripts_root or "Assets"
    counts = {}
    for rel, _ in files:
        if not rel.endswith(".cs") or not rel.startswith(base + "/"):
            continue
        parts = rel[len(base) + 1:].split("/")
        if len(parts) > 1:
            counts[parts[0]] = counts.get(parts[0], 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:12]
    return [{"name": name, "path": f"{base}/{name}", "scripts": n} for name, n in ranked]


def _protected(root, solutions):
    root = Path(root)
    items = [("ProjectSettings/**", "Unity project configuration; change only on explicit request")]
    if (root / "Packages").is_dir():
        items.append(("Packages/**", "package manifest and lock; change only on explicit request"))
    for rel, reason in PROTECTED_DIRS:
        if (root / rel).is_dir():
            items.append((rel + "/**", reason))
    if solutions:
        items.append(("*.slnx, *.sln, *.csproj", "generated by Unity; never hand-edit"))
    return items


def _first_scene_scripts(root, scenes, guid_paths):
    for scene in scenes or []:
        if scene["enabled"] and scene["exists"]:
            text = _read(Path(root) / scene["path"])
            if text is None:
                return []
            seen, out = set(), []
            for match in SCRIPT_REF.finditer(text):
                guid = match.group(1).lower()
                rel = guid_paths.get(guid)
                if rel and rel.endswith(".cs") and rel not in seen:
                    seen.add(rel)
                    out.append(rel)
            return out[:8]
    return []


def _runtime_initializers(files):
    found, scanned = [], 0
    for rel, path in files:
        if not rel.endswith(".cs"):
            continue
        scanned += 1
        if scanned > MAX_SCAN_SCRIPTS or len(found) >= 3:
            break
        text = _read(path, MAX_SCRIPT_BYTES)
        if text and "RuntimeInitializeOnLoadMethod" in text:
            found.append(rel)
    return found


def _focus_matches(files, focus):
    tokens = [t for t in re.findall(r"[a-z0-9]+", (focus or "").lower()) if len(t) >= 3]
    if not tokens:
        return []
    scored = []
    for rel, _ in files:
        if not rel.endswith((".cs", ".unity", ".prefab", ".asset")):
            continue
        low = rel.lower()
        name = low.rsplit("/", 1)[-1]
        score = sum(2 for t in tokens if t in name) + sum(1 for t in tokens if t in low)
        if score:
            scored.append((-score, rel))
    return [rel for _, rel in sorted(scored)[:15]]


def _design_docs(root):
    docs = Path(root) / "docs"
    out = []
    if docs.is_dir():
        for path in sorted(docs.rglob("*.md")):
            rel = path.relative_to(root).as_posix()
            if DESIGN_DOC.search(path.name) and len(out) < 5:
                out.append(rel)
    return out


def scan_project(root, focus=None):
    """Return a grounded dict of observable project facts (no model inference)."""
    root = Path(root).resolve()
    version_text = _read(root / "ProjectSettings" / "ProjectVersion.txt")
    version_match = re.search(r"m_EditorVersion:\s*(\S+)", version_text or "")
    if not version_match:
        raise ValueError("not a Unity project: ProjectSettings/ProjectVersion.txt has no m_EditorVersion")
    files = list(_asset_files(root))
    guid_paths = {}
    for rel, path in files:
        if rel.endswith((".cs", ".unity")):
            guid = _guid_of(path)
            if guid:
                guid_paths[guid] = rel
    deps = _manifest(root)
    pipeline = {"name": "unknown", "version": None}
    if deps is not None:
        pipeline = {"name": "Built-in", "version": None}
        for name, label in KEY_PACKAGES[:2]:
            if name in deps:
                pipeline = {"name": label, "version": str(deps[name])}
                break
    packages = []
    for name, label in KEY_PACKAGES:
        if deps and name in deps:
            packages.append({"id": name, "label": label, "version": str(deps[name])})
    editor_text = _read(root / "ProjectSettings" / "EditorSettings.asset")
    mode = re.search(r"m_SerializationMode:\s*(\d)", editor_text or "")
    scenes = _build_scenes(root, guid_paths)
    assemblies = _assemblies(root, files)
    projects = [p[1] for p in V.find_projects(root)][:5]
    counts = {"cs": 0, "unity": 0, "prefab": 0, "asset": 0, "asmdef": 0,
              "editmode_tests": 0, "playmode_tests": 0}
    for rel, _ in files:
        suffix = rel.rsplit(".", 1)[-1] if "." in rel.rsplit("/", 1)[-1] else ""
        if suffix in counts:
            counts[suffix] += 1
        if suffix == "cs" and "/EditMode/" in rel:
            counts["editmode_tests"] += 1
        elif suffix == "cs" and "/PlayMode/" in rel:
            counts["playmode_tests"] += 1
    small, medium = CS_PER_TIER
    tier = "small" if counts["cs"] < small else ("medium" if counts["cs"] < medium else "large")
    instructions = [n for n in ("AGENTS.md", "CLAUDE.md", ".cursor/rules",
                                ".github/copilot-instructions.md") if (root / n).exists()]
    return {
        "root": root.name,
        "unity_version": version_match.group(1),
        "serialization_mode": SERIALIZATION.get(mode.group(1)) if mode else None,
        "render_pipeline": pipeline,
        "packages": packages,
        "package_count": len(deps) if deps else 0,
        "build_scenes": scenes,
        "assemblies": assemblies,
        "projects": projects,
        "dotnet_available": bool(shutil.which("dotnet")),
        "unity_locked": V.detect_unity_lock(root),
        "vcs": _vcs(root),
        "counts": counts,
        "tier": tier,
        "subsystems": _subsystems(root, files),
        "protected": _protected(root, projects),
        "entry_scripts": _first_scene_scripts(root, scenes, guid_paths),
        "runtime_initializers": _runtime_initializers(files),
        "instructions": instructions,
        "existing_pack": (root / "docs" / "ai-workflow" / "index.json").is_file(),
        "design_docs": _design_docs(root),
        "focus": focus,
        "focus_matches": _focus_matches(files, focus),
    }


def enabled_scenes(data):
    return [s for s in (data["build_scenes"] or []) if s["enabled"] and s["exists"]]


def render_scan_markdown(data):
    """Short grounded digest for the agent (typically under 1,200 tokens)."""
    rp = data["render_pipeline"]
    c = data["counts"]
    vcs = data["vcs"]
    lines = [
        f"# Unity scan: {data['root']}",
        f"Unity {data['unity_version']} | {rp['name']}{' ' + rp['version'] if rp['version'] else ''}"
        f" | serialization {data['serialization_mode'] or 'unknown'}"
        f" | tier {data['tier']} (cs {c['cs']}, scenes {c['unity']}, prefabs {c['prefab']},"
        f" assets {c['asset']}, asmdef {c['asmdef']})",
        "VCS: " + (f"git {vcs['branch']}@{vcs['revision'][:7]} ({'dirty' if vcs['dirty'] else 'clean'})"
                   if vcs["kind"] == "git" else vcs["kind"])
        + " | solution: " + (", ".join(data["projects"][:2]) or "none")
        + f" | dotnet {'yes' if data['dotnet_available'] else 'no'}"
        + f" | editor lock {'yes' if data['unity_locked'] else 'no'}",
    ]
    scenes = data["build_scenes"]
    if scenes is None:
        lines.append("Build scenes: EditorBuildSettings.asset not found")
    else:
        lines.append("Build scenes: " + ("; ".join(
            f"{s['build_index']} {s['path'] or '?'}" for s in scenes if s["enabled"]) or "none enabled"))
    if data["entry_scripts"]:
        lines.append("Entry scripts (first scene): " + ", ".join(
            p.rsplit("/", 1)[-1] for p in data["entry_scripts"]))
    if data["runtime_initializers"]:
        lines.append("RuntimeInitializeOnLoad: " + ", ".join(data["runtime_initializers"]))
    if data["assemblies"]:
        lines.append("Assemblies: " + "; ".join(
            f"{a['name']}{' [tests]' if a['is_test'] else ''}{' [editor]' if a['editor_only'] else ''}"
            for a in data["assemblies"][:8]))
    if data["packages"]:
        lines.append(f"Packages ({data['package_count']} total): " + ", ".join(
            f"{p['label']} {p['version']}" for p in data["packages"]))
    if data["subsystems"]:
        lines.append("Subsystems: " + ", ".join(
            f"{s['name']} ({s['scripts']})" for s in data["subsystems"]))
    lines.append("Protected candidates: " + "; ".join(p for p, _ in data["protected"]))
    lines.append("Instructions: " + (", ".join(data["instructions"]) or "none")
                 + f" | existing pack: {'yes' if data['existing_pack'] else 'no'}")
    if data["design_docs"]:
        lines.append("Design doc candidates (not read): " + ", ".join(data["design_docs"]))
    if data["focus"]:
        lines.append(f"Focus '{data['focus']}': " + (", ".join(data["focus_matches"]) or "no path match"))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Pack bootstrap
# ---------------------------------------------------------------------------

def _clean(text):
    return str(text).replace("|", "/").replace("\n", " ").strip()


class _Claims:
    def __init__(self):
        self.items = []
        self.ids = {}

    def add(self, key, label, path, text, deps, inval, limit):
        cid = f"C-{len(self.items) + 1:03d}"
        self.ids[key] = cid
        self.items.append((cid, label, path, _clean(text), deps, inval, _clean(limit)))
        return cid

    def lines(self):
        return [f"- [{cid} | {label} | {path} | snapshot] {text} | deps: {deps or 'none'} "
                f"| invalidates: {inval} | limit: {limit}"
                for cid, label, path, text, deps, inval, limit in self.items]


def _build_claims(data):
    cl = _Claims()
    cl.add("unity", "source_verified", "ProjectSettings/ProjectVersion.txt",
           f"Declared editor version is {data['unity_version']}.", None,
           "package_or_unity_version_changed", "running editor version unknown")
    rp = data["render_pipeline"]
    if data["package_count"]:
        cl.add("packages", "source_verified", "Packages/manifest.json",
               f"Manifest declares {data['package_count']} packages; render pipeline {rp['name']}"
               f"{' ' + rp['version'] if rp['version'] else ''}.", None,
               "package_or_unity_version_changed", "resolved package versions not checked")
    if data["serialization_mode"]:
        cl.add("serialization", "source_verified", "ProjectSettings/EditorSettings.asset",
               f"Asset serialization mode is {data['serialization_mode']}.", None,
               "build_configuration_changed", "setting read from file, not from the editor")
    scenes = enabled_scenes(data)
    if data["build_scenes"] is not None:
        listing = ", ".join(f"{s['path'] or '?'} ({s['build_index']})" for s in
                            [x for x in data["build_scenes"] if x["enabled"]]) or "none enabled"
        cl.add("build", "source_verified", "ProjectSettings/EditorBuildSettings.asset",
               f"Enabled build scenes in order: {listing}.", None,
               "build_configuration_changed,entry_path_changed", "not opened in the editor")
    if scenes:
        scripts = ", ".join(p.rsplit("/", 1)[-1] for p in data["entry_scripts"]) or "none resolved"
        cl.add("entry", "serialized_verified", scenes[0]["path"],
               f"First enabled build scene; serialized scripts resolved through .meta GUIDs: {scripts}.",
               cl.ids.get("build"), "serialized_dependency_changed,entry_path_changed",
               "scene contents not condensed or opened during bootstrap")
    main_asm = next((a for a in data["assemblies"] if not a["is_test"] and not a["editor_only"]), None)
    if main_asm:
        cl.add("assembly", "source_verified", main_asm["path"],
               f"Assembly {main_asm['name']} (root namespace {main_asm['root_namespace'] or 'none'}, "
               f"{main_asm['references']} references).", None, "source_changed",
               "other assemblies listed in the scan only")
    test_asm = next((a for a in data["assemblies"] if a["is_test"]), None)
    if test_asm:
        cl.add("tests", "source_verified", test_asm["path"],
               f"Test assembly {test_asm['name']} exists; tests were not run.", None,
               "test_environment_changed,source_changed", "no test result observed")
    if data["projects"]:
        cl.add("solution", "source_verified", data["projects"][0],
               "Generated solution/project used for the compiler check.", None, "toolchain_changed",
               "generated by Unity; may be stale until the editor regenerates it")
    if data["runtime_initializers"]:
        cl.add("runtime", "source_verified", data["runtime_initializers"][0],
               "File contains a RuntimeInitializeOnLoadMethod hook.", None, "source_changed",
               "execution order not observed")
    return cl


def _routes_and_increments(data, claims, focus_path, pack_rel):
    ids = claims.ids
    scenes = enabled_scenes(data)
    checks = "V-001, V-002, V-003"
    if scenes:
        start = f"{scenes[0]['path']} ({ids['entry']})"
        title = "Startup and entry scene"
    else:
        start = "Assets (no enabled build scene found; trace the requested path first)"
        title = "Trace the requested path"
    routes = [
        "### R-001 " + title,
        f"Start: {start}",
        "State owner and scene/assets: unknown until a task traces it",
        "Invariants: none recorded; add them from the first traced task",
        "Protected areas: P-001",
        "Required integration step: edit scenes and prefabs through the editor, never fabricate GUIDs",
        f"Checks: {checks}",
    ]
    if focus_path:
        routes += ["", f"### R-002 Focus: {_clean(data['focus'])[:60]}",
                   f"Start: {focus_path}",
                   "State owner and scene/assets: unknown until traced",
                   "Invariants: none recorded",
                   "Protected areas: P-001",
                   "Required integration step: trace callers and serialized wiring before editing",
                   "Checks: V-002, V-003"]
    inc = [
        "### I-001 Entry scene compiles and boots",
        "Hard depends on: none",
        "Soft depends on: none",
        "Verification depends on: V-002",
        "Exit check: V-002",
        "Status: not_started",
    ]
    return routes, inc


def _protected_lines(data):
    return [f"- [P-{i:03d}] {path} | reason: {reason}"
            for i, (path, reason) in enumerate(data["protected"][:8], 1)]


def _context_md(data, claims, pack_rel):
    c = data["counts"]
    scenes = enabled_scenes(data)
    ids = claims.ids
    vcs = data["vcs"]
    subs = "; ".join(f"{s['name']}: {s['scripts']} scripts ({s['path']})" for s in data["subsystems"]) \
        or "none detected under Assets"
    design = ("Candidate design documents (not read during bootstrap): " + ", ".join(data["design_docs"])
              if data["design_docs"] else "No design document found. Unknown.")
    entry = (f"First enabled build scene is {scenes[0]['path']} ({ids['entry']}); "
             "provisional until confirmed in the editor." if scenes
             else "No enabled build scene found; startup path unknown.")
    tools = (f"dotnet {'available' if data['dotnet_available'] else 'not found'}; "
             f"solution {', '.join(data['projects'][:2]) or 'none found'}; "
             f"editor lock {'present' if data['unity_locked'] else 'absent'}; "
             f"test scripts: {c['editmode_tests']} EditMode, {c['playmode_tests']} PlayMode. "
             "No check has been run by bootstrap.")
    rev = vcs["revision"][:7] if vcs["revision"] else "unavailable"
    first = next(iter(claims.ids.values()))
    return "\n".join([
        f"# Project context ({data['root']})",
        "",
        "## 1. Provenance and coverage",
        f"Snapshot: {date.today().isoformat()}, source_kind {vcs['kind']}, revision {rev}.",
        "Read by scan: project settings, package manifest, build settings, asmdef files, "
        "script .meta GUIDs, and the first enabled scene's script references.",
        "",
        "## 2. Pack profile and tier",
        f"Tier {data['tier']} (approximate scan counts: {c['cs']} scripts, {c['unity']} scenes, "
        f"{c['prefab']} prefabs, {c['asset']} assets).",
        "",
        "## 3. Protected areas",
        *_protected_lines(data),
        "",
        "## 4. Intended experience and design conflicts",
        design,
        "",
        "## 5. Stack and version evidence",
        f"Editor {ids['unity']}; packages and render pipeline "
        f"{ids.get('packages', 'not declared')}.",
        "",
        "## 6. Entry and startup path",
        entry,
        "",
        "## 7. Subsystem map",
        subs,
        "",
        "## 8. Representative paths",
        "Not traced during bootstrap. Trace the first task and add a grounded route.",
        "",
        "## 9. Scene, prefab, and config bindings",
        ("Entry scene script references: " + ids["entry"] if "entry" in ids
         else "No entry scene bindings read."),
        "",
        "## 10. Feature state split",
        "Source, wiring, and execution are unknown per feature until a task traces them.",
        "",
        "## 11. Claims",
        *claims.lines(),
        "",
        "## 12. Detailed findings",
        "### F-001 Nothing was executed during bootstrap",
        "Class: verification gap | Confidence: high | Basis: static",
        f"Evidence: {first}",
        "Impact and trigger conditions: every claim is static; compile, EditMode, PlayMode, "
        "and build behavior are unobserved.",
        "Smallest follow-up and acceptance: V-002 (I-001)",
        "",
        "## 12b. Closed findings",
        "None.",
        "",
        "## 13. Overflow finding stubs",
        "None.",
        "",
        "## 14. Available tools and tests",
        tools,
        "",
        "## 15. Not inspected",
        "Script bodies, prefab and ScriptableObject contents, scenes other than the first, "
        "package sources, art/audio assets, gameplay behavior, and anything at runtime.",
        "",
    ])


def _matrix_md(data, pack_rel):
    entry = enabled_scenes(data)
    scene = entry[0]["path"] if entry else "the entry scene"
    tool = f"{pack_rel}/tools/uwk.py"
    return "\n".join([
        f"# Validation matrix ({data['root']})",
        "",
        "### V-001 Pack validates mechanically",
        "Covers: R-001",
        "Mode: static",
        "Preconditions and environment: Python 3.9+ on PATH",
        f"Runner or exact manual input path: python {tool} check .",
        "Expected observable result: 0 error(s)",
        "Status: not_run",
        "Observed result and evidence location: none yet",
        "Remaining limit or next action: run after the pack is reviewed",
        "",
        "### V-002 C# compiles",
        "Covers: R-001, F-001",
        "Mode: static",
        "Preconditions and environment: dotnet on PATH; Unity-generated solution present",
        f"Runner or exact manual input path: python {tool} compile .",
        "Expected observable result: COMPILE_STATUS: OK (0 errors)",
        "Status: not_run",
        "Observed result and evidence location: none yet",
        "Remaining limit or next action: source-level check only; does not replace a Unity import",
        "",
        "### V-003 Entry scene loads in the editor",
        "Covers: R-001, F-001",
        "Mode: editor-interactive",
        "Preconditions and environment: Unity editor connected, isolated save data",
        f"Runner or exact manual input path: open {scene}, enter Play Mode, read the console",
        "Expected observable result: scene loads and Play Mode starts without console errors",
        "Status: not_run",
        "Observed result and evidence location: none yet",
        "Remaining limit or next action: needs an editor connection and user authorization",
        "",
    ])


def _agent_md(data, claims, routes, incs, pack_rel, profile):
    scenes = enabled_scenes(data)
    ids = claims.ids
    start = (f"`{scenes[0]['path']}` (provisional, see {ids['entry']})" if scenes
             else "no enabled build scene found")
    pids = ", ".join(f"P-{i:03d}" for i in range(1, len(data["protected"][:8]) + 1))
    tool = f"{pack_rel}/tools"
    head = [
        f"# Agent profile ({data['root']})",
        "",
        f"Start at {start}. Facts: `project-context.md`. "
        + ("Routes: `development-workflow.md`." if profile == "standard"
           else "Routes and increments are below."),
        f"Protected areas: {pids}.",
        "Architecture policy: conform.",
        "Loop: task contract, trace before editing, smallest complete change, integrate in the scene, "
        "verify by risk, finish with evidence.",
        "",
        "Read applicable repository instructions first; read `sessions/<branch-slug>__<actor-slug>.md` "
        "when resuming.",
        f"List routes with `python {tool}/uwk.py context .`, then add `--route R-001`. "
        f"Read source as a skeleton: `python {tool}/uwk.py context . --file <path.cs> --compact`; "
        "find symbols with `--symbol <Name>`; condense scenes with `--file <scene> --filter <term>`.",
        f"After edits run `python {tool}/uwk.py check .` and `python {tool}/uwk.py compile .`; "
        f"after merges run `python {tool}/uwk.py refresh .`.",
        "Check freshness before using claims. Without Python, follow route IDs and claim dependencies "
        "in their canonical files.",
    ]
    if profile == "standard":
        return "\n".join(head) + "\n"
    return "\n".join(head + ["", "## Task routes", *routes, "", "## Increments", *incs]) + "\n"


def _workflow_md(data, routes, incs):
    return "\n".join([f"# Development workflow ({data['root']})", "", "## Task routes", *routes,
                      "", "## Increments", *incs]) + "\n"


def _readme_md(data, pack_rel):
    return "\n".join([
        f"# AI workflow pack ({data['root']})",
        "",
        "Generated by unity-workflow-kit from observed project files. Claims are static; "
        "all checks start as not_run.",
        "",
        "- `agent.md`: operating loop and loading procedure",
        "- `project-context.md`: facts, claims, findings, limits",
        "- `development-workflow.md`: routes and increments",
        "- `validation-matrix.md`: checks and their outcomes (the only home for status)",
        "- `sessions/`: one handoff per branch and actor",
        "- `index.json`: generated navigation; never hand-edit",
        "",
        f"Start: `python {pack_rel}/tools/uwk.py context .`; validate: "
        f"`python {pack_rel}/tools/uwk.py check .`.",
        "",
    ])


def _session_md(data, claims, branch, actor, profile, pack_rel):
    scenes = enabled_scenes(data)
    entry = scenes[0]["path"] if scenes else "none"
    vcs = data["vcs"]
    rev = vcs["revision"][:7] if vcs["revision"] else "unavailable"
    return "\n".join([
        f"# Session {P.slug(branch)}__{P.slug(actor)}",
        "",
        f"Date and source snapshot: {date.today().isoformat()}, {vcs['kind']} revision {rev}",
        "User goal and authorized scope: bootstrap the workflow pack only; no gameplay or project source changed",
        f"Project root / selected entry path: . / {entry} (provisional)",
        f"Pack profile: {profile}",
        f"Files created or updated: all files in {pack_rel}, AGENTS.md section",
        "Coverage: see project-context.md section 15 (Not inspected)",
        "Key facts (claim IDs): " + ", ".join(claims.ids.values()),
        "Decisions made, proposed, unresolved: entry scene provisional; routes need the first traced task",
        "Checks run this session (IDs only; see validation matrix): none",
        "Checks not run and why: V-001, V-002, V-003 (not run during bootstrap)",
        "Blockers, missing access, pending integration: editor connection for V-003",
        "Next executable increment and acceptance: I-001, acceptance V-002",
        "Resume instructions and isolated test data: use an isolated save slot; do not touch protected areas",
        "",
    ])


def _agents_section(data, pack_rel):
    scenes = enabled_scenes(data)
    start = scenes[0]["path"] if scenes else "unknown (no enabled build scene)"
    pids = ", ".join(f"P-{i:03d}" for i in range(1, len(data["protected"][:8]) + 1))
    tool = f"{pack_rel}/tools/uwk.py"
    return "\n".join([
        f"## AI workflow: {data['root']}",
        "",
        f"Read this section and `{pack_rel}/agent.md` for every task; they never override the design intent.",
        f"Startup: {start}. Unity {data['unity_version']}.",
        f"Routes: `python {tool} context .` then `--route R-###`; load only the selected route and its claims.",
        f"Protected areas: {pids}. Do not touch them without task-specific authority.",
        "Source existence, serialized wiring, and runtime execution are separate claims.",
        f"Check status lives only in `{pack_rel}/validation-matrix.md`.",
        "Done means: diff reviewed, affected claims refreshed, session updated, "
        "and pack check plus compile reported apart from play verification.",
        "",
    ])


def _merge_agents(existing, section):
    text = existing.decode("utf-8") if existing else ""
    nl = "\r\n" if "\r\n" in text else "\n"
    block = P.AGENTS_BEGIN + nl + section.strip("\n").replace("\n", nl) + nl + P.AGENTS_END
    a, b = text.find(P.AGENTS_BEGIN), text.find(P.AGENTS_END)
    if a != -1 and b > a:
        return (text[:a] + block + text[b + len(P.AGENTS_END):]).encode("utf-8")
    if text and not text.endswith(nl):
        text += nl
    if text:
        text += nl
    return (text + block + nl).encode("utf-8")


def _index_json(data, claims, pack_rel, profile, routes):
    ids = claims.ids
    scenes = enabled_scenes(data)
    vcs = data["vcs"]
    stack = [{"name": "Unity Editor (declared)", "version": data["unity_version"],
              "claim_ids": [ids["unity"]]}]
    if "packages" in ids:
        rp = data["render_pipeline"]
        stack.append({"name": f"Render pipeline: {rp['name']}", "version": rp["version"],
                      "claim_ids": [ids["packages"]],
                      **({} if rp["version"] else {"note": "no version declared in the manifest"})})
    limits = ["bootstrap scan only; scripts, prefabs, and runtime not inspected",
              "no Unity Editor, PlayMode, or build run"]
    if vcs["kind"] != "git":
        limits.append("no git revision recorded")
    document = "development-workflow.md" if profile == "standard" else "agent.md"
    return {
        "format": "unity-project-workflow-index",
        "format_version": "1.2",
        "workflow_version": "1",
        "profile": profile,
        "project": {"root": ".", "product_type": "unity_project", "tier": data["tier"]},
        "snapshot": {"observed_date": date.today().isoformat(), "source_kind": vcs["kind"],
                     "revision": vcs["revision"], "dirty": vcs["dirty"],
                     "completeness_limits": limits},
        "documents": [],
        "entry_points": ([{"id": "entry-scene", "path": scenes[0]["path"], "path_state": "existing",
                           "kind": "startup_scene", "certainty": "provisional",
                           "claim_ids": [ids["entry"]]}] if scenes else []),
        "stack": stack,
        "task_routes": [{"id": rid, "title": title, "document": document, "check_ids": checks}
                        for rid, title, checks in routes],
        "refresh_triggers": list(TRIGGERS),
    }


def bootstrap_pack(root, pack="docs/ai-workflow", focus=None, profile="compact", force=False,
                   dry_run=False, actor=None, branch=None):
    """Write a grounded starter pack. Returns a summary dict; raises ValueError on misuse."""
    root = Path(root).resolve()
    if profile not in ("compact", "standard"):
        raise ValueError("profile must be compact or standard")
    pack_path = (root / pack).resolve()
    try:
        pack_rel = pack_path.relative_to(root).as_posix()
    except ValueError as exc:
        raise ValueError(f"pack directory must be inside the repository: {pack}") from exc
    if (pack_path / "index.json").is_file() and not force:
        raise ValueError(f"pack already exists at {pack_rel}; refresh it with `uwk.py refresh` "
                         "or pass --force to regenerate")
    data = scan_project(root, focus)
    claims = _build_claims(data)
    focus_path = next((m for m in data["focus_matches"] if (root / m).exists()), None)
    routes, incs = _routes_and_increments(data, claims, focus_path, pack_rel)
    branch = branch or P.current_branch(root) or "main"
    actor = actor or P.current_actor(root)
    route_rows = [("R-001", "Startup and entry scene", ["V-001", "V-002", "V-003"])]
    if focus_path:
        route_rows.append(("R-002", f"Focus: {_clean(focus)[:60]}", ["V-002", "V-003"]))
    files = {
        f"{pack_rel}/agent.md": _agent_md(data, claims, routes, incs, pack_rel, profile),
        f"{pack_rel}/project-context.md": _context_md(data, claims, pack_rel),
        f"{pack_rel}/validation-matrix.md": _matrix_md(data, pack_rel),
        f"{pack_rel}/{P.session_relpath(branch, actor)}": _session_md(
            data, claims, branch, actor, profile, pack_rel),
    }
    if profile == "standard":
        files[f"{pack_rel}/development-workflow.md"] = _workflow_md(data, routes, incs)
        files[f"{pack_rel}/README.md"] = _readme_md(data, pack_rel)
    agents_path = root / "AGENTS.md"
    existing = agents_path.read_bytes() if agents_path.is_file() else b""
    agents_bytes = _merge_agents(existing, _agents_section(data, pack_rel))
    index = _index_json(data, claims, pack_rel, profile, route_rows)
    tools, missing = [], []
    for name in P.PACK_TOOLS:
        (tools if (KIT_TOOLS / name).is_file() else missing).append(name)
    result = {"pack": pack_rel, "profile": profile, "dry_run": bool(dry_run),
              "files": sorted(list(files) + [f"{pack_rel}/index.json", "AGENTS.md"]),
              "tools": tools, "missing_tools": missing, "claims": len(claims.items),
              "agents_md": "updated" if existing else "created"}
    if dry_run:
        return result
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))
    agents_path.write_bytes(agents_bytes)
    (pack_path / "index.json").write_text(P.render_index(index), encoding="utf-8", newline="\n")
    tools_dir = pack_path / "tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    if tools_dir.resolve() != KIT_TOOLS:
        for name in tools:
            shutil.copyfile(KIT_TOOLS / name, tools_dir / name)
    P.refresh_index(root, pack_path)
    return result


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", nargs="?", default=".")
    ap.add_argument("--focus", help="subsystem or feature to rank paths for")
    ap.add_argument("--json", action="store_true", help="print the scan as JSON")
    ap.add_argument("--init", action="store_true", help="write a starter pack")
    ap.add_argument("--pack", default="docs/ai-workflow")
    ap.add_argument("--profile", choices=("compact", "standard"), default="compact")
    ap.add_argument("--force", action="store_true", help="regenerate an existing pack")
    ap.add_argument("--dry-run", action="store_true", help="with --init: list files, write nothing")
    ap.add_argument("--actor")
    ap.add_argument("--branch")
    args = ap.parse_args(argv[1:])
    try:
        if args.init:
            result = bootstrap_pack(args.root, args.pack, args.focus, args.profile, args.force,
                                    args.dry_run, args.actor, args.branch)
            print(json.dumps(result, indent=2))
            return 0
        data = scan_project(args.root, args.focus)
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(data, indent=2) if args.json else render_scan_markdown(data), end="\n" if args.json else "")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
