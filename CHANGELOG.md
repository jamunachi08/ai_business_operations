# Changelog

## 1.0.0 — 2026-12-21
First release.
- Seven AI endpoints: briefing, co-movement, deal summary, rule builder, pattern inspector, natural-language questions, streaming chat
- Risk middleware: AI Risk Limit (7 limit types) on Save / Submit / Workflow Transition with override role and AI Risk Event audit trail
- AI Business Rules on any DocType, generated from plain language, validated, with portable Workflow expressions
- Desk right sidebar (Overview, Risk, Insights, Ask), keyboard accessible, RTL aware
- AI Dashboard with attribution, draggable cards, co-movement chart, CSV and print export
- AI Rule Builder page with drag-to-reorder conditions and record testing
- AI Pipeline Board: drag Opportunities between Sales Stages
- Multi-tab sync over BroadcastChannel
- Provider-agnostic client (OpenAI-compatible incl. Gemini and Ollama, Anthropic, Azure OpenAI); rate limits, daily token budget, cache, request log
- Arabic translations; Arabic model output option
