# Approval Package: Revert commit c3d4e5f on 'queue'

- **Package ID:** `pkg-28c8618fe8bc`
- **Status:** `awaiting_human_approval`
- **Failure Domain:** `schema_change`
- **Root Cause Type:** `code_change`
- **Action Type:** `revert_commit`
- **Target Service:** `queue`
- **Confidence:** 89%
- **Allowed Decisions:** `approve`, `reject`, `send_back`

## Incident Summary

Code Change on 'queue' broke 'warehouse' and propagated downstream.

## Proposed Steps

1. Review commit c3d4e5f diff and dependent callers on 'queue' (evidence: commit:c3d4e5f).
2. Prepare a revert or targeted fix for commit c3d4e5f via standard peer-reviewed change control.
3. Validate the revert in a non-production environment before deploying to 'queue' after human approval.
4. Monitor validation metrics for 15 minutes post-rollout.

## Evidence IDs

- `commit:c3d4e5f`
- `log:94`
- `log:97`
- `log:99`
- `metric:907`
- `metric:919`

## Risks

- Reverting commit c3d4e5f may also remove unrelated changes bundled in the same commit.
- Downstream consumers expecting the newer behavior may require coordinated compatibility checks.

## Expected Impact

Restores prior code behavior on 'queue' before commit c3d4e5f, stopping fault propagation downstream.

## Validation Plan

- **Observation Window:** 15 minutes
- **Metrics to Watch:** `error_rate`, `latency_ms`
- **Baseline Values (pre-onset median):**
  - `error_rate`: `0.484`
  - `latency_ms`: `119.57`
- **Success Criteria:**
  - error_rate on 'warehouse' stays within 10% of pre-onset baseline median (0.484) for 15 consecutive minutes.
  - latency_ms on 'warehouse' stays within 10% of pre-onset baseline median (119.57) for 15 consecutive minutes.

## Rollback Plan

- Re-apply commit c3d4e5f on 'queue' if the revert causes regressions or fails to restore baseline metrics.

## What We Do Not Know

- No explicit evidence gaps recorded.
