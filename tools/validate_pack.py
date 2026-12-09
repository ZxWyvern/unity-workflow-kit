#!/usr/bin/env python3
"""Validate a generated Unity AI workflow pack (generator v2.0.0).

Usage:
    python validate_pack.py <repo_root> [pack_dir] [--compile] [--project PATH]
                            [--fix-index] [--verbose] [--json]

pack_dir is relative to repo_root and defaults to docs/ai-workflow.
Checks mechanical consistency only. It cannot prove that claims are true,
but it does check that cited paths and symbols exist, that Assets/ has .meta
files with unique GUIDs, that documented project paths exist, and that a
sharded session store is present. Package GUIDs under Packages/ and
Library/PackageCache/ are recognized to avoid false-positive warnings.
--compile additionally runs a filtered dotnet build through verify_compile.py.
Exit code: 0 = no errors, 1 = errors, 2 = usage.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import packlib as P  # noqa: E402

SERIALIZED_SUFFIXES = {".unity", ".prefab", ".asset", ".mat", ".controller",
                       ".overrideController", ".anim", ".playable"}
DOC_PATH = re.compile(r"(?<![\w./-])((?:Assets|Packages|ProjectSettings)/"
                      r"[A-Za-z0-9_.\-/]+\.[A-Za-z0-9]+)")
GUID_LINE = re.compile(r"^guid:\s*([0-9a-fA-F]{32})\s*$", re.M)
GUID_REF = re.compile(r"m_Script:\s*\{[^}]*guid:\s*([0-9a-fA-F]{32})")
IGNORED_ASSET = re.compile(r"^\.|~$")


def _ignored_asset(name):
    return bool(IGNORED_ASSET.search(name))


def check_sessions(texts, err, warn):
    names = P.session_names(texts)
    legacy = P.LEGACY_HANDOFF in texts
    if not names and not legacy:
        err.append("missing session state: add sessions/<branch-slug>__<actor-slug>.md "
                   "(legacy session-handoff.md is accepted but deprecated)")
        return
    if legacy:
        warn.append("session-handoff.md is deprecated; migrate it to "
                    "sessions/<branch-slug>__<actor-slug>.md")
    for name in names:
        if name.count("/") != 1:
            err.append(f"{name}: session files must live directly under sessions/")
        base = name.rsplit("/", 1)[-1]
        if not P.SESSION_NAME.fullmatch(base):
            err.append(f"{name}: session filename must be <branch-slug>__<actor>.md")
        for problem in P.session_problems(texts[name]):
            err.append(f"{name}: {problem}")
        if re.search(r"\b(passed|failed)\b", texts[name], re.I):
            warn.append(f"{name}: mentions passed/failed; outcomes belong only in the matrix")


def _package_guids(root):
    """Collect GUIDs from Packages/ and Library/PackageCache/ .meta files."""
    guids = set()
    root = Path(root)
    for rel_dir in ("Packages", "Library/PackageCache"):
        base = root / rel_dir
        if not base.is_dir():
            continue
        for cur, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if not _ignored_asset(d)]
            for name in files:
                if not name.endswith(".meta") or _ignored_asset(name):
                    continue
                try:
                    text = (Path(cur) / name).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                match = GUID_LINE.search(text)
                if match:
                    guids.add(match.group(1).lower())
    return guids


def _check_editor_serialization(root, warn, has_serialized_claims):
    if not has_serialized_claims:
        return
    editor_settings = Path(root) / "ProjectSettings" / "EditorSettings.asset"
    if not editor_settings.is_file():
        return
    try:
        text = editor_settings.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    match = re.search(r"^\s*m_SerializationMode:\s*(\d+)\b", text, re.M)
    if match and match.group(1) in ("0", "1"):
        mode_name = "Mixed" if match.group(1) == "0" else "Force Binary"
        warn.append(f"ProjectSettings/EditorSettings.asset: m_SerializationMode is {match.group(1)} "
                    f"({mode_name}) while pack contains serialized_verified claims")


def _warning_category(message):
    if message.startswith("Assets: missing .meta"):
        return "missing .meta"
    if ": orphan .meta without an asset" in message:
        return "orphan .meta"
    if ": script GUID " in message:
        return "unknown script GUID"
    if ": documented path not found:" in message:
        return "documented path not found"
    return None


def _cap_warnings(warnings, limit=20):
    counts, suppressed, out = {}, {}, []
    for w in warnings:
        cat = _warning_category(w)
        if cat is None:
            out.append(w)
            continue
        n = counts.get(cat, 0) + 1
        counts[cat] = n
        if n <= limit:
            out.append(w)
        else:
            suppressed[cat] = suppressed.get(cat, 0) + 1
    for cat, extra in suppressed.items():
        out.append(f"... (+{extra} more {cat} warnings; pass --verbose to show all)")
    return out


def check_assets(root, err, warn, has_serialized_claims=False):
    _check_editor_serialization(root, warn, has_serialized_claims)
    assets = Path(root) / "Assets"
    if not assets.is_dir():
        return
    guids, meta_count = {}, 0
    for base, dirs, files in os.walk(assets):
        base_path = Path(base)
        dirs[:] = sorted(d for d in dirs if not _ignored_asset(d))
        for d in dirs:
            path = base_path / d
            if not Path(str(path) + ".meta").is_file():
                err.append(f"Assets: missing .meta for folder: "
                           f"{path.relative_to(Path(root)).as_posix()}")
        for f in sorted(files):
            if _ignored_asset(f) or f.endswith(".meta"):
                continue
            path = base_path / f
            if not Path(str(path) + ".meta").is_file():
                err.append(f"Assets: missing .meta for file: "
                           f"{path.relative_to(Path(root)).as_posix()}")
    for meta in sorted(assets.rglob("*.meta")):
        if any(_ignored_asset(part) for part in meta.relative_to(assets).parts):
            continue
        meta_count += 1
        rel = meta.relative_to(Path(root)).as_posix()
        target = Path(str(meta)[:-5])
        if not target.exists():
            warn.append(f"{rel}: orphan .meta without an asset")
        try:
            text = meta.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            err.append(f"{rel}: cannot read .meta: {exc}")
            continue
        match = GUID_LINE.search(text)
        if not match:
            err.append(f"{rel}: missing a valid 32-character guid")
            continue
        guid = match.group(1).lower()
        if guid in guids:
            err.append(f"duplicate GUID {guid}: {guids[guid]} and {rel}")
        else:
            guids[guid] = rel
    if meta_count == 0:
        err.append("Assets: no .meta files found; commit Unity meta files")
        return
    known = set(guids) | _package_guids(root)
    for base, dirs, files in os.walk(assets):
        dirs[:] = sorted(d for d in dirs if not _ignored_asset(d))
        for f in sorted(files):
            path = Path(base) / f
            if path.suffix not in SERIALIZED_SUFFIXES or _ignored_asset(f):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            rel = path.relative_to(Path(root)).as_posix()
            for match in GUID_REF.finditer(text):
                guid = match.group(1).lower()
                if guid.startswith("0000000000000000") or guid in known:
                    continue
                warn.append(f"{rel}: script GUID {guid[:8]}... has no .meta under Assets/Packages "
                            "(may be a built-in or missing script)")


def check_doc_paths(root, texts, err, warn):
    root = Path(root)
    for name, text in texts.items():
        if name.endswith(".json"):
            continue
        scan = P.scan_text(name, text)
        for number, line in enumerate(scan.splitlines(), 1):
            if re.search(r"\[(?:C|P|F|V|R|I)-\d{3}", line):
                continue
            low = line.lower()
            if "not inspected" in low or "proposed" in low or "http://" in low or "https://" in low:
                continue
            tokens = DOC_PATH.findall(line)
            for token in tokens:
                if any(ch in token for ch in "*?<>") or token.endswith((".md", ".json")) and token.startswith("docs/"):
                    continue
                if not (root / token).exists():
                    warn.append(f"{name}:{number}: documented path not found: {token}")


def check_index(index, root, defs, profile, err, warn):
    if not isinstance(index, dict):
        err.append("index.json must be a JSON object")
        return
    for key in ["format", "format_version", "workflow_version", "profile", "project",
                "snapshot", "documents", "entry_points", "stack", "task_routes",
                "refresh_triggers"]:
        if key not in index:
            err.append(f"index.json missing top-level field: {key}")
    if index.get("format_version") not in (None, "1.2"):
        err.append(f"index.json format_version must be '1.2', got {index.get('format_version')!r}")
    proj = index.get("project")
    if not isinstance(proj, dict):
        err.append("index.json project must be an object")
    if isinstance(proj, dict):
        for k in ("root", "product_type", "tier"):
            if k not in proj:
                err.append(f"index.json project missing field: {k}")
        tier = proj.get("tier")
        if tier is None:
            warn.append("index.json project.tier is null; record the depth tier")
        elif not isinstance(tier, str) or tier not in P.TIERS:
            err.append(f"index.json project.tier must be one of {sorted(P.TIERS)}")
    snap = index.get("snapshot")
    if not isinstance(snap, dict):
        err.append("index.json snapshot must be an object")
    if isinstance(snap, dict):
        for k in ("observed_date", "source_kind", "revision", "dirty", "completeness_limits"):
            if k not in snap:
                err.append(f"index.json snapshot missing field: {k}")

    def walk(obj, trail=""):
        if isinstance(obj, dict):
            yield trail, obj
            for k, v in obj.items():
                yield from walk(v, f"{trail}.{k}")
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                yield from walk(v, f"{trail}[{i}]")

    for trail, d in walk(index):
        for key in d:
            if key.lower() in {"status", "result", "results", "passed", "failed"}:
                err.append(f"index.json{trail}: forbidden status/result key '{key}' "
                           "(status lives only in validation-matrix.md)")
        if "path" in d:
            state = d.get("path_state")
            if not isinstance(state, str) or state not in P.PATH_STATES:
                err.append(f"index.json{trail}: path '{d['path']}' has invalid or missing path_state")
            if not isinstance(d["path"], str) or not d["path"]:
                err.append(f"index.json{trail}: path must be a nonempty string")
            elif isinstance(state, str) and state in P.PATH_STATES:
                exists = (root / d["path"]).exists()
                if state in ("existing", "generated") and not exists:
                    err.append(f"index.json{trail}: {state} path not found: {d['path']}")
                if state == "proposed" and exists:
                    warn.append(f"index.json{trail}: proposed path already exists: {d['path']}")

    def entries(key, required):
        arr = index.get(key)
        if not isinstance(arr, list):
            err.append(f"index.json {key} must be an array")
            return []
        for i, e in enumerate(arr):
            if not isinstance(e, dict):
                err.append(f"index.json {key}[{i}] must be an object")
                continue
            for r in required:
                if r not in e:
                    err.append(f"index.json {key}[{i}] missing field: {r}")
        return [e for e in arr if isinstance(e, dict)]

    docs = entries("documents", ["id", "path", "path_state", "purpose"])
    eps = entries("entry_points", ["id", "path", "path_state", "kind", "certainty", "claim_ids"])
    stack = entries("stack", ["name", "version", "claim_ids"])
    routes = entries("task_routes", ["id", "title", "document", "check_ids"])
    triggers = index.get("refresh_triggers")
    if not isinstance(triggers, list) or any(not isinstance(t, str) for t in triggers):
        err.append("index.json refresh_triggers must be an array of strings")

    def references(entry, key, prefix):
        values = entry.get(key)
        if not isinstance(values, list) or any(
                not isinstance(v, str) or not re.fullmatch(prefix + r"-\d{3}", v)
                for v in values):
            err.append(f"index.json {key} must be an array of {prefix}-### IDs")
            return []
        return values

    for e in eps:
        if not isinstance(e.get("certainty"), str) or e["certainty"] not in P.CERTAINTY:
            err.append(f"index.json entry_point {e.get('id')}: certainty must be one of {sorted(P.CERTAINTY)}")
    for e in stack:
        if e.get("version") is None and not e.get("note"):
            err.append(f"index.json stack '{e.get('name')}': null version requires a 'note'")
    for key, arr in (("entry_points", eps), ("stack", stack)):
        for e in arr:
            for cid in references(e, "claim_ids", "C"):
                if cid not in defs:
                    err.append(f"index.json {key}: claim_id {cid} is not defined")
    for e in routes:
        rid = e.get("id")
        if not isinstance(rid, str) or not re.fullmatch(r"R-\d{3}", rid) or rid not in defs:
            err.append(f"index.json task_routes: route {rid} is not defined in the pack")
        for vid in references(e, "check_ids", "V"):
            if vid not in defs:
                err.append(f"index.json task_routes {rid}: check {vid} is not defined")

    listed = {d["path"].split("/")[-1] for d in docs if isinstance(d.get("path"), str)}
    needed = ["agent.md", "project-context.md", "validation-matrix.md"]
    if profile in ("standard", "extended"):
        needed += ["README.md", "development-workflow.md"]
    for n in needed:
        if n not in listed:
            warn.append(f"index.json documents does not list {n}")
    if "sessions" not in listed and "session-handoff.md" not in listed:
        warn.append("index.json documents does not list the session store "
                    "(sessions/ or legacy session-handoff.md)")


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="Validate a generated Unity AI workflow pack")
    ap.add_argument("root")
    ap.add_argument("pack", nargs="?", default="docs/ai-workflow")
    ap.add_argument("--compile", action="store_true",
                    help="also run a filtered dotnet build (verify_compile.py)")
    ap.add_argument("--project", help="explicit .slnx/.sln/.csproj path for --compile")
    ap.add_argument("--fix-index", action="store_true",
                    help="refresh stale index.json documents list before validating")
    ap.add_argument("--verbose", action="store_true",
                    help="show all warnings without per-category capping")
    ap.add_argument("--json", action="store_true",
                    help="emit compact structured JSON")
    args = ap.parse_args(argv[1:])
    root = Path(args.root).resolve()
    pack = (root / args.pack).resolve()
    try:
        pack.relative_to(root)
    except ValueError:
        print(f"pack directory must be inside the repository: {pack}", file=sys.stderr)
        return 1
    if args.fix_index and (pack / "index.json").is_file():
        try:
            P.refresh_index(root, pack)
        except ValueError:
            pass
    err, warn = [], []
    texts = P.read_pack(root, pack)

    # ---- index and profile -------------------------------------------------
    index, profile = None, None
    if "index.json" not in texts:
        err.append("missing required file: index.json")
    else:
        try:
            index = json.loads(texts["index.json"])
            if not isinstance(index, dict):
                err.append("index.json must be a JSON object")
        except json.JSONDecodeError as e:
            err.append(f"index.json does not parse: {e}")
    if isinstance(index, dict):
        profile = str(index.get("profile", "")).lower()
        if profile not in P.PROFILES:
            err.append(f"index.json profile must be one of {sorted(P.PROFILES)}")

    required = ["agent.md", "project-context.md", "validation-matrix.md"]
    if profile in ("standard", "extended"):
        required += ["README.md", "development-workflow.md"]
    for n in required:
        if n not in texts:
            err.append(f"missing required file: {n} (profile '{profile}')")
    check_sessions(texts, err, warn)

    for name, text in texts.items():
        if "REPLACE_ME" in text:
            err.append(f"{name}: unresolved REPLACE_ME placeholder")

    # ---- size limits and AGENTS.md section ----------------------------------
    if "agent.md" in texts and len(texts["agent.md"].splitlines()) > P.AGENT_MD_LIMIT:
        err.append(f"agent.md exceeds {P.AGENT_MD_LIMIT} lines")
    if "AGENTS.md" in texts:
        sec = P.agents_section(texts["AGENTS.md"])
        if sec is None:
            warn.append("AGENTS.md has no ai-workflow begin/end markers; the 150-line cap "
                        "and ID scanning cannot be enforced")
        elif len(sec.strip().splitlines()) > P.AGENTS_SECTION_LIMIT:
            err.append(f"AGENTS.md workflow section exceeds {P.AGENTS_SECTION_LIMIT} lines")
    else:
        warn.append("root AGENTS.md not found; acceptable only with another verified entry mechanism")

    # ---- IDs ---------------------------------------------------------------
    defs = P.collect_defs(texts)
    for i, where in sorted(defs.items()):
        if i.startswith("V-") and any(n != "validation-matrix.md" for n in where):
            err.append(f"check {i}: definitions belong only in validation-matrix.md")
        if len(where) > 1:
            err.append(f"duplicate ID {i} defined in: {', '.join(where)}")
    for name, text in texts.items():
        for i in sorted(set(P.ANY_ID.findall(P.scan_text(name, text)))):
            if i not in defs:
                err.append(f"{name}: references undefined ID {i}")

    matrix_text = texts.get("validation-matrix.md", "")
    matrix = P.matrix_status(matrix_text)

    # ---- claims ------------------------------------------------------------
    claims = P.parse_claims(texts)
    graph = {}
    for cid, c in sorted(claims.items()):
        label = c["label"]
        if label not in P.LABELS:
            err.append(f"claim {cid}: invalid label '{label}'")
        if c["deps_raw"] is None:
            warn.append(f"claim {cid}: no deps: field (use 'deps: none')")
        for d in c["deps"]:
            if not re.fullmatch(r"C-\d{3}", d):
                err.append(f"claim {cid}: invalid dependency token '{d}'")
            elif d == cid:
                err.append(f"claim {cid}: depends on itself")
        graph[cid] = [d for d in c["deps"] if d != cid]
        if label in P.NEEDS_INVALIDATION:
            if not c["inval"]:
                err.append(f"claim {cid}: '{label}' claim needs an invalidates: field")
        for tok in c["inval"] or []:
            if tok not in P.INVALIDATION and not tok.startswith("project:"):
                err.append(f"claim {cid}: unknown invalidation token '{tok}' "
                           "(define it as 'project:<name>' in project-context.md)")
        if label == "execution_verified":
            vs = P.V_ID.findall(c["line"])
            if not vs:
                err.append(f"claim {cid}: execution_verified must cite a V-### check")
            for v in vs:
                if matrix.get(v) != "passed":
                    err.append(f"claim {cid}: cites {v} whose Status is '{matrix.get(v)}', not 'passed'")
        if label in ("source_verified", "serialized_verified") and c["path"] and "*" not in c["path"]:
            target = root / c["path"]
            if not target.exists():
                warn.append(f"claim {cid}: path not found: {c['path']} "
                            "(acceptable only for a partial export; say so in limit:)")
            elif label == "source_verified" and c["symbol"] and target.is_file():
                try:
                    body = target.read_text(encoding="utf-8")
                except (UnicodeDecodeError, OSError):
                    body = None
                if body is not None:
                    for part in [x for x in re.split(r"[.:()<>\s]+", c["symbol"]) if x]:
                        if not re.search(r"\b" + re.escape(part) + r"\b", body):
                            warn.append(f"claim {cid}: symbol '{part}' not found in {c['path']}")
                            break
    for cyc in P.find_cycles(graph):
        err.append("claim dependency cycle: " + " -> ".join(cyc))

    # ---- protected areas, not-inspected ------------------------------------
    ctx = texts.get("project-context.md", "")
    if not any(w == "project-context.md" for i, ws in defs.items() if i.startswith("P-") for w in ws):
        err.append("project-context.md defines no protected area (P-###)")
    if not re.search(r"^#{1,4}[ \t]+.*not[- ]inspected", ctx, re.I | re.M):
        err.append("project-context.md has no 'not inspected' section (canonical home)")

    # ---- findings ----------------------------------------------------------
    findings = P.all_blocks(texts, "F")
    if len(findings) > P.CAPS["findings"]:
        warn.append(f"{len(findings)} detailed findings exceed the cap of {P.CAPS['findings']}")
    for fid, body, name in findings:
        cls = (P.field(body, "Class") or "")
        parts = [x.strip() for x in cls.split("|")]
        if not parts or parts[0] not in P.FINDING_CLASSES:
            err.append(f"finding {fid}: invalid Class '{parts[0] if parts else ''}'")
        for p in parts[1:]:
            k, _, v = p.partition(":")
            k, v = k.strip().lower(), v.strip().lower()
            if k == "confidence" and v not in P.CONFIDENCE:
                err.append(f"finding {fid}: invalid Confidence '{v}'")
            if k == "basis" and v not in P.BASIS:
                err.append(f"finding {fid}: invalid Basis '{v}'")
        if not P.C_ID.search(P.field(body, "Evidence") or ""):
            err.append(f"finding {fid}: Evidence must cite at least one C-###")
        acc = P.field(body, "Smallest follow-up and acceptance") or ""
        vids = P.V_ID.findall(acc)
        if not vids:
            err.append(f"finding {fid}: acceptance must cite a V-### check")
        elif all(matrix.get(v) == "passed" for v in vids):
            warn.append(f"finding {fid}: acceptance check(s) passed; move it to closed findings")
    stubs = P.all_stubs(texts)
    if len(stubs) > P.CAPS["stubs"]:
        warn.append(f"{len(stubs)} overflow stubs exceed the cap of {P.CAPS['stubs']}")
    for sid, rest, name in stubs:
        cols = [x.strip() for x in rest.split("|")]
        if len(cols) < 4:
            err.append(f"stub {sid}: expected 'ID | class | impact | evidence IDs | reason deferred'")
            continue
        if cols[0] not in P.FINDING_CLASSES:
            err.append(f"stub {sid}: invalid class '{cols[0]}'")
        if not P.C_ID.search(cols[2]):
            err.append(f"stub {sid}: evidence column must cite a C-###")

    for fid, vid, name in P.all_closed(texts):
        if matrix.get(vid) != "passed":
            err.append(f"closed finding {fid}: closing check {vid} is '{matrix.get(vid)}', not 'passed'")

    # ---- routes ------------------------------------------------------------
    routes = P.all_blocks(texts, "R")
    if len(routes) > P.CAPS["routes"]:
        warn.append(f"{len(routes)} routes exceed the cap of {P.CAPS['routes']}")
    for rid, body, name in routes:
        if not (P.field(body, "Start") or "").strip():
            err.append(f"route {rid}: missing Start:")
        if not P.V_ID.search(P.field(body, "Checks") or ""):
            err.append(f"route {rid}: Checks: must cite at least one V-###")

    # ---- increments --------------------------------------------------------
    incs = P.all_blocks(texts, "I")
    if len(incs) > P.CAPS["increments"]:
        warn.append(f"{len(incs)} increments exceed the cap of {P.CAPS['increments']}")
    hard = {}
    for iid, body, name in incs:
        st = (P.field(body, "Status") or "").strip()
        if st not in P.INC_STATUSES:
            err.append(f"increment {iid}: invalid Status '{st}'")
        exit_ids = P.V_ID.findall(P.field(body, "Exit check") or "")
        if not exit_ids:
            err.append(f"increment {iid}: Exit check must cite a V-###")
        hard[iid] = P.I_ID.findall(P.field(body, "Hard depends on") or "")
        if st == "done":
            need = set(exit_ids) | set(P.V_ID.findall(P.field(body, "Verification depends on") or ""))
            for v in sorted(need):
                if matrix.get(v) != "passed":
                    err.append(f"increment {iid}: Status 'done' but {v} is '{matrix.get(v)}', not 'passed'")
    for cyc in P.find_cycles(hard):
        err.append("increment hard-dependency cycle: " + " -> ".join(cyc))

    # ---- validation matrix -------------------------------------------------
    vblocks = P.blocks(matrix_text, "V")
    for vid, body in vblocks:
        for label in ("Preconditions and environment", "Runner or exact manual input path",
                      "Expected observable result"):
            if not (P.field(body, label) or "").strip():
                err.append(f"check {vid}: missing {label}:")
        stat = (P.field(body, "Status") or "").strip("`* ")
        if len(re.findall(r"^[ \t]*Status:", body, re.M)) != 1:
            err.append(f"check {vid}: must have exactly one Status: line")
        if stat not in P.STATUSES:
            err.append(f"check {vid}: invalid Status '{stat}'")
        mode = (P.field(body, "Mode") or "").strip("`* ")
        if mode not in P.MODES:
            err.append(f"check {vid}: invalid Mode '{mode}'")
        obs = (P.field(body, "Observed result and evidence location") or "").strip().lower()
        if stat in ("passed", "failed") and obs in ("", "none", "n/a", "none yet", "-"):
            err.append(f"check {vid}: Status '{stat}' requires an observed result and evidence location")

    # ---- Unity assets, GUIDs, and documented project paths -----------------
    has_serialized = any(c["label"] == "serialized_verified" for c in claims.values())
    check_assets(root, err, warn, has_serialized_claims=has_serialized)
    check_doc_paths(root, texts, err, warn)

    # ---- index -------------------------------------------------------------
    if isinstance(index, dict):
        check_index(index, root, defs, profile, err, warn)

    # ---- optional compiler bridge -----------------------------------------
    compile_result = None
    if args.compile:
        try:
            import verify_compile as V
        except ImportError as exc:
            err.append(f"--compile unavailable: {exc}")
        else:
            compile_result = V.run_compile(root, args.project)
            if not args.json:
                for line in V.summarize(compile_result):
                    print(line)
            if compile_result["status"] == "failed":
                err.append(f"C# compilation failed ({len(compile_result['errors'])} errors)")
            elif compile_result["status"] in ("no_project", "dotnet_missing", "error"):
                warn.append(f"C# compilation not verified: {compile_result['status']}")

    warn_out = warn if args.verbose else _cap_warnings(warn)
    if args.json:
        payload = {
            "errors": err,
            "warnings": warn_out,
            "error_count": len(err),
            "warning_count": len(warn),
            "compile": compile_result,
        }
        print(json.dumps(payload, indent=2))
        return 1 if err else 0

    for w in warn_out:
        print(f"WARN  {w}")
    for e in err:
        print(f"ERROR {e}")
    print(f"\n{len(err)} error(s), {len(warn)} warning(s)")
    return 1 if err else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
