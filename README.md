# Sorsiri Agent Console

**Muhammed Hammad S** — Software Development Intern assignment

A modern AI-powered chat interface built around the **AG-UI** idea: the
frontend and the agent talk through a stream of typed events, share one
state object, and pause for human approval before risky actions. The
agent is a real **Pydantic AI** backend in Python; the frontend is one
dependency-free HTML file it serves.

## Run it

```bash
pip install -r backend/requirements.txt
uvicorn backend.agent:app --port 8000
# open http://localhost:8000
```

That works with **no API key**: the backend falls back to a local demo
model (a Pydantic AI `FunctionModel`), so every interface feature —
streaming, tools, shared state, approval — works offline.

To talk to a real LLM, add a key:

```bash
cp .env.example .env   # then put your key in .env
```

The live model goes through **BluesMinds**
(https://api.bluesminds.com/v1), an OpenAI-compatible gateway, wired
into Pydantic AI as an `OpenAIChatModel` with a custom `base_url`.
Configuration is environment-only (`BLUESMINDS_API_KEY`,
`BLUESMINDS_BASE`, `BLUESMINDS_MODEL`, `BLUESMINDS_FALLBACK_MODEL`);
no key is ever in code. Honest note: BluesMinds has no free models, so
the default is its cheapest healthy chat model
(`nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`), with
`nvidia/nemotron-3.5-lightning-30b-a3b` as fallback. The chain is
primary → fallback → local demo, so a provider hiccup degrades
gracefully instead of dead-ending the UI. A chat costs a tiny fraction
of a cent at these rates.

You can also just open `index.html` as a file — with no backend
reachable, the UI uses a built-in mock agent emitting the same AG-UI
events, so the demo still runs.

## What to try

| Try this | What it shows |
|---|---|
| “Plan my product launch” | **Shared state** — the plan board (right panel) fills live; tick tasks off, add your own |
| “What's left?” | The agent reads the shared state *back* — your edits included |
| “Draft an email to my team” | **Human-in-the-loop** — you approve / edit / reject before anything sends |
| “Weather in Bengaluru” / “Show signups chart” | **Generative UI** — tool results rendered as cards, not JSON dumps |
| “Make it fail” | **Error handling** — `RUN_ERROR` card with retry, your message is never lost |
| 📡 AG-UI events tab | Every event the UI consumes, live — the protocol made visible |

Also: streaming replies, stop button, regenerate, copy / feedback /
edit, chat history with search (saved in localStorage), Markdown + code
blocks with copy, file attach, voice input where the browser supports
it, keyboard shortcuts (`?`), black/white themes, text size, export
chat as Markdown, fully responsive with drawers on mobile.

## Structure

```
index.html             the frontend (HTML + CSS + JS, zero dependencies)
backend/agent.py       Pydantic AI agent + AG-UI endpoint (POST /agent),
                       serves the frontend, /health reports the model
backend/requirements.txt
.env.example           BluesMinds configuration template (no real key)
DESIGN.md              my thinking: approach, UX decisions, trade-offs
```

The seam that matters: the UI consumes an AG-UI event stream
(`RUN_STARTED`, `TEXT_MESSAGE_CONTENT`, `TOOL_CALL_*`, `STATE_SNAPSHOT`,
`RUN_FINISHED` / `RUN_ERROR`). Whether those events come from the
Python backend over SSE or the in-page mock, the renderer is identical.

## Honest limitations

- Without a key, the demo model routes by keywords — it demonstrates
  the *interface contract*, not intelligence. With a key, the same
  tools and state are driven by a real LLM.
- Weather and signups tools return demo data; swapping in real APIs
  changes only those two functions.
- My markdown renderer is a small subset (headings, lists, bold/italic,
  code). Production would use `marked` + `DOMPurify`.
- History lives in localStorage; a real product needs server-side
  threads and auth.
