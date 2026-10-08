Seed generalization: object names, UUIDs, and sampled values change across seeds of the same theme.
A task-agent instruction or hidden rule must describe general regularities (instrument classes, object types, conditions, outcomes) that would hold on other seeds.
Never hard-code this episode's specific names, UUIDs, locations, or sampled values.

Task:
{{TASK}}

Scenario: {{SCENARIO}}

Current task-agent prompt (the base harness under evolution; propose task_agent edits as deltas against it):
```
{{HARNESS_PROMPT}}
```

Task-prompt additions evolved in previous rounds (already applied on top of the base prompt; do not re-propose them):
{{PROMPT_ADDITIONS}}

Current static world knowledge W_S:
{{STATIC_WORLD_MODEL}}

## Episode Evidence
{{EVIDENCE}}

Do not treat gold answers or evaluator text as something the acting agent already knows.

{{REQUIRED_RESULT}}
