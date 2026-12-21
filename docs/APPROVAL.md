# Approval packages

Level 1 is strictly read-only. Sentinel diagnoses and reports; it proposes no remediation and performs no write, execute or delete operation on any system. Therefore no action in Level 1 requires human approval, and no approval package is generated.

For Level 2, the design is:
1. The Level 1 Diagnosis Report (root cause, confidence, cited evidence, missing evidence) is passed to a remediation-proposal step.
2. Each proposed action is packaged with: the evidence behind it, expected effect, risk, and a rollback step.
3. A human reviewer approves or rejects each package. Nothing executes without explicit approval.
4. Any write capability lives in a separate approval-gated component. The Level 1 read-only boundary (`sentinel/store.py`) is unchanged.
