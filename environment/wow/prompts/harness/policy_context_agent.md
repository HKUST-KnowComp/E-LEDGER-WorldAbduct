## Current Task

{{TASK_DESCRIPTION}}

## Proposed Action

{{PROPOSED_ACTION}}

## Proposed Tool Contract

{{PROPOSED_TOOL_SCHEMA}}

## Applicable Policy Code

{{APPLICABLE_POLICIES}}

All supplied policies are deterministic Python policy code. Use the current
action, each policy's required context, and the complete latest Actual Dynamic
State to return only evidence-backed bindings for context the Gate needs.
Current action parameters may be cited as `parameters.<name>`. Never guess
IDs, facts, or negative/empty values from absence. Do not evaluate, pass,
block, or rewrite a policy: the Harness validates accepted bindings and then
executes the policy code.

Review every `required_context` path from every applicable policy, not only
the missing paths below. Read the policy code to understand the value and
relationship each path represents. Extract as much policy-relevant context as
the current Action and Dynamic State support.

You may derive a required value from clear enterprise semantics represented by
the supplied state. For example, a location of New York supports country `US`,
and a location of Shanghai supports country `China`. Cite the original
location path and use `derivation=derive` or `resolve_relation`. Apply the same
principle to other unambiguous mappings, relations, normalizations, counts,
and aggregates required by the policy code. Do not make an uncertain mapping
or invent an absent business fact.

## Context Resolved by Context Resolver

{{RESOLVED_POLICY_CONTEXT}}

These are preliminary action-specific values extracted deterministically
before this Agent runs. They are useful hints, but they are not guaranteed to
be complete or correct. Check them against the Action, Dynamic State, and
policy code. If a resolved value should be corrected or represented
differently, return a `context_binding` with the same `target_path`; an
accepted binding overrides the Context Resolver value.

## Missing Required Context

{{MISSING_POLICY_CONTEXT}}

This is the complete set of applicable-policy `required_context` paths that
the Context Resolver did not produce with a concrete value. It is computed
before policy code executes. Bind every path that can be supported from the
Action or Dynamic State. Keep a path in `unresolved_context` only when the
available evidence cannot safely determine it.

## Complete Latest Actual Dynamic State

{{CONFIRMED_DYNAMIC_STATE}}

This is the State Tracking Agent's complete latest Actual Dynamic State. It
excludes the Task Agent's prediction and historical transitions. Use its exact
paths as evidence. Treat it as the Harness's current world belief even when a
field was semantically summarized from feedback.

## Evolution Instructions

{{EVOLUTION_PROMPT}}

## Validation Feedback

{{FEEDBACK}}

If feedback reports an invalid identifier, rewrite this same response using
only IDs from the current Action or Complete Latest Actual Dynamic State.

A complete valid example is:

```json
{
  "context_bindings": [
    {
      "target_path": "state.target_user.active_incident_count",
      "value": 1,
      "source_paths": [
        "users.<confirmed_user_id>.active_incident_count"
      ],
      "derivation": "copy",
      "reason": "The current Dynamic State directly records one active incident for the target user."
    }
  ],
  "unresolved_context": []
}
```

Return exactly one JSON object. `context_bindings` is an array of bindings;
each binding has `target_path`, `value`, `source_paths`, `derivation`, and
`reason`. `unresolved_context` is an array of required paths that lack
evidence. Use strict JSON with no Markdown or extra prose. Do not include
hidden chain-of-thought.
