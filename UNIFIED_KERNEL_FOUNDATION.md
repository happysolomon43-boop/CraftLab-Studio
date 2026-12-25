# Unified production kernel — internal contracts

The kernel governs the registered production workflow. Start with [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Generic structural fixtures are developer tests, not film production contracts.

## Authoritative state and contract

The project-local `unified_kernel/state.json` is an atomic, versioned state
record. A contract (`studio-unified-contract/v1`) consists of:

* `authority`: `mode` (`script`, `reference`, `hybrid`), `scope`, `rights`,
  `sources` (registered id, role, project-relative path, exact SHA-256), and
  `clock` (`fps_num`, `fps_den`, `frames`). One primary source is mandatory;
  hybrid also requires a visual reference. The actual prepared Studio source
  hash must match the actual original script or native reference. The prepared
  production metadata and reference analysis metadata are pinned; normalized
  narration is checked against the original. Hybrid verifies the linked visual
  project as well as its registered project-local copy. Reference clocks are
  reconciled with native reference metadata. Script and hybrid production clocks are reconciled with native prepared timing by the production controller. The rights string is an attestation, not legal
  verification.
* `subjects`: stable logical ids, kinds, descriptions.
* `requirements`: id, kind, description, mandatory flag, basis (`observed`,
  `stated`, `estimated`, `authored`), source ids, optional subject and half-open
  `[start,end)` frame interval. Observed/stated require registered evidence.
* `obligations`: id, requirement id, pass, typed dependency edges, explicit
  artifact inputs, evidence checks, optional maturity number. Every mandatory
  requirement needs obligations. Every pass must contain mandatory work. Every
  managed subject must have explicit mandatory M0–M7 coverage with predecessor
  edges. Dependencies of mandatory obligations are mandatory too. Subject
  parts that do not need independent management can be expressed within the
  parent subject's requirements.

Eight film passes: `understand`, `previsualize`, `engineer`, `manufacture`,
`integrate`, `realize`, `elevate`, `accept`. Subject maturity M0 belongs to
engineer, M1–M5 to manufacture, M6 to integrate, M7 to realize. Gates are derived
from current mandatory verified obligations; `advance` evaluates current registered proof tasks; it cannot arbitrarily change a gate. Generic structural test contracts cannot authorize release; production contracts require the native, elevation and final inspection gates.

Typed dependency edge: `producer` (obligation id), `kind`, `interface` (semantic
name), `check` (producer check id except for pure `constraint` ordering),
optional `expected` and numeric `tolerance`. Non-constraint edges bind the
actual producer check value or digest. An expected value, when provided, is
compared exactly (canonical JSON) or within explicit numeric tolerance. Each
consumer receipt fingerprints its producers. Edge kinds: dimension, transform,
geometry, material, content, attachment, timing, visibility, deformation,
continuity, artifact, constraint. These labels do not themselves implement
native geometry or animation verification. A shared engineering obligation can
serve multiple dependent subjects; cyclic or later-pass dependencies are
rejected. Produced input paths require an explicit producer edge; each output
path has one producer. The scheduler makes independent work ready but does not
itself schedule parallel native Blender workers.

## Evidence and transactions

`verify-task` executes a fixed structural verifier against current artifacts;
there is no interface accepting a supplied success receipt. The structural
verifiers are `nonempty_file` (existence only), `sha256_equals`, `json_equals`
(with a key path), and `json_range` (finite numeric inclusive bounds). These
verify bytes or JSON assertions, **not** geometry, artistic quality, rendered
visibility, motion or audio. Production contracts additionally require the compiled craftsmanship, integration, cinematic and final acceptance verifiers. Generic checks cannot replace those checks.

Inputs and outputs are fingerprinted and copied into a content-addressed store
(`unified_kernel/artifacts/<sha256>`). Current receipts are rechecked against
actual files, checks, producer receipts and stored snapshots. The state stores
transaction history, prior receipts, archived contract revisions, blockers and
failures. A failed check cannot promote a receipt. Generation checks and the
existing project lock prevent competing normal kernel mutations. On interrupt,
`active` remains set, so recovery and re-verification are required. Temporary
candidate files do not constitute accepted evidence. Source mutation blocks the
whole contract; changed evidence invalidates its dependents and downstream gates.
A subsequent identical byte state can legitimately satisfy an unchanged receipt.

The `amend` transaction keeps the source authority and existing mandatory
requirements fixed, records the prior contract, and invalidates the
changed obligations and their transitive consumers. It cannot remove managed
subjects or mandatory tasks. Existing unaffected receipts and snapshots are
preserved. Changes to protected scope require a newly authorized production. Generic structural checks cannot replace the mandatory construction and production evidence compilers. There is no
claim of tamper-proof state under unrestricted filesystem permissions.

## Controller access

The kernel is an internal authority. Use `production_studio.py status`, `advance`, `revise`, `verify-task`, `block`, `unblock`, `recover` as described in the [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). `init` accepts the complete production design, not a generic structural contract. Isolated generic contracts are available to tests and specialist authoring but cannot authorize film release.

## Test

```
python -m unittest discover -s tests_kernel -v
```

Native Blender and runtime interoperability are separate validation requirements; structural fixtures do not establish them.
