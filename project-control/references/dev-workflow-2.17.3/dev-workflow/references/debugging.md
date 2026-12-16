# Reproduce, diagnose and repair

Collect the failing behavior or criterion, code revision, logs, recent changes and prior attempts. Search relevant incident records and verify their versions before reusing conclusions.

1. Build the smallest reproduction. Distinguish product defects, test problems and environment failures. Confirm the same symptom.
2. Read implementation and callers. List testable hypotheses with supporting and contrary evidence. Vary one key factor at a time.
3. Fix the root cause and repeat the original scenario. Add behavioral coverage that fails on the old implementation where useful. Check boundaries and adjacent paths.
4. Remove temporary diagnostics. Review final changes and outcomes. Stop repeating unchanged attempts without new evidence. Record eliminated hypotheses and the smallest next step.
5. Mark open issues unresolved and hypotheses candidate. Use validated only with before-and-after evidence. Do not generalize beyond tested scope.

This integrated guide draws on public methods from [Matt Pocock skills](https://github.com/mattpocock/skills) and [Superpowers](https://github.com/obra/superpowers). It does not imply either original debugging skill is installed.
