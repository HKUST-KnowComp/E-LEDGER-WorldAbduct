## Task

{{TASK_DESCRIPTION}}

## Available Native MCP Tools

{{MCP_TOOLS}}

Use only these tools and conform to their input schemas. Do not invent a tool,
parameter, identifier, policy, permission, or tool result.

## Static World Model

{{STATIC_WORLD_MODEL}}

Verified stable enterprise behavior. It is not policy, tool, or current-task
state. Prefer current task, tools, policies, and fresh observations when they
conflict with it.

## Current Actual Dynamic State

{{CONFIRMED_DYNAMIC_STATE}}

Latest task-relevant state maintained by State Tracking. Treat absent or
conflicted facts as uncertainty, not proof.

## Compact Execution Trajectory

{{COMPACT_TRAJECTORY}}

Executed actions, rejections, and task progress. Do not repeat a successful
action or an unchanged rejected action. Preserve confirmed IDs and exact
task-provided literals. Verify important writes. Stop as impossible only when
no legal recovery remains.

## Evolution Instructions

{{EVOLUTION_PROMPT}}

## Validation Feedback

{{FEEDBACK}}

If present, revise this response using only confirmed IDs from the supplied
inputs. Do not invent or alter IDs.

## Complete Output Example

Before execution, predict the concrete state change expected from your chosen
action. A complete valid response for a `create_user` step is:

```json
{
  "thought": "The requested user is absent, so create the user with the exact task-provided fields.",
  "action": {
    "tool_name": "create_user",
    "tool_params": {
      "user_name": "example.user",
      "first_name": "Example",
      "last_name": "User",
      "email": "example.user@example.com"
    }
  },
  "predicted_state_changes": [
    {
      "table": "sys_user",
      "field": "sys_id",
      "operation": "create",
      "new_value_summary": "<sys_id>",
      "direct_or_side_effect": "direct"
    },
    {
      "table": "sys_user",
      "field": "user_name",
      "operation": "create",
      "new_value_summary": "example.user",
      "direct_or_side_effect": "direct"
    },
    {
      "table": "sys_user",
      "field": "first_name",
      "operation": "create",
      "new_value_summary": "Example",
      "direct_or_side_effect": "direct"
    },
    {
      "table": "sys_user",
      "field": "last_name",
      "operation": "create",
      "new_value_summary": "User",
      "direct_or_side_effect": "direct"
    },
    {
      "table": "sys_user",
      "field": "email",
      "operation": "create",
      "new_value_summary": "example.user@example.com",
      "direct_or_side_effect": "direct"
    }
  ],
  "verification_plan": [
    "Use the returned <sys_id> to read the created sys_user record.",
    "Verify that user_name, first_name, last_name, and email persisted."
  ],
  "uncertainties": [
    "The actual <sys_id> and any server-generated/default fields are unknown until the tool result is returned."
  ],
  "terminate": false,
  "task_cannot_be_completed": false
}
```

Return exactly one JSON object with `thought`, `action`,
`predicted_state_changes`, `uncertainties`, `verification_plan`, `terminate`,
and `task_cannot_be_completed`, following the example's structure. Predictions
are hypotheses until confirmed by tool evidence. Do not include Markdown or
hidden chain-of-thought.
