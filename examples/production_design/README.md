# Worked production-design reference

This is an illustrative design for an original one-beat story, **Mira waits.** It demonstrates the complete design schema for the Studio production workflow. `design.json` contains the example's registry revisions and a hypothetical 48-frame timeline at 24 FPS; it is not a ready-to-render project. `source_contract_example.json` is a minimal illustrative source context for schema validation only, not a registered source or production receipt.

For actual production:

1. Prepare a unique project with `python production_studio.py prepare script PROJECT SCRIPT.txt` (or `prepare reference PROJECT VIDEO.mp4`, or `prepare hybrid PROJECT SCRIPT.txt --reference VIDEO.mp4`). Prepare and inspect actual narration and timings for script/hybrid; review source cuts for reference. Obtain the actual source and clock with `python production_studio.py source PROJECT` (use `--register-hybrid` for hybrid). Never replace the actual clock with the example's numbers.
2. Interpret every real source beat, establish the visual thesis and seven protected `art_direction` dimensions, and register each actual narrative, identity, geometry, material, function, interaction, information and continuity requirement. Use current registry revisions, measured subject envelopes, and exact native instance IDs. The source example contains only waiting on a deliberately simple authored set; it does not prescribe a generic set or pose for other stories. Reference requires observed source facts and hybrid requires an observed visual-reference requirement; maintain exact source identifiers.
3. Build the design with one entry per managed subject and its occurrences. Reuse an exact suitable revision or declare `route: construct` with a project-relative request; the construction examples provide actual specification formats. Do not assert unsupported interactions. The current engineering solver supports `root_distance` and `proxy_clearance`; complex contact remains a blocker when no supported verification path exists.
4. Use `python production_studio.py init PROJECT DESIGN.json`, then `python production_studio.py status PROJECT`. Generate pending input for each review with `template PROJECT KIND`; inspect the actual evidence and fill it before registering. The controller generates its own graph, not a generic contract copied from the test fixtures.
5. Proceed through previsualization, T12 comparative design selection (`template PROJECT design-selection`, then register the inspected comparison), engineering and mandatory construction enrollment, manufacturing and intrinsic evidence, actual integration and native preview, creative elevation and final acceptance. See [Production Workflow](../../STUDIO_PROGRESSIVE_WORKFLOW.md) for each command and [Showrunner Protocol](../../Showrunner_Protocol.md) for craft. No sample contains approved review prose, fabricated render evidence or a release receipt.

The illustrative draft can be schema-checked from the Studio root without a Blender runtime:

```sh
python -m unittest discover -s tests_documentation -v
```

Schema validation is not native production verification.
