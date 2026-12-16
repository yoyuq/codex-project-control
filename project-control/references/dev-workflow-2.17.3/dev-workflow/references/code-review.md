# Review requirements and code

Read the original objective, criteria, scope, baseline, final diff and actual test evidence. Assess requirements coverage separately from concrete defects and maintenance risks.

Check interfaces, boundaries, errors, consistency, permissions, resource lifetimes and whether tests expose suspected issues. Verify findings and include location, trigger, impact and evidence. Distinguish preference from defect.

Where authorized and available, provide an independent reviewer with the same baseline, specification and evidence. Otherwise identify self-review honestly. A role prompt does not create independence.

Rerun affected checks after fixes. Record unresolved items and reasons. Never drop criteria or weaken assertions. Map results to original requirements.

## Upstream controller optimization

Create the review workspace from the reviewed commit. Run pinned checks first and record command, directory, exit code, duration and log hash. Stop on failure. Review coverage and probe gaps and prior blockers independently. Reuse unchanged passing checks. Distinguish controller checks from reviewer probes and disclose unavailable tools.

Provide brief.json up to 24 KiB. Include the full focused diff when the combined size is at most 48 KiB. Preserve larger inputs intact on disk. context.json retains commands, history and evidence paths. First reviews use full task diffs. For repairs use focus.patch between submissions only when task, contract version, plan revision and launch baseline match. Retain changes.patch. Reproduce blockers and examine changed code and affected callers. Expand for missing history, wider scope or new risks. Empty deltas cannot close findings.

For small repairs send full context.json instead of a brief if within 24 KiB. Include both diffs when the combined size is at most 64 KiB. Expand larger cases on demand.

Final review covers the entire branch and cross-module behavior. Recheck hashes of briefs, diffs and logs after model execution. Verify source and HEAD remain unchanged. Record total, pinned check and model times separately. Preserve model settings, timeouts, acceptance and per-commit approval.
