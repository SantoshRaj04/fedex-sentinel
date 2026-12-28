# Approval Package: Restore 'db.pool.max_connections' on 'warehouse' to '50'

- **Package ID:** `pkg-3449935de50c`
- **Status:** `awaiting_human_approval`
- **Failure Domain:** `api_rate_limit_dependency`
- **Root Cause Type:** `config_change`
- **Action Type:** `restore_config`
- **Target Service:** `warehouse`
- **Confidence:** 94%
- **Allowed Decisions:** `approve`, `reject`, `send_back`

## Incident Summary

Config Change on 'warehouse' broke 'warehouse' and propagated downstream.

## Proposed Steps

1. Confirm the active value of 'db.pool.max_connections' on 'warehouse' is currently '2' (evidence: config:2).
2. Prepare a configuration change restoring 'db.pool.max_connections' from '2' back to previous value '50'.
3. Apply gradually after human approval and verify 'warehouse' reloads cleanly.
4. Monitor validation metrics for 15 minutes post-change.

## Evidence IDs

- `config:2`
- `log:94`
- `log:97`
- `log:99`
- `metric:907`
- `metric:919`

## Risks

- Restoring 'db.pool.max_connections' to '50' may undo intentional tuning or raise resource consumption.
- Cached configuration values may persist briefly until all instances refresh.

## Expected Impact

Reverts 'db.pool.max_connections' on 'warehouse' to its pre-incident setting ('50'), resolving the correlated failure.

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

- Set 'db.pool.max_connections' on 'warehouse' back to '2' if restoring '50' introduces unexpected regressions.

## What We Do Not Know

- No explicit evidence gaps recorded.
