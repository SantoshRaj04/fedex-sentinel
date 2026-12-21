# Usage declaration

This declaration lists the tools used to build this project.

| Tool | Used for |
|---|---|
| Claude (Anthropic) | Architecture design, initial code skeleton (store, security, detector, investigator, verifier, tests), prompts for the coding agent, review of results, documentation drafts |
| Google Antigravity | Code changes made by the agent: LangGraph wiring, Gemini layer, Streamlit dashboard, README, harder and held-out scenarios, evaluation script, investigator generalisation fixes |
| Gemini API (google-genai) | Optional LLM layer for hypothesis ranking and summaries. Live Gemini runs were completed and recorded with mode `llm` in `config/run_config.json`. The benchmark metrics reported in `README.md` and `DESIGN.md` are from deterministic evaluation mode; the live Gemini runs are separate demonstrations. |
| ChatGPT (OpenAI) | Project planning, step-by-step debugging guidance, interpreting test/evaluation output, reviewing dashboard/demo results, and documentation/presentation preparation |

**Human contribution:** project direction and scope, scenario design decisions, review of agent diffs, running all tests and evaluations, deciding what to report honestly (including failures), and the final write-up.

**Data:** all data is synthetic, produced by `sentinel/simulator.py`. No real FedEx or personal data was used. API keys are read from a gitignored `.env` file and are not committed.

**Reasoning traces:** the structured output (brief, diagnosis and tool-call trace) for every scenario is in `traces/`.
