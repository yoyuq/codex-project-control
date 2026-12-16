---
name: frontend-interface-review
description: Combine Impeccable critique and audit for a comprehensive frontend review. Report P0–P3 findings in English. Review only unless changes are requested. Excludes general page development, minor adjustments and backend security audits.
---

# Frontend interface review

A comprehensive review includes both critique and audit. Use the installed Impeccable version for assessment methods and combine its results here.

## Scope

- Default to major pages and critical journeys. Do not automatically edit, repair or redesign.
- Respect specified pages, components, routes and URLs. Resolve project location from context. Ask only for material ambiguity.
- Inventory routes, journeys, shared components and design rules. Judge the actual product. An admin console has different needs from a landing page.
- Sample distinct page types, shared components, paths and states on large sites. Disclose sampling.
- Generate reports, screenshots and temporary previews as needed. Do not initialize PRODUCT.md, regenerate DESIGN.md, edit configuration or install persistent hooks for a review.
- If fixes were requested, complete review first and then address the authorized scope.

## Load Impeccable

1. Locate impeccable/SKILL.md in the installed skill roots. Common paths include ~/.agents/skills/impeccable, $CODEX_HOME/skills/impeccable and ~/.codex/skills/impeccable.
2. Read reference/critique.md and reference/audit.md. Follow platform-specific native guidance for native apps.
3. Run context once from the project using scripts/impeccable.cmd on Windows or scripts/impeccable elsewhere, resolved from the installed skill.
4. Follow the fallback instructions if launch fails. Use available context and record evidence gaps. Do not claim an Impeccable review if the dependency is missing.

## Conduct the review

Complete the independent design critique before detector results can influence it. Then audit technical quality using applicable authorization, independent review, detector and browser procedures. Disclose unavailable tools or reduced coverage. Reuse valid evidence for the same version and target.

| Dimension | What to check |
| --- | --- |
| Visual design | Layout, typography, color, spacing, alignment, hierarchy, tokens, consistency and product identity |
| Experience | Navigation, discoverability, critical tasks, cognitive load, feedback, copy and information architecture |
| States | Loading, empty, error, success, disabled, validation, long text, duplicate submissions, localization and overflow |
| Accessibility | Semantics, keyboard, focus, labels, contrast, assistive technology and reduced motion |
| Responsive interaction | Desktop, narrow and intermediate widths, touch targets, navigation changes, overflow and gestures |
| Technical quality | Loading, rendering, animation cost, performance, existing themes, completeness and design system drift |

Review source and live rendering when available. Verify key interactions. Explain limitations of URL-only or source-only review. Distinguish inference, measurements, simulated viewports, synthetic touch and physical devices. Never invent metrics or compliance. Respect brand constraints. Do not assume dark mode or localization is required. Verify detector findings, remove false positives and list unresolved hypotheses separately. Bound the review and clean up only services started for it.

## Combined report

Produce one English report at the requested location. Summarize main conclusions in chat. Merge duplicate findings and shared root causes.

1. Scope, flows, viewports, methods, independence and unverified areas.
2. Overall design, experience, technical quality, strengths and counts by severity. Keep design and technical scores separate. Mark untested and inapplicable items.
3. Confirmed findings with stable IDs such as UI-001. Order by severity, then critical paths and reach.
4. Up to five priority fixes with reasons and recommended sequence.
5. Access, account, data, environment and verification limitations.

For each item include ID, severity, location, evidence or reproduction, impact, specific fix, acceptance method and an applicable Impeccable follow-up command. Verify line numbers.

- P0: critical journey impossible or widespread unusability.
- P1: severe friction, broken core interaction or major accessibility barrier.
- P2: workaround available, localized responsive or consistency issue.
- P3: minor visual or interaction refinement.

Never invent issues or elevate aesthetic preference to P0 or P1. Offer a follow-up such as “Fix confirmed P0 and P1 findings, preserve functionality and brand, verify and update the list.” Complete the report before asking questions. Use harden, adapt, clarify, optimize, layout, typeset or polish for ordinary fixes. Consider Taste or redesign only for requested visual redesigns.
