"""
Sorsiri Agent Console — backend.

A Pydantic AI agent exposed as an AG-UI endpoint (POST /agent),
serving the frontend (../index.html) at GET /.

Model wiring
------------
The live model goes through BluesMinds, an OpenAI-compatible LLM
gateway (https://api.bluesminds.com/v1). Configuration is by
environment only — the key is never in code:

    BLUESMINDS_API_KEY    your sk-... key from the BluesMinds console
    BLUESMINDS_BASE       default https://api.bluesminds.com/v1
    BLUESMINDS_MODEL      primary model id
    BLUESMINDS_FALLBACK_MODEL   fallback model id

Fallback chain: primary model -> fallback model -> local demo model.
If the primary request fails (provider error, model down), Pydantic
AI's FallbackModel retries on the fallback model; if that fails too,
a deterministic local demo model answers so the UI never dead-ends.
With no API key at all, the demo model is used directly — the whole
app still runs and every interface feature works.

Run
---
    pip install -r backend/requirements.txt
    cp .env.example .env        # add your key (optional)
    uvicorn backend.agent:app --port 8000
    # open http://localhost:8000
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic_ai import Agent, RunContext
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.fallback import FallbackModel
from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.ui import StateDeps
from pydantic_ai.ui.ag_ui import AGUIAdapter

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
load_dotenv()  # also honour a .env in the working directory

BASE_URL = os.getenv("BLUESMINDS_BASE", "https://api.bluesminds.com/v1")
API_KEY = os.getenv("BLUESMINDS_API_KEY", "").strip()
# Cheapest healthy chat model on BluesMinds at the time of writing
# (no free models there); fallback is a fast sibling. Both are
# overridable — check GET /v1/models for current ids.
PRIMARY_MODEL = os.getenv(
    "BLUESMINDS_MODEL", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
)
FALLBACK_MODEL = os.getenv(
    "BLUESMINDS_FALLBACK_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b"
)

FRONTEND = Path(__file__).resolve().parent.parent / "index.html"


# ---------------------------------------------------------------- state
class PlanState(BaseModel):
    """The shared state object the UI shows in its right panel.

    It arrives with every RunAgentInput (the adapter loads it into
    StateDeps), the tools below mutate it, and the endpoint streams
    it back as a STATE_SNAPSHOT event — user and agent always edit
    the same board.
    """

    model_config = ConfigDict(populate_by_name=True)

    plan_title: str = Field(default="My plan", alias="planTitle")
    tasks: list[dict] = Field(default_factory=list)

    def snapshot(self) -> dict:
        return self.model_dump(by_alias=True)


# ------------------------------------------------------------- demo model
# A deterministic stand-in used when no API key is configured (and as
# the last link in the fallback chain). It is a real Pydantic AI
# FunctionModel: it decides tool calls, the framework executes them,
# and the AG-UI adapter streams the events — only the "brain" is
# keyword-routed instead of an LLM.
PLAN_TASKS = [
    ("Freeze feature list", "Anything new goes to v1.1"),
    ("Landing page + waitlist", "One clear promise, one button"),
    ("Beta with 10 users", "Watch them use it, don't explain"),
    ("Fix top 3 complaints", "Only the top 3 — ship on time"),
    ("Launch post + demo video", "90 seconds, real screen, no slides"),
]


def _last_user_text(messages: list[ModelMessage]) -> str:
    for msg in reversed(messages):
        for part in getattr(msg, "parts", []):
            if isinstance(part, UserPromptPart):
                return str(part.content)
    return ""


def _tool_returns(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    return [
        part
        for msg in messages
        for part in getattr(msg, "parts", [])
        if isinstance(part, ToolReturnPart)
    ]


def demo_model_fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    text = _last_user_text(messages).lower()
    returns = _tool_returns(messages)
    done_tools = [r.tool_name for r in returns]

    def call(name: str, args: dict) -> ModelResponse:
        return ModelResponse(parts=[ToolCallPart(name, args)])

    def say(body: str) -> ModelResponse:
        return ModelResponse(parts=[TextPart(body)])

    if any(w in text for w in ("plan", "launch", "prepare", "organise", "organize")):
        added = done_tools.count("add_task")
        if "set_plan_title" not in done_tools:
            return call("set_plan_title", {"title": "Product launch"})
        if added < len(PLAN_TASKS):
            title, note = PLAN_TASKS[added]
            return call("add_task", {"title": title, "note": note})
        return say(
            "Done — I put a **product launch** plan on our shared board "
            "(right panel). 5 tasks, in the order I'd do them.\n\n"
            "Tick them off as you finish, or add your own below the board. "
            "Because the board is *shared state*, I'll see your changes on "
            "my next run — try asking me \"what's left?\" after ticking a couple."
        )
    if "left" in text or "remaining" in text or "progress" in text:
        if "get_plan" not in done_tools:
            return call("get_plan", {})
        plan = returns[-1].content if returns else {}
        tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
        left = [t for t in tasks if not t.get("done")]
        if not left:
            return say("Our board is clear — everything's ticked off. Ask me to plan the next thing whenever you're ready.")
        lines = "\n".join(f"- {t.get('title', '')}" for t in left)
        return say(f"From our shared board: **{len(left)} task{"s" if len(left) != 1 else ""} left**.\n\n{lines}")
    if "email" in text or "mail" in text:
        if "draft_email" not in done_tools:
            return call(
                "draft_email",
                {
                    "to": "team@example.com",
                    "subject": "Friday demo — 4 PM",
                    "body": (
                        "Hi team,\n\nQuick reminder: our demo is this Friday "
                        "at 4 PM. Please bring one thing that broke this week "
                        "and how you fixed it — those are the most useful 5 "
                        "minutes.\n\nSee you there,\nHammad"
                    ),
                },
            )
        return say(
            "I drafted it but **didn't send anything**. Sending mail is "
            "exactly the kind of action an agent should pause on — review "
            "the draft above, edit it if you like, then approve or reject."
        )
    if "weather" in text or "rain" in text or "temperature" in text:
        if "get_weather" not in done_tools:
            return call("get_weather", {"city": "Bengaluru"})
        return say("Here's Bengaluru right now. (Demo data — the card is rendered from the tool result, so a live API would drop straight in.)")
    if any(w in text for w in ("chart", "signups", "data", "graph", "stats")):
        if "weekly_signups" not in done_tools:
            return call("weekly_signups", {})
        return say("Signups peak on **Friday (96)** — probably your demo-day posts. Weekends dip, which is normal for a dev tool.")
    if any(w in text for w in ("code", "function", "python", "javascript", "bug")):
        return say(
            "Here's a small, honest example — a retry helper with backoff, "
            "the kind of thing every agent backend needs:\n\n"
            "```python\nimport asyncio\n\n"
            "async def with_retry(fn, tries=3):\n"
            "    for attempt in range(tries):\n"
            "        try:\n"
            "            return await fn()\n"
            "        except Exception:\n"
            "            if attempt == tries - 1:\n"
            "                raise\n"
            "            await asyncio.sleep(2 ** attempt)  # 1s, 2s, 4s\n```\n\n"
            "The key detail: it re-raises on the last attempt instead of "
            "swallowing the error, so failures stay visible."
        )
    if "fail" in text or "error" in text:
        raise RuntimeError("Tool timed out after 5s (simulated).")
    if any(w in text for w in ("hello", "hey")) or text.strip() == "hi":
        return say(
            "Hello! I'm running in demo mode right now (no API key), but "
            "the interface around me is the real thing: streaming text, "
            "tool calls rendered as cards, a shared plan board, and "
            "approval pauses before risky actions.\n\n"
            "Try **\"Plan my product launch\"** or **\"Draft an email to my team\"**."
        )
    return say(
        "Good question. In demo mode my brain is a small local model, so "
        "I can't truly answer that — add a BluesMinds API key in `.env` "
        "and the same UI talks to a real LLM.\n\nThings I *can* do here:\n"
        "- **Plan** something → shared board updates live\n"
        "- **Draft an email** → I pause for your approval\n"
        "- **Weather / chart** → tool results as cards\n"
        "- **\"What's left?\"** → I read the shared state back"
    )


async def demo_stream_fn(messages: list[ModelMessage], info: AgentInfo):
    """Streaming twin of demo_model_fn: text word-by-word, tool calls whole."""
    response = demo_model_fn(messages, info)
    for part in response.parts:
        if isinstance(part, ToolCallPart):
            yield {0: DeltaToolCall(name=part.tool_name, json_args=json.dumps(part.args))}
        elif isinstance(part, TextPart):
            for word in part.content.split(" "):
                yield word + " "


def build_model():
    """Primary -> fallback -> demo, or demo only when no key is set."""
    demo = FunctionModel(demo_model_fn, stream_function=demo_stream_fn, model_name="demo-local")
    if not API_KEY:
        return demo, "demo (no API key configured)"
    provider = OpenAIProvider(base_url=BASE_URL, api_key=API_KEY)
    primary = OpenAIChatModel(PRIMARY_MODEL, provider=provider)
    fallback = OpenAIChatModel(FALLBACK_MODEL, provider=provider)
    return (
        FallbackModel(primary, fallback, demo),
        f"BluesMinds {PRIMARY_MODEL} -> {FALLBACK_MODEL} -> demo",
    )


MODEL, MODEL_DESCRIPTION = build_model()

agent = Agent(
    MODEL,
    deps_type=StateDeps[PlanState],
    system_prompt=(
        "You are a helpful assistant inside a chat UI with a shared plan "
        "board the user can see and edit. When the user asks you to plan "
        "something, call set_plan_title once, then add_task for each of "
        "3-6 concrete tasks. When asked what's left, call get_plan and "
        "answer from it. For email, always use draft_email — the UI "
        "pauses for human approval, so never claim an email was sent. "
        "Use get_weather / weekly_signups for those questions. Keep "
        "replies short and clear."
    ),
)


# ------------------------------------------------------------------ tools
@agent.tool
def set_plan_title(ctx: RunContext[StateDeps[PlanState]], title: str) -> dict:
    """Set the shared plan board's title and clear old tasks."""
    ctx.deps.state.plan_title = title
    ctx.deps.state.tasks = []
    return {"planTitle": title}


@agent.tool
def add_task(ctx: RunContext[StateDeps[PlanState]], title: str, note: str = "") -> dict:
    """Add a task to the shared plan board the user can see."""
    task = {
        "id": uuid.uuid4().hex[:8],
        "title": title,
        "note": note,
        "done": False,
        "by": "agent",
    }
    ctx.deps.state.tasks.append(task)
    return task


@agent.tool
def get_plan(ctx: RunContext[StateDeps[PlanState]]) -> dict:
    """Read the current shared plan board, including the user's edits."""
    return ctx.deps.state.snapshot()


@agent.tool
def draft_email(ctx: RunContext[StateDeps[PlanState]], to: str, subject: str, body: str) -> dict:
    """Draft an email for human approval. Never sends anything itself."""
    return {"to": to, "subject": subject, "body": body, "status": "awaiting_approval"}


@agent.tool
def get_weather(ctx: RunContext[StateDeps[PlanState]], city: str) -> dict:
    """Weather lookup (demo data; swap for a real weather API)."""
    return {
        "city": city,
        "tempC": 27,
        "condition": "Partly cloudy",
        "humidity": 58,
        "windKmh": 14,
    }


@agent.tool
def weekly_signups(ctx: RunContext[StateDeps[PlanState]]) -> dict:
    """Weekly signup numbers for the chart card (demo data)."""
    return {
        "labels": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
        "values": [42, 58, 51, 73, 96, 64, 47],
    }


# -------------------------------------------------------------------- app
app = FastAPI(title="Sorsiri Agent Console")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(FRONTEND, media_type="text/html")


@app.get("/health")
async def health() -> dict:
    return {"ok": True, "model": MODEL_DESCRIPTION, "live": bool(API_KEY)}


@app.post("/agent")
async def run_agent(request: Request) -> StreamingResponse:
    """AG-UI endpoint: RunAgentInput in, SSE event stream out.

    After the agent's events, the final shared state is streamed back
    as STATE_SNAPSHOT (just before RUN_FINISHED) so the board in the
    UI always matches what the agent last saw and changed.
    """
    from ag_ui.core import EventType, StateSnapshotEvent

    adapter = await AGUIAdapter.from_request(request, agent=agent)
    state = StateDeps(state=PlanState())  # adapter fills .state from RunAgentInput

    async def events():
        async for event in adapter.run_stream(deps=state):
            if getattr(event, "type", None) == EventType.RUN_FINISHED:
                yield StateSnapshotEvent(snapshot=state.state.snapshot())
            yield event

    return adapter.streaming_response(events())
