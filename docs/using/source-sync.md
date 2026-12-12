---
description: The experimental nine-stage source sync lifecycle over the registered biomedical sources.
---

# Source sync

EXPERIMENTAL. Nine-stage lifecycle over the registered sources: Open Targets from its bulk/live interface, and HPOA, MONDO, OpenFDA, ChEMBL and PubChem from operator-supplied local artifacts (there is no download automation for those).

```bash
nosograph biomed sync open_targets --dry-run
nosograph biomed sync openfda --dry-run
```

`nosograph biomed sync --help` lists the currently registered source identifiers. Lifecycle: [source-sync-lifecycle.md](../architecture/source-sync-lifecycle.md).
