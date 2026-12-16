---
title: CLI
description: Command-line reference for validating registries, building evidence, and running NosoGraph pipelines locally.
---

# CLI

Canonical command: `nosograph` (legacy alias `med-research`).

```text
nosograph --help
```

Task-oriented groups:

| Task | Examples |
|------|----------|
| Explore / list | `diseases`, `modules` |
| Validate | `disease validate`, `disease validate-batch`, `disease coverage`, `disease corpus-status` |
| Compare | `compare run` (preview by default; `--save` persists), `compare show`, `compare history` |
| Workspace | `workspace`, `workspace-migrate` |
| Sources / data | `biomed init`, `biomed import`, `biomed snapshots`, `biomed sync`, `biomed phenopacket`, `biomed migrate`, `biomed compare`, `biomed analytics`, `live` |
| Analyze | module commands (`kg`, `repurpose`, `screening`, `network`, `admet`, `crispr`, `structure-3d`, …) and `run-all` |
| Demo / operations | `demo build`, `demo serve`, `cache`, `test` |
| Web | `serve` |

Use `nosograph <command> --help` for flags. Compatibility notes stay below the primary flow: Python import remains `med_research`.
