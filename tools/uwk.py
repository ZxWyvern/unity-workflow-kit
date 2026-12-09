#!/usr/bin/env python3
"""Unified CLI for unity-workflow-kit (v2.0.0).

Usage:
    python uwk.py scan    [ROOT] [--focus TEXT] [--json]
    python uwk.py init    [ROOT] [--pack DIR] [--focus TEXT] [--profile compact|standard]
                          [--force] [--dry-run] [--install-hooks]
    python uwk.py context [ROOT] [--pack DIR] [--route R-###] [--file PATH] [--method M]
                          [--filter TERM] [--symbol NAME] [--compact] [--public-only]
                          [--no-sessions] [--max-chars N] [--stats]
    python uwk.py refresh [ROOT] [--pack DIR] [--since REV | --changed P ...] [--vcs MODE]
                          [--trigger TOKEN] [--no-references] [--update-index] [--json]
    python uwk.py check   [ROOT] [--pack DIR] [--compile] [--project PATH]
                          [--fix-index] [--verbose] [--json]
    python uwk.py compile [ROOT] [--project PATH] [--timeout N] [--json]
    python uwk.py handoff [ROOT] [--pack DIR] [--actor A] [--branch B] [--content-file F]
"""
import argparse
import json
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS_DIR))
import context as ctx_tool  # noqa: E402
import packlib as P  # noqa: E402
import scan_unity  # noqa: E402
import suspects  # noqa: E402
import validate_pack  # noqa: E402
import verify_compile  # noqa: E402


def _cmd_init(rest):
    ap = argparse.ArgumentParser(prog="uwk.py init")
    ap.add_argument("root", nargs="?", default=".")
    ap.add_argument("--pack", default="docs/ai-workflow")
    ap.add_argument("--focus")
    ap.add_argument("--profile", choices=("compact", "standard"), default="compact")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--install-hooks", action="store_true")
    ap.add_argument("--actor")
    ap.add_argument("--branch")
    args = ap.parse_args(rest)
    try:
        result = scan_unity.bootstrap_pack(
            args.root, args.pack, args.focus, args.profile,
            args.force, args.dry_run, args.actor, args.branch)
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    if args.dry_run:
        return 0
    val_code = validate_pack.main(["validate_pack.py", args.root, args.pack])
    if val_code != 0:
        return val_code
    if args.install_hooks:
        root = Path(args.root).resolve()
        if (root / ".git").exists():
            try:
                import install_hooks
            except ImportError:
                print("uwk init: install_hooks.py not present in this directory; skipped hooks",
                      file=sys.stderr)
            else:
                install_hooks.main(["install_hooks.py", str(root), "--pack", args.pack])
    return 0


def _cmd_refresh(rest):
    ap = argparse.ArgumentParser(prog="uwk.py refresh")
    ap.add_argument("root", nargs="?", default=".")
    ap.add_argument("--pack", default="docs/ai-workflow")
    ap.add_argument("--since")
    ap.add_argument("--changed", nargs="+")
    ap.add_argument("--vcs", choices=("auto", "git", "plastic"), default="auto")
    ap.add_argument("--trigger", action="append", default=[])
    ap.add_argument("--no-references", action="store_true")
    ap.add_argument("--update-index", action="store_true",
                    help="refresh index.json documents and snapshot after computing suspects")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(rest)

    cmd = ["suspects.py", args.root, "--pack", args.pack, "--vcs", args.vcs]
    if args.changed:
        cmd += ["--changed"] + list(args.changed)
    elif args.since:
        cmd += ["--since", args.since]
    else:
        cmd += ["--since-index"]
    for tok in args.trigger:
        cmd += ["--trigger", tok]
    if args.no_references:
        cmd.append("--no-references")
    if args.json:
        cmd.append("--json")
    code = suspects.main(cmd)
    if code == 0 and args.update_index:
        root = Path(args.root).resolve()
        pack = (root / args.pack).resolve() if not Path(args.pack).is_absolute() else Path(args.pack).resolve()
        try:
            idx_path, changed = P.refresh_index(root, pack, update_snapshot=True)
            if not args.json:
                rel = idx_path.relative_to(root).as_posix()
                print(f"{rel} {'updated' if changed else 'already current'}")
        except (ValueError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
    return code


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    sub, rest = argv[1], argv[2:]
    if sub == "scan":
        return scan_unity.main(["scan_unity.py"] + rest)
    if sub == "init":
        return _cmd_init(rest)
    if sub == "context":
        if not rest or rest[0].startswith("-"):
            rest = ["."] + rest
        return ctx_tool.main(["context.py"] + rest)
    if sub == "refresh":
        return _cmd_refresh(rest)
    if sub == "check":
        if not rest or rest[0].startswith("-"):
            rest = ["."] + rest
        return validate_pack.main(["validate_pack.py"] + rest)
    if sub == "compile":
        if not rest or rest[0].startswith("-"):
            rest = ["."] + rest
        return verify_compile.main(["verify_compile.py"] + rest)
    if sub == "handoff":
        return P.main(["packlib.py", "save-handoff"] + rest)
    print(f"unknown subcommand: {sub}\nRun `uwk.py --help` for usage.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
