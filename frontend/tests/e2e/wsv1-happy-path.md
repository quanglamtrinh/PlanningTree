# E2E Coverage (WS-03)

1. `happy-path.spec.ts`
   - Create project -> create node -> plan-gates -> run gate -> rollback.
2. `scope-shift-replan.spec.ts`
   - Scope shift conflict -> impacted node needs replan -> panel action replan -> resolved.
3. `rollback-cleanup.spec.ts`
   - Conflict pending -> rollback -> reconfirmation/deferred cleanup visible in UI.
4. `error-states.spec.ts`
   - 400 needs_replan banner.
   - Loading indicator visible during delayed run and hidden after completion.
