# Usage declaration

## Models and usage
- Model: gemini-3.5-flash-lite (google-genai), temperature 0.0, seed 42.
- Role: optional layer for hypothesis re-ranking and plain-English commentary. It cannot change the diagnosis, the confidence ceiling, or the package status (see LLM guard in docs/DESIGN.md).
- Benchmark results (eval_results.json, packages/, traces/) are generated in deterministic mode with the LLM disabled: 0 tokens.
- Recorded live-run totals: earlier runs 186,285 input / 1,750 output tokens (config/run_config.json before it was reset, commit 39593a0), plus 138713 input / 956 output tokens in the current config/run_config.json. These are recorded totals, not guaranteed complete.
- Read-only tool calls: about 19.7 per incident on average; per-run counts are in traces/*.json.
- External services: Google Gemini API only.

## Tools used to build this project
- Claude (Anthropic): architecture design, initial code skeleton, prompts for the coding agent, review of results, documentation drafts.
- Google Antigravity: agent-made code changes (LangGraph wiring, Gemini layer, dashboard, scenarios, evaluation, Level 2 remediation, LLM guard).

## Human contribution
Project direction and scope, scenario design decisions, review of agent diffs, running all tests and evaluations, deciding what to report honestly (including failures), and the final write-up.

## Data
All data is synthetic, produced by sentinel/simulator.py. No real FedEx or personal data was used. API keys are read from a gitignored .env file and are not committed.

## Reasoning traces
traces/ contains the structured output (brief, diagnosis, package, tool-call trace) for every scenario.
