# Approval Package: Raise resource limits or scale capacity on 'warehouse'

- **Package ID:** `pkg-97aafc63c1a5`
- **Status:** `awaiting_human_approval`
- **Failure Domain:** `cloud_service`
- **Root Cause Type:** `resource_exhaustion`
- **Action Type:** `scale_or_raise_limit`
- **Target Service:** `warehouse`
- **Confidence:** 58%
- **Allowed Decisions:** `approve`, `reject`, `send_back`

## Incident Summary

Resource exhaustion at 'warehouse' (no behavioural change found) degraded 'warehouse' and propagated downstream.

## Proposed Steps

1. Confirm saturation on 'warehouse' using container/host memory, CPU, and storage telemetry.
2. Propose raising the constrained resource limit or horizontally scaling 'warehouse' capacity.
3. Submit capacity adjustment for human approval and roll out progressively.
4. Monitor resource utilization and validation metrics for 15 minutes.

## Evidence IDs

- `log:94`
- `log:97`
- `log:99`
- `metric:907`
- `metric:919`

## Risks

- Increasing limits or replica count raises infrastructure cost and can mask an underlying leak or runaway job.
- Rolling restarts while applying new limits may briefly interrupt in-flight requests.

## Expected Impact

Adds headroom on 'warehouse' to stabilize restarts and latency while deeper capacity/leak analysis completes.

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

- Revert resource limits and replica count on 'warehouse' to previous baseline settings if telemetry shows excess unused headroom or instability.

## What We Do Not Know

- No container/host memory or CPU telemetry available to confirm resource saturation.
