"""Brain #1: the Claude Agent SDK (Claude Code as a library).

How the harness plugs into it:
  * harness tools  -> an in-process MCP server ("harness"); the agent sees
                      mcp__harness__send_message, mcp__harness__set_followup, ...
  * permissions    -> a PreToolUse hook on EVERY tool call runs our Gate
                      (allow / deny / ask-the-person-and-wait); can_use_tool
                      is wired to the same gate as a backstop
  * memory         -> appended to Claude Code's system prompt each run
  * sessions       -> `resume=session_id`, so the chat is one conversation
  * budgets        -> max_turns and max_budget_usd per run

Needs: `pip install claude-agent-sdk` and a Claude login (ANTHROPIC_API_KEY,
or CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token`).
"""
from __future__ import annotations

from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, HookMatcher,
                              PermissionResultAllow, PermissionResultDeny, ResultMessage, TextBlock,
                              ToolUseBlock, create_sdk_mcp_server, tool)

from aoh.backends.base import Turn, TurnResult
from aoh.tools import SPECS, json_schema

# Claude Code's own scheduling/notification tools live inside one process and
# would silently never fire in a harness that exits after every run. The
# harness's timers replace them.
SESSION_ONLY_TOOLS = ["CronCreate", "CronDelete", "CronList", "ScheduleWakeup",
                      "PushNotification", "RemoteTrigger", "KillShell"]


def harness_sdk_tools(turn: Turn):
    """Wrap each engine-neutral harness tool as an SDK MCP tool."""
    def make(name):
        async def handler(args):
            text = turn.tools.call(name, {k: v for k, v in args.items() if v not in (None, "")})
            return {"content": [{"type": "text", "text": text}]}
        return tool(name, SPECS[name][0], json_schema(name))(handler)
    return [make(n) for n in SPECS]


def harness_mcp_server(turn: Turn):
    return create_sdk_mcp_server("harness", tools=harness_sdk_tools(turn))


class ClaudeSDKBackend:
    name = "claude"

    def __init__(self, model: str, max_turns: int, max_run_usd: float, hook_timeout_s: float):
        self.model, self.max_turns, self.max_run_usd = model, max_turns, max_run_usd
        self.hook_timeout_s = hook_timeout_s

    def options(self, turn: Turn) -> ClaudeAgentOptions:
        async def pre_tool_use(hook_input, tool_use_id, context):
            ok, why = await turn.gate.check(hook_input["tool_name"], hook_input.get("tool_input") or {})
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                           "permissionDecision": "allow" if ok else "deny",
                                           "permissionDecisionReason": why}}

        async def can_use_tool(tool_name, tool_input, context):
            ok, why = await turn.gate.check(tool_name, tool_input)
            return PermissionResultAllow() if ok else PermissionResultDeny(message=why)

        return ClaudeAgentOptions(
            model=self.model,
            cwd=str(turn.workspace),
            system_prompt={"type": "preset", "preset": "claude_code", "append": turn.system_prompt},
            mcp_servers={"harness": harness_mcp_server(turn)},
            hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[pre_tool_use],
                                              timeout=self.hook_timeout_s)]},
            can_use_tool=can_use_tool,
            permission_mode="default",
            disallowed_tools=SESSION_ONLY_TOOLS,
            setting_sources=["project"],          # loads workspace/CLAUDE.md, nothing from your ~
            resume=turn.session_id,
            max_turns=self.max_turns,
            max_budget_usd=self.max_run_usd,
        )

    async def run(self, turn: Turn) -> TurnResult:
        texts, tool_calls, result = [], 0, None
        async with ClaudeSDKClient(options=self.options(turn)) as client:
            await client.query(turn.prompt)
            async for message in client.receive_response():
                if isinstance(message, AssistantMessage):
                    for block in message.content:
                        if isinstance(block, TextBlock):
                            texts.append(block.text)
                            turn.log("assistant_text", {"text": block.text})
                        elif isinstance(block, ToolUseBlock):
                            tool_calls += 1
                            turn.log("tool_use", {"tool": block.name, "input": block.input})
                elif isinstance(message, ResultMessage):
                    result = message
        if result is None:
            raise RuntimeError("the agent exited without a result")
        if result.is_error:
            raise RuntimeError(result.result or f"agent error ({result.subtype})")
        usage = result.usage or {}
        return TurnResult(
            text=result.result or (texts[-1] if texts else ""),
            session_id=result.session_id,
            cost_usd=result.total_cost_usd or 0.0,
            input_tokens=usage.get("input_tokens", 0) + usage.get("cache_read_input_tokens", 0)
            + usage.get("cache_creation_input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            tool_calls=tool_calls,
        )
