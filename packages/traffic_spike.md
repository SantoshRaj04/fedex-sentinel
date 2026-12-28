# Approval Package: Investigation only for 'ingestion' (no change proposed)

- **Package ID:** `pkg-ab52aa0c429e`
- **Status:** `investigation_only`
- **Failure Domain:** `api_rate_limit_dependency`
- **Root Cause Type:** `unknown`
- **Action Type:** `investigate_only`
- **Target Service:** `ingestion`
- **Confidence:** 25%
- **Allowed Decisions:** `approve`, `reject`, `send_back`

## Incident Summary

Anomaly at 'ingestion' but no supported root cause found.

## Proposed Steps

1. Inspect additional logs and metrics around 'ingestion' before and after t=90.
2. Collect distributed traces covering inbound and outbound calls for affected services.
3. Review recent operational events and deployments outside the default lookback window.
4. Gather the missing evidence items listed below and re-run diagnosis.

## Evidence IDs

- `log:91`
- `log:97`
- `log:99`
- `metric:1351`
- `metric:1423`
- `metric:1369`
- `metric:1387`
- `metric:1405`

## Risks

- Applying an unverified remediation with insufficient confidence may cause unrelated regressions or mask the true cause.

## Expected Impact

No platform change is proposed; completing these checks improves confidence before any remediation is considered.

## Validation Plan

- **Observation Window:** 15 minutes
- **Metrics to Watch:** `error_rate`, `latency_ms`, `requests_per_sec`
- **Baseline Values (pre-onset median):**
  - `error_rate`: `0.498`
  - `latency_ms`: `89.423`
  - `requests_per_sec`: `1005.43`
- **Success Criteria:**
  - error_rate on 'ingestion' stays within 10% of pre-onset baseline median (0.498) for 15 consecutive minutes.
  - latency_ms on 'ingestion' stays within 10% of pre-onset baseline median (89.423) for 15 consecutive minutes.
  - requests_per_sec on 'ingestion' stays within 10% of pre-onset baseline median (1005.43) for 15 consecutive minutes.

## Rollback Plan

- No change proposed; no rollback required.

## What We Do Not Know

- No correlated change or recognisable error signature.
