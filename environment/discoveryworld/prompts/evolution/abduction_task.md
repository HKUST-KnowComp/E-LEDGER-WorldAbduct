Source task:
{{TASK}}

Scenario: {{SCENARIO}}

Hypothesis to verify (current working text; revise replaces this in place):
{{HYPOTHESIS}}

Current static world knowledge W_S (already accepted rules; do not re-test these):
{{STATIC_WORLD_MODEL}}

Compressed source trajectory (action, state_prediction, lastActionMessage) from the episode that proposed this hypothesis:
{{SOURCE_TRACE}}

{{ACTION_HELP}}

You are facing: {{FACING}}
You can move: {{VALID_DIRS}}

Current observation:
```json
{{OBSERVATION}}
```

{{DIALOG_OR_ACTIONS}}

Abduction history so far (same environment copy):
{{HISTORY}}

Budget:
{{BUDGET}}
