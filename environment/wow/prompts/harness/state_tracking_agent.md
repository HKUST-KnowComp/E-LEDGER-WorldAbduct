## Current Task

{{TASK_DESCRIPTION}}

Use the task only to decide which observed facts, relationships, and progress
are relevant to the current objective.

## Current Action

{{PROPOSED_ACTION}}

This is the action that was actually submitted for this step.

## MCP Tool Contract

{{PROPOSED_TOOL_SCHEMA}}

Use the contract to interpret the action parameters and the structure and
meaning of the tool result.

## Raw Tool Feedback

{{ACTUAL_TOOL_RESULT}}

This is the current action's complete tool feedback. Treat successful writes,
returned identifiers, read values, explicit failures, and omissions according
to the tool contract. An omitted field is unknown, not automatically false or
unchanged.

## Current Actual Dynamic State

{{CONFIRMED_DYNAMIC_STATE}}

This is the latest task-relevant state before applying the current feedback.
Update it with newly observed facts, correct values contradicted by stronger
evidence, and remove only values proven stale. Keep predictions separate from
Actual Dynamic State.

Use only these canonical top-level collections:

```text
users, assets, groups, locations, incidents, problems, articles,
knowledge_bases, categories, items, requests, request_items, records,
task_progress
```

Use `records.<table>.<id>.<field>` for tables without a dedicated collection.
Every path segment must be machine-safe and contain only letters, digits,
`_`, `-`, `*`, or a confirmed identifier.

## Static World Model

{{STATIC_WORLD_MODEL}}

These are stable environment behaviors that may describe hidden or indirect
effects not returned by the tool. When an applicable fact and the current
action provide sufficient evidence, include the resulting additional state
change. Do not apply unrelated facts or invent effects beyond the stated
conditions.

## Evolution Instructions

{{EVOLUTION_PROMPT}}

## Validation Feedback

{{FEEDBACK}}

If feedback reports an invalid identifier, rewrite this same response using
only exact IDs found in the Action, Raw Tool Feedback, or Current Actual
Dynamic State.

## Output

Return exactly one JSON object. Use:

- `actual_state_updates`: latest canonical path/value updates supported by the
  feedback, action, current state, or an applicable Static World Model fact;
- `state_removals`: existing paths proven stale or invalid;
- `evidence_summary`: the tool and concise evidence used;
- `conflicts` and `verification_needed`: contradictions or facts requiring a
  later read;
- `feedback_summary`, `unresolved_state`, and `recommended_next_step`: concise
  information for the next Task Agent step.

A complete valid example is:

```json
{
  "conflicts": [],
  "verification_needed": [],
  "actual_state_updates": [
    {
      "path": "users.<confirmed_user_id>.active",
      "value": true,
      "evidence": [
        "tool_response.user_id",
        "tool_response.active"
      ],
      "reason": "The tool feedback identifies the user and confirms the active value."
    }
  ],
  "state_removals": [],
  "evidence_summary": {
    "tool_name": "get_user",
    "feedback_type": "tool_result",
    "used_information": [
      "The returned user_id and active field."
    ]
  },
  "feedback_summary": "The user was read successfully and the current active value was recorded.",
  "unresolved_state": [],
  "recommended_next_step": "Continue with the next task-required action."
}
```

Use strict JSON with no Markdown or extra prose. Do not invent tools, IDs,
facts, observations, or successful writes. Do not include hidden
chain-of-thought.
