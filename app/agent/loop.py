"""The agent loop — the heart of the platform.

  build context -> call Claude (with tool schemas) -> parse output
      -> tool calls? execute in sandbox, feed results back, repeat
      -> plain text? task is done

Runaway protection (all enforced, not advisory):
  - MAX_ITERATIONS      hard cap on loop turns
  - MAX_TOKENS_BUDGET   hard cap on cumulative input+output tokens
  - TOOL_TIMEOUT        per-command kill inside the sandbox
  - TASK_TIMEOUT        wall-clock kill applied by the scheduler (asyncio.wait_for)
On budget exhaustion we don't just abort: we force one final tool-free call so
the user still gets a best-effort summary instead of nothing.
"""
import asyncio
from typing import List, Optional, Tuple

from app.agent.prompts import SYSTEM_PROMPT
from app.config import settings
from app.events import TaskEventBus
from app.llm.client import LLMClient
from app.sandbox.docker_sandbox import DockerSandbox
from app.tools.registry import TOOL_SCHEMAS, execute_tool


class AgentRunner:
    def __init__(self, llm: LLMClient, sandbox: DockerSandbox, bus: TaskEventBus):
        self.llm = llm
        self.sandbox = sandbox
        self.bus = bus
        self.tokens_used = 0
        self.iterations = 0

    async def run(self, prompt: str) -> str:
        messages: List[dict] = [{"role": "user", "content": prompt}]

        while self.iterations < settings.max_iterations:
            self.iterations += 1
            await self.bus.publish(
                "iteration", n=self.iterations, tokens_used=self.tokens_used
            )

            response = await self.llm.create(
                system=SYSTEM_PROMPT, messages=messages, tools=TOOL_SCHEMAS
            )
            self._track_usage(response)

            # Surface the model's narration as it happens.
            for block in response.content:
                if block.type == "text" and block.text.strip():
                    await self.bus.publish("assistant_text", text=block.text)

            if response.stop_reason == "refusal":
                raise RuntimeError("Model refused the task for safety reasons.")

            if response.stop_reason != "tool_use":
                # end_turn (or max_tokens) with no tool call => final answer.
                return self._final_text(response)

            # Echo the assistant turn (must include the tool_use blocks),
            # then execute every requested tool and return all results in
            # ONE user message — the API requires a result per tool_use id.
            messages.append({"role": "assistant", "content": response.content})
            tool_results = await self._run_tools(response)
            messages.append({"role": "user", "content": tool_results})

            if self.tokens_used > settings.max_tokens_budget:
                await self.bus.publish(
                    "budget_exhausted", tokens_used=self.tokens_used,
                    budget=settings.max_tokens_budget,
                )
                return await self._forced_wrapup(messages, reason="token budget exhausted")

        await self.bus.publish("max_iterations_reached", n=self.iterations)
        return await self._forced_wrapup(messages, reason="iteration limit reached")

    # -- internals -----------------------------------------------------------

    async def _run_tools(self, response) -> List[dict]:
        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            await self.bus.publish("tool_call", tool=block.name, input=block.input)
            # docker-py is blocking; keep the event loop responsive.
            content, is_error = await asyncio.to_thread(
                execute_tool, self.sandbox, block.name, block.input
            )
            await self.bus.publish(
                "tool_result",
                tool=block.name,
                is_error=is_error,
                preview=content[:500],
            )
            results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": content,
                    "is_error": is_error,
                }
            )
        return results

    async def _forced_wrapup(self, messages: List[dict], reason: str) -> str:
        """Out of budget: one last tool-free call so the run still produces an
        answer. tool_choice 'none' guarantees the model can't keep looping."""
        messages.append(
            {
                "role": "user",
                "content": (
                    f"STOP: {reason}. Do not call any more tools. Summarize what "
                    "you accomplished, what remains unfinished, and where any "
                    "output files were written."
                ),
            }
        )
        response = await self.llm.create(
            system=SYSTEM_PROMPT,
            messages=messages,
            tools=TOOL_SCHEMAS,
            tool_choice={"type": "none"},
            max_tokens=2048,
        )
        self._track_usage(response)
        return self._final_text(response)

    def _track_usage(self, response) -> None:
        u = response.usage
        self.tokens_used += (
            u.input_tokens
            + u.output_tokens
            + (u.cache_creation_input_tokens or 0)
            + (u.cache_read_input_tokens or 0)
        )

    @staticmethod
    def _final_text(response) -> str:
        return "\n".join(
            b.text for b in response.content if b.type == "text"
        ).strip() or "(agent finished without a text answer)"
