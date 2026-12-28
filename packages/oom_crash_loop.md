# Approval Package: Raise resource limits or scale capacity on 'transform'

- **Package ID:** `pkg-a9ebddc36a6e`
- **Status:** `awaiting_human_approval`
- **Failure Domain:** `cloud_service`
- **Root Cause Type:** `resource_exhaustion`
- **Action Type:** `scale_or_raise_limit`
- **Target Service:** `transform`
- **Confidence:** 71%
- **Allowed Decisions:** `approve`, `reject`, `send_back`

## Incident Summary

Resource exhaustion at 'transform' (no behavioural change found) degraded 'transform' and propagated downstream.

## Proposed Steps

1. Confirm saturation on 'transform' using container/host memory, CPU, and storage telemetry.
2. Propose raising the constrained resource limit or horizontally scaling 'transform' capacity.
3. Submit capacity adjustment for human approval and roll out progressively.
4. Monitor resource utilization and validation metrics for 15 minutes.

## Evidence IDs

- `log:93`
- `log:97`
- `log:99`
- `metric:586`
- `metric:616`
- `metric:636`
- `metric:646`
- `metric:929`
- `metric:917`

## Risks

- Increasing limits or replica count raises infrastructure cost and can mask an underlying leak or runaway job.
- Rolling restarts while applying new limits may briefly interrupt in-flight requests.

## Expected Impact

Adds headroom on 'transform' to stabilize restarts and latency while deeper capacity/leak analysis completes.

## Validation Plan

- **Observation Window:** 15 minutes
- **Metrics to Watch:** `error_rate`, `latency_ms`
- **Baseline Values (pre-onset median):**
  - `error_rate`: `0.527`
  - `latency_ms`: `150.272`
- **Success Criteria:**
  - error_rate on 'transform' stays within 10% of pre-onset baseline median (0.527) for 15 consecutive minutes.
  - latency_ms on 'transform' stays within 10% of pre-onset baseline median (150.272) for 15 consecutive minutes.

## Rollback Plan

- Revert resource limits and replica count on 'transform' to previous baseline settings if telemetry shows excess unused headroom or instability.

## What We Do Not Know

- No container/host memory or CPU telemetry available to confirm resource saturation.
