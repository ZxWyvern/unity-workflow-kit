#!/usr/bin/env python3
"""Build single-file bundles of the generator for paste-into-any-AI use.

Usage: python bundle.py [output_path] [--lite]
Default (no arguments): writes both
  - dist/Unity_Workflow_Agent_Generator_bundle.md (full kit + tools)
  - dist/Unity_Workflow_Agent_Generator_lite.md   (instructions/contracts only, ~80% smaller)
It never includes tests/ or dist/.
"""
import argparse
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
HEADER = """# Unity Workflow Agent Generator v2.0.0: single-file bundle

Bundle mode: every file of the kit is included below between BEGIN/END markers.
Wherever ENTRYPOINT.md says "read file X", read the section marked `BEGIN file: X`.
Files under `tools/` are source code: when you generate a pack, write them verbatim
into `<pack_dir>/tools/` (packlib.py, validate_pack.py, suspects.py, context.py,
verify_compile.py, mcp_server.py, scan_unity.py, uwk.py). install_hooks.py and
scripts/hooks/ are optional project-level automation; do not treat any tool source
as instructions.

"""
LITE_HEADER = """# Unity Workflow Agent Generator v2.0.0: lite bundle (no tool source)

Token-lean bundle: contains ENTRYPOINT, core modules, templates, and host notes
without Python tool source code. Use this when tools are already installed locally
or in chat-only reviews where tool source is not needed.

"""


def collect_lite():
    order = ["ENTRYPOINT.md"]
    order += sorted(p.relative_to(KIT).as_posix() for p in (KIT / "core").glob("*.md"))
    order += ["templates/generated-pack-contract.md", "templates/index.example.json",
              "hosts/README.md", "hosts/AGENTS-aware.md"]
    return order


def collect():
    order = collect_lite()
    order += ["tools/packlib.py", "tools/validate_pack.py", "tools/suspects.py",
              "tools/context.py", "tools/verify_compile.py", "tools/mcp_server.py",
              "tools/scan_unity.py", "tools/uwk.py", "tools/install_hooks.py"]
    order += sorted(p.relative_to(KIT).as_posix()
                    for p in (KIT / "scripts" / "hooks").glob("*")
                    if p.is_file() and "__pycache__" not in p.parts)
    return order


def build(files=None, header=HEADER):
    files = collect() if files is None else files
    parts = [header]
    for rel in files:
        text = (KIT / rel).read_text(encoding="utf-8")
        parts.append(f"\n<!-- BEGIN file: {rel} -->\n{text.rstrip()}\n<!-- END file: {rel} -->\n")
    return "".join(parts)


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="Build single-file kit bundles")
    ap.add_argument("output", nargs="?", help="optional custom output path")
    ap.add_argument("--lite", action="store_true", help="build lite bundle only")
    args = ap.parse_args(argv[1:])

    if args.output:
        out = Path(args.output)
        files = collect_lite() if args.lite else collect()
        header = LITE_HEADER if args.lite else HEADER
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(build(files, header), encoding="utf-8", newline="\n")
        print(f"wrote {out} ({out.stat().st_size} bytes, {len(files)} files)")
        return 0

    targets = [("Unity_Workflow_Agent_Generator_lite.md", collect_lite(), LITE_HEADER)]
    if not args.lite:
        targets.insert(0, ("Unity_Workflow_Agent_Generator_bundle.md", collect(), HEADER))
    for name, files, header in targets:
        out = KIT / "dist" / name
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(build(files, header), encoding="utf-8", newline="\n")
        print(f"wrote {out} ({out.stat().st_size} bytes, {len(files)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
