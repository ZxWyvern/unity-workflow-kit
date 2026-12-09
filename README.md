# Unity Workflow Agent Generator

Give your coding agent a small, project-specific guide to your Unity project. It records where a task starts, which files own the behavior, what must stay intact, and how to check the result.

[![Unity projects](https://img.shields.io/badge/Unity-181B23?style=for-the-badge&logo=unity&logoColor=FFFFFF)](https://unity.com/)
[![Python 3.9+ helpers](https://img.shields.io/badge/Python_3.9%2B-181B23?style=for-the-badge&logo=python&logoColor=FFD43B)](https://www.python.org/)
[![Markdown workflow documents](https://img.shields.io/badge/Markdown-181B23?style=for-the-badge&logo=markdown&logoColor=FFFFFF)](https://daringfireball.net/projects/markdown/)
[![Git change tracking](https://img.shields.io/badge/Git-181B23?style=for-the-badge&logo=git&logoColor=F05032)](https://git-scm.com/)
[![GitHub Actions CI](https://img.shields.io/badge/GitHub_Actions-181B23?style=for-the-badge&logo=githubactions&logoColor=58A6FF)](https://github.com/features/actions)

[Bahasa Indonesia](README.id.md) · [Usage guide](docs/USAGE.md) · [Contributing](CONTRIBUTING.md)

**v2.0.0.** Automatic project discovery & bootstrap (`uwk.py`), token-lean scene/UI/SO/C# inspection (`context.py`), `.slnx`/package-aware grounding, and an 8-tool MCP server. Python 3.9+ stdlib only. Not affiliated with Unity Technologies.

## Start with one prompt

1. Download the repository ZIP and extract it into your Unity project as `_ai-generator/`, outside `Assets/`. You can also use a sibling folder and adjust the path below.
2. Open your Unity project in a coding agent that can read local files.
3. Paste:

```text
Read _ai-generator/ENTRYPOINT.md and set up the workflow for this Unity project.
```

The agent discovers the project, creates a Compact pack, or refreshes the existing pack. It follows your existing architecture. Review the generated diff and commit the pack plus the marked `AGENTS.md` section.

Python 3.9+ runs the local helpers, using only the standard library. If Python is unavailable, the agent follows the documented manual procedure and reports that the validator was not run. Add `_ai-generator/` to your project's `.gitignore` if you do not want to commit the kit.

**Chat with uploads only:** attach a project export and the [lite bundle](dist/Unity_Workflow_Agent_Generator_lite.md) (instructions/contracts only, ~80% smaller) or the [full bundle](dist/Unity_Workflow_Agent_Generator_bundle.md) (includes all tool source). Directory mode is recommended for agents with filesystem access.

## What keeps context small

- Load a short entrypoint and three required references; other modules load when relevant.
- Start with a focused inspection: up to 2 subsystems, 1 end-to-end path, 3 findings, 3 routes, and 1 next increment. Expand when a real dependency requires it.
- Keep root startup instructions near 20 lines and the portable agent near 80 lines.
- Use `context.py` to select a route with its evidence dependencies, checks, and protected areas. It reads local pack files without sending the entire pack to the model.
- Inspect C# as a skeleton (signatures, serialized/public fields, XML docs) and `.unity`/`.prefab` as a compact hierarchy; request one method body only when needed.
- Keep session state per branch and actor in `sessions/<branch-slug>__<actor-slug>.md`, so parallel developers and agents do not overwrite one shared handoff.
- Refresh changed claims and dependent checks. Leave unaffected content alone.

These are context controls, not a guaranteed token saving. Actual cost depends on the agent, task, and project. Budgets never justify skipping applicable instructions or required verification.

## What gets generated

```text
AGENTS.md                       marked startup section; existing rules preserved
```

The default pack is:

```text
docs/ai-workflow/
  agent.md                      operating loop, task routes, next increment
  project-context.md            claims, protected areas, findings, coverage
  validation-matrix.md          checks and their outcomes
  sessions/                     one handoff per branch and actor
  index.json                    generated navigation (do not hand-edit)
  tools/                        small Python helpers, including MCP/compile
```

Standard adds a README and separate workflow file when needed. Extended adds relevant specialist contracts. A focused task in a large repository can still use Compact.

Generation writes workflow documentation and helpers. Gameplay implementation requires a separate request. Source existence, scene wiring, and runtime verification remain separate claims.

## Daily use

```text
Read AGENTS.md and docs/ai-workflow/agent.md. Implement: <your task>.
Load only the relevant route and dependencies. Report checks run and not run.
```

The agent can run the unified `uwk.py` CLI locally:

```bash
python docs/ai-workflow/tools/uwk.py scan .
python docs/ai-workflow/tools/uwk.py context . --route R-001 --compact
python docs/ai-workflow/tools/uwk.py context . --file Assets/Scripts/Game/Health.cs --public-only
python docs/ai-workflow/tools/uwk.py context . --file Assets/Scenes/Dev.unity --filter Player
python docs/ai-workflow/tools/uwk.py context . --symbol TakeDamage
python docs/ai-workflow/tools/uwk.py check . --compile
```

Route IDs come from your generated pack. Repeat `--route` for a task spanning routes. The default output ceiling is 16,000 characters; oversized output fails explicitly instead of silently dropping evidence. Read the canonical blocks or raise `--max-chars` when needed.

## Large projects and teams

Give the agent a focus, such as:

```text
Focus: inventory save/load. Unity root: games/client.
```

It searches paths first, inspects that subsystem and its direct dependencies, and records everything else as not inspected. Generated caches and vendor dumps stay out of broad scans. Several Unity roots require an explicit or task-supported selection.

Optional controls:

| Setting | Use |
|---|---|
| `budget = lean` | Default focused investigation |
| `budget = balanced` | Broader system coverage |
| `budget = deep` | More verification of selected paths; widen coverage explicitly |
| `architecture_policy = toward: <target>` | Apply an explicit target to new/touched code |

For parallel work, each developer or agent owns `sessions/<branch-slug>__<actor-slug>.md`. Install the versioned Git hooks once per clone to refresh the generated bundle/index, validate before commit, and configure `merge=ours` for generated files:

```bash
python _ai-generator/tools/install_hooks.py .
```

After a merge or significant change:

```text
Read _ai-generator/ENTRYPOINT.md and refresh the existing workflow pack.
```

For team CI:

```bash
python docs/ai-workflow/tools/validate_pack.py . docs/ai-workflow
python docs/ai-workflow/tools/verify_compile.py . --project MyGame.sln
```

The pack validator checks structure, `.meta`/GUID integrity, sessions, and documented paths; `verify_compile` adds a filtered `dotnet build` signal. Neither proves gameplay correctness. Git-based refresh includes untracked, nonignored files and changed-type references; dirty snapshots and environment changes still need explicit review. MCP-capable hosts can expose the same tools through `tools/mcp_server.py`.

## Develop this kit

```bash
python tests/run_tests.py
python tools/bundle.py
```

CI is configured for Python 3.9 and 3.12 on Linux and Windows, and checks bundle freshness. See [CHANGELOG.md](CHANGELOG.md) for migration notes and [MIT license](LICENSE).
