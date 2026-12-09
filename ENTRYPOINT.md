# Unity Workflow Agent Generator v2.0.0

Create or refresh a grounded, token-lean workflow pack from real Unity project files. Deliver the pack, validate it, and report the next executable action. Generation changes documentation and copied workflow tools only; gameplay implementation is a separate request.

## Fast automatic setup (when Python 3.9+ and shell exist)

1. Run `python _ai-generator/tools/uwk.py scan .` (add `--focus <topic>` when supplied) for a grounded digest of Unity version, render pipeline, build scenes, `.asmdef` assemblies, `.slnx`/`.sln`, VCS, and protected candidates.
2. When no pack exists, bootstrap one automatically with `python _ai-generator/tools/uwk.py init .` (pass `--profile standard`, `--focus <topic>`, or `--install-hooks` when requested), then enrich routes/findings from the scanned entry scene and focus files.
3. When a pack already exists, run `python _ai-generator/tools/uwk.py refresh .` to compute suspect claims and refresh only affected facts, checks, and your own `sessions/<branch-slug>__<actor-slug>.md`.

## Start without a questionnaire

Read applicable repository instructions and preserve dirty work. Locate the Unity root (or package consumer). Use the user's focus and selected scene when supplied; otherwise use the scanned entry scene and do not invent product intent.

Defaults: `mode = auto`, `budget = lean`, `profile = compact`, `architecture_policy = conform`, output `docs/ai-workflow/`. Keep an existing pack's profile and paths during refresh. Ask only when a missing choice blocks safe, grounded work.

Read `core/01-authority-and-scope.md`, `core/04-evidence-claims-and-invalidation.md`, and `templates/generated-pack-contract.md`. Load other guidance only when the situation below applies. Do not read this kit's `tests/`, `dist/`, or `docs/` during generation. Copy tools as files; do not load their source into model context just to copy or execute them.

## Read only what the task needs

| Situation | Additional reading |
|---|---|
| Profile/budget overrides or unclear project size | `core/02-inputs-budget-and-profiles.md` |
| Investigating source/architecture | Relevant passes in `core/03-investigation-passes.md` |
| Before serialized or runtime claims | Passes B and C in `core/03-investigation-passes.md` |
| Existing instructions or conflicting document ownership | `core/05-output-architecture.md` |
| Resuming work, parallel developers/agents, or handoff format | Session rules below and `core/06-operating-loop.md` |
| Writing the generated agent's implementation procedure | `core/06-operating-loop.md` |
| Refreshing an existing pack | `core/07-refresh-policy.md` |
| Validation warnings, incomplete exports, or completion uncertainty | `core/08-validation-and-completion.md` |
| Relevant networking, narrative, editor tooling, or performance systems | Matching section of `core/09-conditional-contracts.md` |
| Requested/detected host integration | Matching `hosts/` file; verify behavior before generating native config |
| Large C#/scene/SO inspection or MCP host | `tools/context.py --file` / `--symbol`; MCP notes in `hosts/AGENTS-aware.md` |

## Lean investigation

1. Start with `uwk.py scan .` or search filenames before contents. Exclude `Library`, `Temp`, `Obj`, `Logs`, `Builds`, `.git`, `.plastic`, generated code, and vendor dumps from broad scans.
2. Start with metadata, entry candidates, and the focus path. Initially inspect at most 12 source/config/asset candidates via `context.py --file` / `--symbol`, then expand only for callers, state ownership, integration, or verification needed by the selected task. Record missing coverage instead of pretending inspection is complete.
3. Map up to 2 subsystems, 1 end-to-end path, 3 detailed findings, 3 routes, and 1 next increment (ceilings, not quotas). Record other findings as brief stubs.
4. On a large project, inspect the focus and its dependencies. For multiple Unity roots, select the root supported by the task; if ambiguous, list candidates and ask before writing a pack.
5. Write evidence once and cite IDs. Keep the generated root instruction section near 20 lines and `agent.md` near 80 lines (hard limits: 150 and 200).

## Generate, check, deliver

Use the contract's formats and canonical files. Never conflate source existence, serialized wiring, and runtime execution. Unknowns remain unknown. Follow existing architecture unless the user explicitly supplies `toward: <target>`.

Copy all 8 pack tools (`packlib.py`, `validate_pack.py`, `suspects.py`, `context.py`, `verify_compile.py`, `mcp_server.py`, `scan_unity.py`, `uwk.py`) from `tools/` into `<pack_dir>/tools/`. Run `python <pack_dir>/tools/uwk.py check <repo_root> --pack <pack_dir>` (and `compile` when `.slnx`/`.sln`/`.csproj` exists). Resolve errors and explain remaining warnings. If Python is unavailable, say validation was not executed and check the contract manually.

Teach future sessions to read applicable instructions and `agent.md`, list routes with `uwk.py context .`, then load only `--route R-###` and dependencies. Session state is sharded: `sessions/<branch-slug>__<actor-slug>.md` per branch and actor; never write a shared `session-handoff.md`. `uwk.py context . --file` prints a C# skeleton with line ranges, a condensed `.unity`/`.prefab` hierarchy (with `RectTransform` and `PrefabInstance` support; filter with `--filter`), or a `.asset` ScriptableObject summary. Never truncate required evidence or safety instructions to meet a token budget.

Finish with pack location, grounding sources, pack validation, compile/game checks run/not run, remaining limits, and one copyable next request.

In a pasted bundle, references mean sections marked `BEGIN file: ...`. Prefer `dist/Unity_Workflow_Agent_Generator_lite.md` when tools are already installed locally or tool source is not needed.
