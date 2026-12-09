#!/usr/bin/env python3
"""Print a route list, a bounded task context, or a token-lean source excerpt.

Usage:
    python context.py ROOT [--pack DIR] [--route R-001] [--max-chars 16000]
    python context.py ROOT --file Assets/Scripts/Game/Health.cs [--skeleton]
    python context.py ROOT --file Assets/Scripts/Game/Health.cs --method TakeDamage
    python context.py ROOT --file Assets/Scenes/Dev.unity [--filter GameManager]
    python context.py ROOT --file A.cs --file B.cs [--public-only] [--compact]
    python context.py ROOT --symbol Health [--symbol Bootstrap]
    python context.py ROOT --file Assets/Cfg/Tuning.asset [--stats]

Repeat --route to select multiple routes. C# files print a skeleton (using,
types, serialized/public fields, signatures, XML docs); --method prints full
bodies. Unity .unity/.prefab files print a condensed GameObject hierarchy.
Sessions load from sessions/<branch-slug>__<actor-slug>.md: the active branch in full,
other branches as five-line headers. No files are modified.
Read applicable AGENTS.md instructions and agent.md before using this excerpt.
Exit 0 = success, 1 = invalid selection/pack, 2 = context exceeds the output budget.
"""
import argparse
import math
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import packlib as P

SKIP_DIRS = {".git", ".plastic", "Library", "Temp", "Obj", "Logs", "Builds",
             "UserSettings", "node_modules", ".idea", ".vs", ".vscode", "PackageCache"}


# ---------------------------------------------------------------------------
# C# skeleton extraction (standard library only)
# ---------------------------------------------------------------------------

TYPE_DECL = re.compile(r"\b(class|struct|interface|enum|record)\s+([A-Za-z_]\w*)")
CONTROL = {"if", "for", "foreach", "while", "switch", "using", "lock", "catch",
           "fixed", "checked", "unchecked", "do", "else", "try"}


def _mask_csharp(text):
    """Blank comments and string literals while preserving offsets and newlines."""
    out = list(text)
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            while i < n and text[i] != "\n":
                out[i] = " "
                i += 1
            continue
        if c == "/" and nxt == "*":
            out[i] = out[i + 1] = " "
            i += 2
            while i < n and not (text[i] == "*" and i + 1 < n and text[i + 1] == "/"):
                if text[i] != "\n":
                    out[i] = " "
                i += 1
            if i < n:
                out[i] = " "
                if i + 1 < n:
                    out[i + 1] = " "
                i += 2
            continue
        if text.startswith('"""', i):
            q = 0
            while i + q < n and text[i + q] == '"':
                q += 1
            for k in range(q):
                out[i + k] = " "
            i += q
            while i < n:
                if text.startswith('"' * q, i):
                    for k in range(q):
                        out[i + k] = " "
                    i += q
                    break
                if text[i] != "\n":
                    out[i] = " "
                i += 1
            continue
        if c == '"':
            verbatim = i > 0 and text[i - 1] == "@"
            out[i] = " "
            i += 1
            while i < n:
                if verbatim and text[i] == '"' and i + 1 < n and text[i + 1] == '"':
                    out[i] = out[i + 1] = " "
                    i += 2
                    continue
                if not verbatim and text[i] == "\\" and i + 1 < n:
                    out[i] = out[i + 1] = " "
                    i += 2
                    continue
                if text[i] == '"':
                    out[i] = " "
                    i += 1
                    break
                if text[i] != "\n":
                    out[i] = " "
                i += 1
            continue
        if c == "'":
            out[i] = " "
            i += 1
            while i < n:
                if text[i] == "\\" and i + 1 < n:
                    out[i] = out[i + 1] = " "
                    i += 2
                    continue
                if text[i] == "'":
                    out[i] = " "
                    i += 1
                    break
                if text[i] != "\n":
                    out[i] = " "
                i += 1
            continue
        i += 1
    return "".join(out)


def _line_start(text, index):
    return text.rfind("\n", 0, index) + 1


def _doc_start(text, index, floor=0):
    """Start of the contiguous /// block immediately above a declaration."""
    start = _line_start(text, index)
    if start < floor:
        return index
    while start > 0:
        prev_end = start - 1
        prev_start = _line_start(text, prev_end)
        line = text[prev_start:prev_end].strip()
        if line.startswith("///"):
            start = prev_start
        else:
            break
    return start


def _skip_ws(masked, i):
    n = len(masked)
    while i < n and masked[i].isspace():
        i += 1
    return i


def _match_brace(masked, open_index):
    depth = 0
    for i in range(open_index, len(masked)):
        if masked[i] == "{":
            depth += 1
        elif masked[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return None


def _visibility(header):
    h = re.sub(r"\[[^\]]*\]", " ", header)
    for word in ("public", "protected", "internal", "private"):
        if re.search(r"\b" + word + r"\b", h):
            return word
    return "private"


def _is_serialized(header):
    return bool(re.search(r"\[\s*(?:field:\s*)?(?:SerializeField|SerializeReference)\b", header))


def _method_name(header):
    m = re.search(r"([A-Za-z_]\w*)\s*(?:<[^>{}()]*>)?\s*\(", header)
    if m:
        return m.group(1)
    return "(anonymous)"


def _field_name(header):
    m = re.search(r"([A-Za-z_]\w*)\s*(?:=[^;]*)?;\s*$", header)
    return m.group(1) if m else "?"


def _accessors(text, open_index, close_index):
    body = _mask_csharp(text[open_index + 1:close_index])
    names = []
    for m in re.finditer(r"((?:(?:public|protected|internal|private)\s+)?(?:get|set|init))\b", body):
        names.append(m.group(1).strip())
    return "{ " + " ".join(n + ";" for n in names) + " }" if names else "{ ... }"


def _scan_csharp(text):
    masked = _mask_csharp(text)
    records = []

    def scan(start, end, mode, in_interface=False):
        out = []
        i = start
        while i < end:
            i = _skip_ws(masked, i)
            if i >= end:
                break
            if masked[i] == "#":
                nl = masked.find("\n", i)
                i = end if nl == -1 else nl + 1
                continue
            seg_start = i
            j = i
            paren = bracket = 0
            term, open_index = None, None
            while j < end:
                c = masked[j]
                if c == "(":
                    paren += 1
                elif c == ")":
                    paren = max(0, paren - 1)
                elif c == "[":
                    bracket += 1
                elif c == "]":
                    bracket = max(0, bracket - 1)
                elif paren == 0 and bracket == 0 and c == ";":
                    term = ";"
                    break
                elif paren == 0 and bracket == 0 and c == "{":
                    open_index = j
                    break
                j += 1

            if term == ";":
                header = text[seg_start:j + 1]
                h = masked[seg_start:j].strip()
                if re.match(r"(?:global\s+)?using\b", h):
                    kind, name = "using", ""
                elif re.match(r"\[assembly:", h):
                    kind, name = "assembly", ""
                elif re.search(r"\bnamespace\b", h):
                    kind, name = "namespace-file", ""
                elif re.match(r"delegate\b|.*\bdelegate\b", h):
                    kind = "delegate"
                    name = _method_name(h)
                elif "=>" in h and _method_name(h) != "(anonymous)":
                    kind = "method-expression"
                    name = _method_name(h)
                elif "=>" in h:
                    kind, name = "property-expression", ""
                elif "(" in h:
                    kind = "method-decl"
                    name = _method_name(h)
                else:
                    kind, name = "field", _field_name(h)
                out.append({"kind": kind, "name": name, "doc_start": _doc_start(text, seg_start, start),
                            "decl_start": seg_start, "sig_end": j + 1, "body_open": None,
                            "body_close": None, "header": header, "children": [],
                            "interface": in_interface})
                i = j + 1
                continue

            if open_index is None:
                break
            close = _match_brace(masked, open_index)
            if close is None or close > end:
                close = end - 1
            header = masked[seg_start:open_index]
            h = header.strip()
            type_match = TYPE_DECL.search(header)
            if type_match:
                kind = "enum" if type_match.group(1) == "enum" else "type"
                rec = {"kind": kind, "name": type_match.group(2),
                       "doc_start": _doc_start(text, seg_start, start), "decl_start": seg_start,
                       "sig_end": open_index, "body_open": open_index, "body_close": close,
                       "header": header, "children": [], "interface": in_interface}
                if kind != "enum":
                    rec["children"] = scan(open_index + 1, close, "type",
                                             type_match.group(1) == "interface")
                out.append(rec)
            elif re.search(r"\bnamespace\b", h):
                rec = {"kind": "namespace", "name": "", "doc_start": _doc_start(text, seg_start, start),
                       "decl_start": seg_start, "sig_end": open_index, "body_open": open_index,
                       "body_close": close, "header": header, "children": [],
                       "interface": in_interface}
                rec["children"] = scan(open_index + 1, close, "namespace", in_interface)
                out.append(rec)
            elif "(" in h and not re.match(r"(?:" + "|".join(CONTROL) + r")\b", h):
                out.append({"kind": "method", "name": _method_name(h),
                            "doc_start": _doc_start(text, seg_start, start), "decl_start": seg_start,
                            "sig_end": open_index, "body_open": open_index, "body_close": close,
                            "header": header, "children": [], "interface": in_interface})
            elif "=>" in h:
                out.append({"kind": "property-expression", "name": "",
                            "doc_start": _doc_start(text, seg_start, start), "decl_start": seg_start,
                            "sig_end": open_index, "body_open": open_index, "body_close": close,
                            "header": header, "children": [], "interface": in_interface})
            else:
                out.append({"kind": "property", "name": "",
                            "doc_start": _doc_start(text, seg_start, start), "decl_start": seg_start,
                            "sig_end": open_index, "body_open": open_index, "body_close": close,
                            "header": header, "children": [], "interface": in_interface})
            i = close + 1
        return out

    records = scan(0, len(text), "file")
    return text, masked, records


def _line_of(text, offset):
    return text.count("\n", 0, max(0, offset)) + 1


def _line_tag(rec, text):
    first = _line_of(text, rec["decl_start"])
    close = rec.get("body_close")
    last = _line_of(text, close) if close is not None else first
    return f" // L{first}-L{last}" if last > first else f" // L{first}"


def _include_record(rec, public_only=False):
    kind = rec["kind"]
    if kind in ("using", "namespace-file", "namespace", "type", "enum"):
        return True
    if kind in ("method", "method-decl", "method-expression") and not public_only:
        return True
    if rec.get("interface"):
        return True
    visibility = _visibility(rec["header"])
    return visibility in ("public", "protected") or _is_serialized(rec["header"])


def _collapse_expression(segment):
    """Shorten long or multiline expression-bodied members to `=> ...;`."""
    idx = segment.find("=>")
    if idx == -1:
        return segment
    expr = segment[idx + 2:].strip()
    if "\n" in expr or len(expr) > 40:
        return segment[:idx] + "=> ...;"
    return segment


def _render_csharp(rec, text, opts):
    start = rec["doc_start"]
    kind = rec["kind"]
    tag = _line_tag(rec, text) if opts.get("lines") else ""
    if kind == "enum":
        return text[start:rec["body_close"] + 1].rstrip()
    if kind in ("type", "namespace"):
        head = text[start:rec["body_open"]].rstrip()
        indent = " " * (rec["decl_start"] - _line_start(text, rec["decl_start"]))
        inner = [_render_csharp(child, text, opts) for child in rec["children"]
                 if _include_record(child, opts.get("public_only"))]
        body = "\n".join(part for part in inner if part)
        type_tag = tag if kind == "type" else ""
        if body:
            return head + " {" + type_tag + "\n" + body + "\n" + indent + "}"
        return head + " { }" + type_tag
    if kind == "method":
        return text[start:rec["body_open"]].rstrip() + " { ... }" + tag
    if kind == "property":
        return (text[start:rec["body_open"]].rstrip() + " "
                + _accessors(text, rec["body_open"], rec["body_close"]))
    segment = text[start:rec["sig_end"]].rstrip()
    if kind in ("method-expression", "property-expression"):
        return _collapse_expression(segment)
    return segment


USING_NAME = re.compile(r"\s*(?:global\s+)?using\s+(?:static\s+)?([^;=]+);")


def csharp_skeleton(text, include_lines=True, public_only=False, compact_usings=False):
    """Signatures, fields, attributes, and XML docs; implementation bodies omitted."""
    _, _, records = _scan_csharp(text)
    opts = {"lines": include_lines, "public_only": public_only}
    parts, usings = [], []

    def flush():
        if usings:
            parts.append("// usings: " + ", ".join(usings))
            del usings[:]

    for rec in records:
        if not _include_record(rec, public_only):
            continue
        if compact_usings and rec["kind"] == "using":
            m = USING_NAME.match(rec["header"])
            if m:
                usings.append(m.group(1).strip())
                continue
        flush()
        rendered = _render_csharp(rec, text, opts)
        if rendered:
            parts.append(rendered)
    flush()
    return "\n".join(parts)


def _method_slice(rec, text):
    if rec.get("body_close") is not None:
        return text[rec["doc_start"]:rec["body_close"] + 1].rstrip()
    return text[rec["doc_start"]:rec["sig_end"]].rstrip()


def csharp_methods(text, methods):
    """Full implementation slices for the requested method names (overloads included)."""
    _, _, records = _scan_csharp(text)
    wanted = {m.rsplit(".", 1)[-1] for m in methods}
    found, names = [], set()

    def walk(items):
        for rec in items:
            if rec["kind"] in ("method", "method-decl", "method-expression") and rec["name"] in wanted:
                found.append(_method_slice(rec, text))
                names.add(rec["name"])
            walk(rec["children"])

    walk(records)
    missing = sorted(wanted - names)
    if missing:
        raise ValueError("method(s) not found: " + ", ".join(missing))
    return "\n\n".join(found)


# ---------------------------------------------------------------------------
# Unity YAML condenser (.unity / .prefab)
# ---------------------------------------------------------------------------

UNITY_DOC = re.compile(r"^--- !u!(\d+) &(-?\d+)(?: stripped)?\s*$", re.M)


def _yaml_key(body, key):
    m = re.search(r"^  " + re.escape(key) + r":\s*(.*)$", body, re.M)
    return m.group(1).strip() if m else None


def _yaml_file_ids(body, key):
    m = re.search(r"^  " + re.escape(key) + r":\s*\n((?:  - .*\n?)*)", body, re.M)
    return re.findall(r"fileID:\s*(-?\d+)", m.group(1)) if m else []


def _yaml_vec(value, keys):
    if not value:
        return None
    if value.startswith("{"):
        out = []
        for k in keys:
            m = re.search(r"\b" + k + r":\s*(-?[\d.eE+-]+)", value)
            out.append(m.group(1).rstrip(".") if m else "0")
        return ", ".join(out)
    return value


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _quat_euler(value):
    """Unity (ZXY-order) Euler angles in degrees from an inline quaternion."""
    if not value:
        return "0, 0, 0"
    parts = {}
    for k in ("x", "y", "z", "w"):
        m = re.search(r"\b" + k + r":\s*(-?[\d.eE+-]+)", value)
        parts[k] = _num(m.group(1)) if m else 0.0
    x, y, z, w = parts["x"], parts["y"], parts["z"], parts["w"]
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, 2 * (w * x - y * z)))))
    yaw = math.degrees(math.atan2(2 * (w * y + z * x), 1 - 2 * (x * x + y * y)))
    roll = math.degrees(math.atan2(2 * (w * z + x * y), 1 - 2 * (x * x + z * z)))

    def fmt(v):
        v = round(v, 1)
        if v == 0:
            v = 0.0
        return f"{v:g}"
    return ", ".join(fmt(v) for v in (pitch, yaw, roll))


GUID_LINE = re.compile(r"^guid:\s*([0-9a-fA-F]{32})\s*$", re.M)
REF_FULL = re.compile(r"\{fileID:\s*(-?\d+),\s*guid:\s*([0-9a-fA-F]{32}),\s*type:\s*\d+\}")
REF_LOCAL = re.compile(r"\{fileID:\s*(-?\d+)\}")
MAX_META_FILES = 40000
UNITY_TRANSFORMS = ("Transform", "RectTransform")


def _asset_guids(root):
    """guid -> asset file name for Assets/ and Packages/ .meta files (bounded)."""
    mapping, count = {}, 0
    for base in (Path(root) / "Assets", Path(root) / "Packages"):
        if not base.is_dir():
            continue
        for meta in base.rglob("*.meta"):
            count += 1
            if count > MAX_META_FILES:
                return mapping
            try:
                text = meta.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            m = GUID_LINE.search(text)
            if m:
                mapping[m.group(1).lower()] = meta.name[:-5]
    return mapping


def _script_guids(root):
    return {g: n for g, n in _asset_guids(root).items() if n.endswith(".cs")}


def _resolve_ref(value, names):
    m = REF_FULL.fullmatch(value)
    if not m:
        return None
    guid = m.group(2).lower()
    return "-> " + (names.get(guid) or "guid:" + guid[:8])


def _is_null_ref(value):
    return bool(re.fullmatch(r"\{fileID:\s*0\}", value))


def _vec_equals(text, target):
    if not text:
        return True
    try:
        nums = [float(p) for p in text.split(",")]
    except ValueError:
        return False
    return len(nums) == len(target) and all(abs(a - b) < 1e-6 for a, b in zip(nums, target))


def _clip(value, limit=30):
    return value if len(value) <= limit else value[:limit - 3] + "..."


def _parse_unity_docs(text):
    matches = list(UNITY_DOC.finditer(text))
    docs = []
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[match.end():end]
        first = next((line for line in body.splitlines() if line.strip()), "")
        type_name = first.split(":", 1)[0].strip() if ":" in first else ""
        docs.append({"class_id": match.group(1), "anchor": match.group(2),
                     "type": type_name, "body": body})
    return docs


def _script_name(script_guids, value):
    if not value:
        return None, None
    m = re.search(r"guid:\s*([0-9a-fA-F]{32})", value)
    guid = m.group(1).lower() if m else None
    return (script_guids.get(guid) if guid else None), guid


def _list_len(body, pos):
    count = 0
    for line in body[pos:].splitlines()[1:]:
        if line.startswith("  - "):
            count += 1
        elif line.startswith("    ") or not line.strip():
            continue
        else:
            break
    return count


def _field_lines(body, include_lists=False):
    """Serialized (non-m_) authored fields for a MonoBehaviour document."""
    fields = []
    for m in re.finditer(r"^  ([A-Za-z_]\w*):[ \t]*(.*)$", body, re.M):
        key, value = m.group(1), m.group(2).strip()
        if key.startswith("m_"):
            continue
        if not value:
            if include_lists:
                n = _list_len(body, m.end())
                if n:
                    fields.append((key, f"[{n} items]"))
            continue
        if value in ("[]", "{}") or value.startswith("[") or _is_null_ref(value):
            continue
        fields.append((key, value))
    return fields


def _transform_entry(t):
    parts = []
    rect = t["rect"]
    if rect:
        if not _vec_equals(rect["anchored"], (0, 0)):
            parts.append(f"Pos: {rect['anchored']}")
        if not _vec_equals(rect["size"], (0, 0)):
            parts.append(f"Size: {rect['size']}")
        if not (_vec_equals(rect["amin"], (0.5, 0.5)) and _vec_equals(rect["amax"], (0.5, 0.5))):
            parts.append(f"Anchors: {rect['amin']}..{rect['amax']}")
    elif not _vec_equals(t["pos"], (0, 0, 0)):
        parts.append(f"Pos: {t['pos']}")
    if not _vec_equals(t["rot"], (0, 0, 0)):
        parts.append(f"Rot: {t['rot']}")
    if not _vec_equals(t["scale"], (1, 1, 1)):
        parts.append(f"Scale: {t['scale']}")
    if rect:
        return f"RectTransform ({' | '.join(parts)})" if parts else "RectTransform"
    return f"Transform ({' | '.join(parts)})" if parts else None


def _instance_label(inst):
    ov = [(p, v) for p, v in inst["overrides"] if p != "m_Name"]
    shown = ", ".join(f"{p}={_clip(v)}" for p, v in ov[:6])
    extra = f", +{len(ov) - 6} more" if len(ov) > 6 else ""
    detail = f"source: {inst['source']}"
    if ov:
        detail += f"; overrides({len(ov)}): {shown}{extra}"
    return f"PrefabInstance: {inst['name']} ({detail})"


def _rect_of(body):
    return {"anchored": _yaml_vec(_yaml_key(body, "m_AnchoredPosition"), ("x", "y")),
            "size": _yaml_vec(_yaml_key(body, "m_SizeDelta"), ("x", "y")),
            "amin": _yaml_vec(_yaml_key(body, "m_AnchorMin"), ("x", "y")),
            "amax": _yaml_vec(_yaml_key(body, "m_AnchorMax"), ("x", "y"))}


def unity_summary(root, path, filter_term=None):
    """Compact GameObject/Transform/MonoBehaviour/PrefabInstance hierarchy."""
    root = Path(root)
    text = path.read_text(encoding="utf-8", errors="replace")
    docs = _parse_unity_docs(text)
    if not docs:
        return f"[Unity YAML without documents: {path.name}]"
    names = _asset_guids(root)

    gameobjects, transforms, behaviours, instances, by_anchor = {}, {}, {}, {}, {}
    for doc in docs:
        anchor, body, kind = doc["anchor"], doc["body"], doc["type"]
        by_anchor[anchor] = doc
        if kind == "GameObject":
            gameobjects[anchor] = {
                "name": (_yaml_key(body, "m_Name") or "").strip("'\"") or "(unnamed)",
                "active": _yaml_key(body, "m_IsActive") != "0",
                "tag": (_yaml_key(body, "m_TagString") or "Untagged").strip("'\""),
            }
        elif kind in UNITY_TRANSFORMS:
            parent = _yaml_key(body, "m_Father") or ""
            pm = re.search(r"fileID:\s*(-?\d+)", parent)
            go = re.search(r"fileID:\s*(-?\d+)", _yaml_key(body, "m_GameObject") or "")
            transforms[anchor] = {
                "go": go.group(1) if go else None,
                "parent": pm.group(1) if pm else "0",
                "children": _yaml_file_ids(body, "m_Children"),
                "pos": _yaml_vec(_yaml_key(body, "m_LocalPosition"), ("x", "y", "z")),
                "rot": _quat_euler(_yaml_key(body, "m_LocalRotation")),
                "scale": _yaml_vec(_yaml_key(body, "m_LocalScale"), ("x", "y", "z")),
                "rect": _rect_of(body) if kind == "RectTransform" else None,
            }
        elif kind == "MonoBehaviour":
            go = re.search(r"fileID:\s*(-?\d+)", _yaml_key(body, "m_GameObject") or "")
            script, guid = _script_name(names, _yaml_key(body, "m_Script"))
            behaviours.setdefault(go.group(1) if go else None, []).append({
                "script": script, "guid": guid, "fields": _field_lines(body)})
        elif kind == "PrefabInstance":
            mods = [(m.group(1).strip(), m.group(2).strip()) for m in re.finditer(
                r"^[ \t]+propertyPath:[ \t]*(.+)\n[ \t]+value:[ \t]*(.*)$", body, re.M)]
            parent = re.search(r"m_TransformParent:\s*\{fileID:\s*(-?\d+)", body)
            src = re.search(r"m_SourcePrefab:\s*\{[^}]*guid:\s*([0-9a-fA-F]{32})", body)
            source = names.get(src.group(1).lower(), "guid:" + src.group(1)[:8]) if src else "?"
            label = next((v for p, v in mods if p == "m_Name"), None) or source
            instances[anchor] = {"parent": parent.group(1) if parent else "0",
                                 "source": source, "name": label, "overrides": mods}

    def name_of_fileid(file_id):
        doc = by_anchor.get(file_id)
        if not doc:
            return None
        if doc["type"] == "GameObject":
            return gameobjects.get(file_id, {}).get("name")
        if doc["type"] == "PrefabInstance":
            return instances.get(file_id, {}).get("name")
        if doc["type"] in UNITY_TRANSFORMS + ("MonoBehaviour",):
            go = re.search(r"fileID:\s*(-?\d+)", _yaml_key(doc["body"], "m_GameObject") or "")
            return gameobjects.get(go.group(1), {}).get("name") if go else None
        return None

    def render_value(value):
        m = REF_LOCAL.fullmatch(value)
        if m:
            target = name_of_fileid(m.group(1))
            return f"-> {target}" if target else f"-> #{m.group(1)}"
        ref = _resolve_ref(value, names)
        if ref:
            return ref
        return value if len(value) <= 60 else value[:57] + "..."

    def render_component(go, transform_anchor):
        entries = []
        t = transforms.get(transform_anchor) if transform_anchor else None
        entry = _transform_entry(t) if t else None
        if entry:
            entries.append(entry)
        for mono in behaviours.get(go, []):
            label = mono["script"] or f"<script {mono['guid'][:8] + '...' if mono['guid'] else '?'}>"
            details = []
            if mono["guid"]:
                details.append("guid: " + mono["guid"][:8])
            fields = mono["fields"][:8]
            details += [f"{k}: {render_value(v)}" for k, v in fields]
            if len(mono["fields"]) > len(fields):
                details.append(f"... +{len(mono['fields']) - len(fields)} fields")
            suffix = " (" + ", ".join(details) + ")" if details else ""
            entries.append(f"MonoBehaviour: {label}{suffix}")
        return entries

    go_transform = {t["go"]: a for a, t in transforms.items() if t["go"]}
    inst_by_parent = {}
    for anchor, inst in instances.items():
        inst_by_parent.setdefault(inst["parent"], []).append(anchor)

    def children(node):
        if node[0] != "go":
            return []
        t = go_transform.get(node[1])
        out = []
        if t:
            for c in transforms[t]["children"]:
                tc = transforms.get(c)
                if tc and tc["go"] in gameobjects:
                    out.append(("go", tc["go"]))
            out += [("pi", a) for a in inst_by_parent.get(t, [])]
        return out

    roots = []
    for anchor, t in transforms.items():
        if (t["parent"] in ("0", "") or t["parent"] not in transforms) and t["go"] in gameobjects:
            roots.append(("go", t["go"]))
    for go in gameobjects:
        if go not in go_transform and ("go", go) not in roots:
            roots.append(("go", go))
    for parent, anchors in inst_by_parent.items():
        if parent in ("0", "") or parent not in transforms:
            roots += [("pi", a) for a in anchors]

    term = filter_term.lower() if filter_term else None
    matched, keep = set(), None
    if term:
        for go, g in gameobjects.items():
            hay = [g["name"], g["tag"]] + [m["script"] or "" for m in behaviours.get(go, [])]
            if any(term in h.lower() for h in hay):
                matched.add(("go", go))
        for anchor, inst in instances.items():
            hay = [inst["name"], inst["source"]] + [v for _, v in inst["overrides"]]
            if any(term in h.lower() for h in hay):
                matched.add(("pi", anchor))
        parent_of = {}
        for go in gameobjects:
            for kid in children(("go", go)):
                parent_of[kid] = ("go", go)
        keep = set(matched)
        for node in matched:
            while node in parent_of:
                node = parent_of[node]
                keep.add(node)

    def render(node, prefix, last):
        branch = "└──" if last else "├──"
        pad = "    " if last else "│   "
        if node[0] == "pi":
            return [f"{prefix}{branch} {_instance_label(instances[node[1]])}"]
        g = gameobjects[node[1]]
        kids = [k for k in children(node) if keep is None or k in keep]
        lines = [f"{prefix}{branch} GameObject: {g['name']} "
                 f"(Active: {'true' if g['active'] else 'false'}, Tag: {g['tag']})"]
        entries = []
        if keep is None or node in matched:
            entries = render_component(node[1], go_transform.get(node[1]))
        for i, entry in enumerate(entries):
            tail = "└──" if i == len(entries) - 1 and not kids else "├──"
            lines.append(f"{prefix}{pad}{tail} {entry}")
        for i, kid in enumerate(kids):
            lines += render(kid, prefix + pad, i == len(kids) - 1)
        return lines

    label = "Scene" if path.suffix == ".unity" else "Prefab"
    header = f"[{label}: {path.relative_to(root.resolve()).as_posix()}]"
    if term:
        header += f' filter "{filter_term}": {len(matched)} match(es) of {len(gameobjects) + len(instances)}'
    lines = [header]
    seen = set()
    ordered = [n for n in roots if (keep is None or n in keep)]
    for i, node in enumerate(ordered):
        if node in seen:
            continue
        seen.add(node)
        lines += render(node, "", i == len(ordered) - 1)
    if len(lines) == 1:
        lines.append(f'(no GameObject matches "{filter_term}")' if term
                     else "(no GameObject hierarchy found)")
    return "\n".join(lines)


def asset_summary(root, path):
    """Compact ScriptableObject (.asset) summary: script, name, authored fields."""
    root = Path(root)
    text = path.read_text(encoding="utf-8", errors="replace")
    rel = path.relative_to(root.resolve()).as_posix()
    docs = _parse_unity_docs(text)
    mono = next((d for d in docs if d["type"] == "MonoBehaviour"), None)
    if mono is None:
        return f"[Asset: {rel}]\n(no ScriptableObject document; open it in the editor)"
    names = _asset_guids(root)
    body = mono["body"]
    script, guid = _script_name(names, _yaml_key(body, "m_Script"))
    label = script or (f"<script {guid[:8]}...>" if guid else "?")
    asset_name = (_yaml_key(body, "m_Name") or "").strip("'\"")
    lines = [f"[Asset: {rel}]",
             f"ScriptableObject: {label}" + (f" (name: {asset_name})" if asset_name else "")]
    fields = _field_lines(body, include_lists=True)
    for key, value in fields[:24]:
        lines.append(f"  {key}: {_resolve_ref(value, names) or _clip(value, 60)}")
    if len(fields) > 24:
        lines.append(f"  ... +{len(fields) - 24} fields")
    return "\n".join(lines)


def project_file(root, name):
    root = Path(root).resolve()
    path = Path(name)
    path = (root / path).resolve() if not path.is_absolute() else path.resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"file is outside the repository: {name}") from exc
    if not path.is_file():
        raise ValueError(f"file not found: {name}")
    return path


def file_context(root, name, methods=None, filter_term=None, public_only=False,
                 compact_usings=False):
    path = project_file(root, name)
    rel = path.relative_to(Path(root).resolve()).as_posix()
    if path.suffix == ".cs":
        text = path.read_text(encoding="utf-8", errors="replace")
        if methods:
            return f"# Full method context: {rel}\n\n" + csharp_methods(text, methods)
        return (f"# C# skeleton: {rel}\n\n"
                + csharp_skeleton(text, True, public_only, compact_usings))
    if path.suffix in (".unity", ".prefab"):
        return unity_summary(root, path, filter_term)
    if path.suffix == ".asset":
        return asset_summary(root, path)
    raise ValueError("--file supports .cs, .unity, .prefab, and .asset files")


def select(texts, route_ids, session_branch=None, session_actor=None, include_sessions=True,
           compact=False):
    def block(identifier, name, body):
        heading = re.search(r"^#{2,4}[ \t]+" + re.escape(identifier) + r"\b[^\n]*",
                            P.scan_text(name, texts[name]), re.M)
        return (identifier, name, heading.group(0) + "\n" + body.strip())

    routes = {rid: (body, name) for rid, body, name in P.all_blocks(texts, "R")}
    if not routes:
        raise ValueError("no routes found; generate a pack first")
    if not route_ids:
        lines = ["Routes (choose --route R-###; repeat for a task spanning routes):"]
        for rid, (body, name) in sorted(routes.items()):
            lines.append(f"{rid} [{name}] Start: {P.field(body, 'Start') or 'unspecified'}")
        return "\n".join(lines) + "\n"
    missing = set(route_ids) - routes.keys()
    if missing:
        raise ValueError("undefined routes: " + ", ".join(sorted(missing)))

    claims = P.parse_claims(texts)
    needed, selected, finding_ids = set(), [], set()
    for rid in sorted(set(route_ids)):
        body, name = routes[rid]
        selected.append(block(rid, name, body))
        needed.update(P.ANY_ID.findall(body))

    def expand_claims():
        queue = [i for i in needed if i.startswith("C-")]
        seen = set()
        while queue:
            cid = queue.pop()
            if cid in seen:
                continue
            seen.add(cid)
            if cid not in claims:
                raise ValueError(f"undefined claim: {cid}; run validate_pack.py")
            refs = set(claims[cid]["deps"]) | set(P.V_ID.findall(claims[cid]["line"]))
            needed.update(refs)
            queue.extend(i for i in refs if i.startswith("C-"))

    expand_claims()
    findings = P.all_blocks(texts, "F")
    while True:
        added = False
        for fid, body, name in findings:
            if fid not in finding_ids and (fid in needed or
                    set(P.C_ID.findall(P.field(body, "Evidence") or "")) & needed):
                selected.append(block(fid, name, body))
                finding_ids.add(fid)
                needed.update(P.ANY_ID.findall(body))
                added = True
        if not added:
            break
        expand_claims()
    for cid in sorted(needed):
        if cid in claims:
            c = claims[cid]
            selected.append((cid, c["file"], c["line"]))

    matrix = texts.get("validation-matrix.md", "")
    for vid, body in P.blocks(matrix, "V"):
        covers = set(P.ANY_ID.findall(P.field(body, "Covers") or ""))
        if vid in needed or covers & (set(route_ids) | finding_ids):
            selected.append(block(vid, "validation-matrix.md", body))
            needed.add(vid)

    # All protected areas are small and safety-relevant, including those a route forgot to cite.
    for match in P.PROT_DEF.finditer(texts.get("project-context.md", "")):
        selected.append((match.group(1), "project-context.md", match.group(0).strip()))
    provided = {sid for sid, _, _ in selected}
    missing = {i for i in needed if i.startswith(("C-", "V-", "P-"))} - provided
    if missing:
        raise ValueError("undefined context IDs: " + ", ".join(sorted(missing)))

    if compact:
        intro = "# Task context (excerpt; check freshness; read AGENTS.md + agent.md first)\n"
    else:
        intro = (
            "# Selected task context\n\n"
            "Read applicable AGENTS.md and agent.md first; resume work also reads the active "
            "sessions/<branch-slug>__<actor-slug>.md file.\n"
            "This is an excerpt, not a new source of truth. Check freshness before relying on claims.\n"
            "Other routes, increments, contracts, and uninspected source are not included.\n"
            "Follow referenced IDs outside this excerpt in their canonical files when needed.\n"
        )
    sessions = ""
    if include_sessions:
        state = P.session_context(texts, session_branch, session_actor)
        if state:
            sessions = "\n## Session state\n\n" + state + "\n"
    return intro + sessions + "".join(f"\n<!-- {name} -->\n{body}\n" for _, name, body in selected)


DECL_MODS = (r"(?:(?:public|private|protected|internal|static|override|virtual|abstract|"
             r"sealed|async|readonly|const|partial|extern|unsafe|new)\s+)+")
MAX_SYMBOL_FILE_BYTES = 512 * 1024


def search_symbols(root, symbols, max_hits=40):
    """Declarations first, then references: `path:line: text` for each C# symbol."""
    root = Path(root).resolve()
    wanted = [s.strip() for s in symbols if s and s.strip()]
    if not wanted:
        raise ValueError("no symbol given")
    base = root / "Assets" if (root / "Assets").is_dir() else root
    word = {s: re.compile(r"\b" + re.escape(s) + r"\b") for s in wanted}
    decl_type = {s: re.compile(r"\b(?:class|struct|interface|enum|record)\s+"
                               + re.escape(s) + r"\b") for s in wanted}
    decl_member = {s: re.compile(r"^\s*(?:\[[^\]]*\]\s*)*" + DECL_MODS
                                 + r"[\w<>\[\]?,.\s]*?\b" + re.escape(s)
                                 + r"\b\s*(?:\(|;|=|\{)") for s in wanted}
    hits = {s: ([], []) for s in wanted}
    for cur, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for fname in sorted(files):
            if not fname.endswith(".cs"):
                continue
            path = Path(cur) / fname
            try:
                if path.stat().st_size > MAX_SYMBOL_FILE_BYTES:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            rel = path.relative_to(root).as_posix()
            for number, line in enumerate(text.splitlines(), 1):
                stripped = line.strip()
                if not stripped or stripped.startswith("//"):
                    continue
                for s in wanted:
                    if s not in line or not word[s].search(line):
                        continue
                    entry = f"{rel}:{number}: {stripped[:140]}"
                    if decl_type[s].search(line) or decl_member[s].search(line):
                        hits[s][0].append(entry)
                    else:
                        hits[s][1].append(entry)
    out = []
    for s in wanted:
        decls, refs = hits[s]
        out.append(f"# Symbol {s}: {len(decls)} declaration(s), {len(refs)} reference(s)")
        combined = [("D " + e) for e in decls] + [("R " + e) for e in refs]
        out += combined[:max_hits]
        if len(combined) > max_hits:
            out.append(f"... +{len(combined) - max_hits} more (narrow the symbol or raise --max-hits)")
    return "\n".join(out) + "\n"


def build_output(root, pack="docs/ai-workflow", routes=None, file=None, methods=None,
                 include_sessions=True, branch=None, actor=None, filter_term=None,
                 public_only=False, compact=False, symbols=None, max_hits=40):
    """Shared by the CLI and the MCP server; returns the bounded-context text."""
    root = Path(root).resolve()
    pack_path = (root / pack).resolve() if not Path(pack).is_absolute() else Path(pack).resolve()
    try:
        pack_path.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"pack directory must be inside the repository: {pack}") from exc
    texts = P.read_pack(root, pack_path)
    routes = [routes] if isinstance(routes, str) else list(routes or [])
    methods = [methods] if isinstance(methods, str) else list(methods or [])
    files = [file] if isinstance(file, str) else list(file or [])
    symbols = [symbols] if isinstance(symbols, str) else list(symbols or [])
    branch = branch or P.current_branch(root)
    actor = actor or P.current_actor(root)
    parts = []
    if routes or (not files and not symbols):
        parts.append(select(texts, routes, session_branch=branch, session_actor=actor,
                            include_sessions=include_sessions, compact=compact))
    sessions_pending = include_sessions and not routes
    for name in files:
        file_text = file_context(root, name, methods, filter_term, public_only, compact)
        if sessions_pending:
            state = P.session_context(texts, branch, actor)
            if state:
                file_text = "## Session state\n\n" + state + "\n\n" + file_text
            sessions_pending = False
        parts.append(file_text)
    if symbols:
        parts.append(search_symbols(root, symbols, max_hits))
    return "\n\n".join(p.strip("\n") for p in parts if p).lstrip("\n") + "\n"


SECTION_HEAD = re.compile(
    r"^(?:<!-- .+? -->|# C# skeleton: .+|# Full method context: .+|"
    r"\[(?:Scene|Prefab|Asset): .+?\]|## Session state|# Selected task context|"
    r"# Task context|# Symbol .+?:)", re.M)


def section_breakdown(output, top=6):
    """Largest sections of an oversized output: [(label, chars)]."""
    marks = [(m.start(), m.group(0)[:60]) for m in SECTION_HEAD.finditer(output)]
    sizes = []
    for i, (start, label) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(output)
        sizes.append((label, end - start))
    return sorted(sizes, key=lambda item: -item[1])[:top]


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root")
    ap.add_argument("--pack", default="docs/ai-workflow")
    ap.add_argument("--route", action="append", default=[])
    ap.add_argument("--file", action="append", default=[],
                    help=".cs skeleton, .unity/.prefab hierarchy, or .asset summary (repeatable)")
    ap.add_argument("--method", action="append", default=[],
                    help="with --file .cs: print these method bodies instead of the skeleton")
    ap.add_argument("--skeleton", action="store_true",
                    help="explicitly request skeleton mode (the default for .cs)")
    ap.add_argument("--filter", dest="filter_term",
                    help="with .unity/.prefab: keep matching GameObjects (name/tag/script) and ancestors")
    ap.add_argument("--symbol", action="append", default=[],
                    help="find declarations and references of a C# symbol (repeatable)")
    ap.add_argument("--max-hits", type=int, default=40)
    ap.add_argument("--public-only", action="store_true",
                    help="C# skeleton: omit non-serialized private members")
    ap.add_argument("--compact", action="store_true",
                    help="one-line banner and merged using directives")
    ap.add_argument("--stats", action="store_true", help="print size/token estimate to stderr")
    ap.add_argument("--no-sessions", action="store_true", help="omit session state")
    ap.add_argument("--branch", help="override branch detection for session selection")
    ap.add_argument("--actor", help="override actor detection for session selection")
    ap.add_argument("--max-chars", type=int, default=16000)
    args = ap.parse_args(argv[1:])
    if args.max_chars < 1:
        ap.error("--max-chars must be positive")
    if args.max_hits < 1:
        ap.error("--max-hits must be positive")
    if args.method and not args.file:
        ap.error("--method requires --file")
    if args.skeleton and not args.file:
        ap.error("--skeleton requires --file")
    if args.skeleton and any(Path(f).suffix != ".cs" for f in args.file):
        ap.error("--skeleton only applies to .cs files")
    if args.filter_term and not args.file:
        ap.error("--filter requires --file")
    root = Path(args.root).resolve()
    try:
        output = build_output(root, args.pack, args.route, args.file, args.method,
                              not args.no_sessions, args.branch, args.actor,
                              args.filter_term, args.public_only, args.compact,
                              args.symbol, args.max_hits)
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    estimate = len(output) // 4
    if len(output) > args.max_chars:
        print(f"Context needs {len(output)} characters (~{estimate} tokens); limit is "
              f"{args.max_chars}. Select fewer routes, read their canonical blocks directly, "
              "or raise --max-chars. Nothing was truncated.", file=sys.stderr)
        for label, size in section_breakdown(output):
            print(f"  {size:>7} chars  {label}", file=sys.stderr)
        return 2
    print(output, end="")
    if args.stats:
        print(f"context: {len(output)} characters (~{estimate} tokens, chars/4 heuristic)",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
