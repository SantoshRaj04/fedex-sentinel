# Approval Package: Restore 'schema.emit.shipment_weight_field' on 'ingestion' to 'shipment_weight_kg'

- **Package ID:** `pkg-9ae0ecdad4e4`
- **Status:** `awaiting_human_approval`
- **Failure Domain:** `schema_change`
- **Root Cause Type:** `config_change`
- **Action Type:** `restore_config`
- **Target Service:** `ingestion`
- **Confidence:** 94%
- **Allowed Decisions:** `approve`, `reject`, `send_back`

## Incident Summary

Config Change on 'ingestion' broke 'transform' and propagated downstream.

## Proposed Steps

1. Confirm the active value of 'schema.emit.shipment_weight_field' on 'ingestion' is currently 'weight_lbs' (evidence: config:2).
2. Prepare a configuration change restoring 'schema.emit.shipment_weight_field' from 'weight_lbs' back to previous value 'shipment_weight_kg'.
3. Apply gradually after human approval and verify 'ingestion' reloads cleanly.
4. Monitor validation metrics for 15 minutes post-change.

## Evidence IDs

- `config:2`
- `log:93`
- `log:97`
- `log:99`
- `metric:905`
- `metric:929`
- `metric:917`

## Risks

- Restoring 'schema.emit.shipment_weight_field' to 'shipment_weight_kg' may undo intentional tuning or raise resource consumption.
- Cached configuration values may persist briefly until all instances refresh.

## Expected Impact

Reverts 'schema.emit.shipment_weight_field' on 'ingestion' to its pre-incident setting ('shipment_weight_kg'), resolving the correlated failure.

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

- Set 'schema.emit.shipment_weight_field' on 'ingestion' back to 'weight_lbs' if restoring 'shipment_weight_kg' introduces unexpected regressions.

## What We Do Not Know

- No explicit evidence gaps recorded.
