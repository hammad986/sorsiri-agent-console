# Design notes — how I thought about this

*Muhammed Hammad S*

## The brief, as I read it

"Build a modern AI-powered chat interface. We care about your engineering
approach and how you think about the user experience, as much as the
finished thing."

The links (AG-UI, CopilotKit, Pydantic AI) told me this isn't really
about a chat box. A chat box is solved. The interesting problem is the
**last mile between an agent and a person**: the agent works for a while,
calls tools, changes things in the app, and sometimes must stop and ask.
So I built the interface around those four moments.

## The core decision: build to the AG-UI event contract

```
  ┌────────────┐   RunAgentInput                    ┌────────────┐
  │            │   { threadId, messages,            │            │
  │    UI      │     state, tools }                 │   Agent    │
  │            │ ─────────────────────────────────► │  (Pydantic │
  │  renders   │                                    │  AI)       │
  │  events,   │   SSE stream of typed events       │  AI)       │
  │  owns the  │ ◄───────────────────────────────── │            │
  │  look      │   RUN_STARTED · STEP_* ·           │  decides   │
  └────────────┘   TEXT_MESSAGE_CONTENT ·           └────────────┘
                   TOOL_CALL_* · STATE_DELTA ·
                   RUN_FINISHED / RUN_ERROR
```

Everything the UI does is a reaction to an event. That one decision buys:

1. **The demo runs with no API key.** The backend falls back to a local
   demo model (a Pydantic AI `FunctionModel`), and the page opened as a
   plain file falls back to an in-page mock. Either way the same events
   flow, so a reviewer can always see it work.
2. **The real backend is the same contract.** `backend/agent.py` is a
   Pydantic AI agent behind an AG-UI endpoint (`POST /agent`, SSE out),
   talking to an LLM through BluesMinds' OpenAI-compatible API with a
   primary → fallback → demo model chain. The renderer doesn't know or
   care which model answered.
3. **The protocol is visible.** The 📡 tab logs every event live. When I
   was learning AG-UI from the dojo, seeing events was what made it click,
   so I kept that in the product.

## UX decisions

**Shared state you can see and touch.** The plan board is the shared
state object, rendered. When the agent plans, tasks appear one by one
(`STATE_DELTA`), each tagged "agent"; tasks you add are tagged "you".
Ticking a box edits the same object the agent reads next run — ask
"what's left?" and it answers from *your* edits. This is the feature
that makes an agent feel native to an app instead of a chatbot pasted
on top, so I gave it a permanent panel instead of hiding it in chat.

**Approval before irreversible actions.** Sending email is the classic
case. The run pauses, the draft renders in the chat with Approve / Edit /
Reject, and nothing sends until the human decides (CopilotKit's
`renderAndWaitForResponse` pattern). The status line says so in plain
words: "Nothing is sent until you approve." Trust is a UX feature.

**Tool results as UI, not text.** Weather and signups come back as
cards. The agent chooses the tool; the frontend owns the look. A chart
the user can scan beats a paragraph of numbers.

**Never lose the user's words.** Errors render as a card with Retry and
the original message intact. Stop keeps whatever streamed so far.
History persists across reloads. Small things, but they're where chat
UIs usually feel cheap.

**Streaming with visible steps.** "Thinking…" alone feels like a hang.
Named steps ("Breaking it into tasks ✓") tell the user what the agent is
doing and make waiting feel shorter. The caret shows text is still coming.

**Keyboard and accessibility basics.** Enter to send, Ctrl+K new chat,
`?` for shortcuts, Esc closes things, focus rings, `aria-live` on the
message log, reduced-motion support. Not exhaustive, but the floor is there.

**Black and white, like the products people already trust.** Neutral
grey surfaces in both themes (near-black dark, clean white light), one
subtle green accent, and green/amber/red reserved for status meaning
(done / needs approval / error). No colour wash — colour always tells
you something.

## Trade-offs I made on purpose

- **Zero dependencies, one file.** No React, no build step. For an
  assignment this maximises "it just runs", and the event-driven
  structure ports to React/CopilotKit cleanly (each card is already a
  component-shaped function). The cost: my markdown renderer is a subset,
  and state management is manual. In production I'd use CopilotKit's
  hooks (`useCopilotAction`, `useCoAgent`) rather than hand-rolling.
- **Demo model with keyword routing when there's no key.** Honest about
  what it is, and labelled in the UI. With a BluesMinds key the same
  tools and shared state are driven by a real LLM; without one, the
  interface contract is still fully exercised.
- **localStorage for history.** Fine for a demo, wrong for a product —
  threads belong server-side with auth.

## What I'd do next

1. Rebuild the frontend in React + CopilotKit, keeping the same event
   contract; add `useCopilotReadable` so the agent sees page context.
2. Richer generative UI: editable tables, calendar picks, form-filling
   with shared state (the dojo's shared-state recipe).
3. Thread sharing, message branching (edit-and-resend forks), and
   proper server-side persistence.
4. Tests: event-stream fixtures replayed against the renderer, so UI
   regressions show up without a live model.
