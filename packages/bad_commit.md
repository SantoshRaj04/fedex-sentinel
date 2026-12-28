# Approval Package: Revert commit 9c0ffee on 'transform'

- **Package ID:** `pkg-5e7017e8414d`
- **Status:** `awaiting_human_approval`
- **Failure Domain:** `schema_change`
- **Root Cause Type:** `code_change`
- **Action Type:** `revert_commit`
- **Target Service:** `transform`
- **Confidence:** 95%
- **Allowed Decisions:** `approve`, `reject`, `send_back`

## Incident Summary

Code Change on 'transform' broke 'transform' and propagated downstream.

## Proposed Steps

1. Review commit 9c0ffee diff and dependent callers on 'transform' (evidence: commit:9c0ffee).
2. Prepare a revert or targeted fix for commit 9c0ffee via standard peer-reviewed change control.
3. Validate the revert in a non-production environment before deploying to 'transform' after human approval.
4. Monitor validation metrics for 15 minutes post-rollout.

## Evidence IDs

- `commit:9c0ffee`
- `log:93`
- `log:97`
- `log:99`
- `metric:905`
- `metric:929`
- `metric:917`

## Risks

- Reverting commit 9c0ffee may also remove unrelated changes bundled in the same commit.
- Downstream consumers expecting the newer behavior may require coordinated compatibility checks.

## Expected Impact

Restores prior code behavior on 'transform' before commit 9c0ffee, stopping fault propagation downstream.

## Validation Plan

- **Observation Window:** 15 minutes
- **Metrics to Watch:** `error_rate`, `latency_ms`
- **Baseline Values (pre-onset median):**
  - `error_rate`: `0.526`
  - `latency_ms`: `150.255`
- **Success Criteria:**
  - error_rate on 'transform' stays within 10% of pre-onset baseline median (0.526) for 15 consecutive minutes.
  - latency_ms on 'transform' stays within 10% of pre-onset baseline median (150.255) for 15 consecutive minutes.

## Rollback Plan

- Re-apply commit 9c0ffee on 'transform' if the revert causes regressions or fails to restore baseline metrics.

## What We Do Not Know

- No explicit evidence gaps recorded.
