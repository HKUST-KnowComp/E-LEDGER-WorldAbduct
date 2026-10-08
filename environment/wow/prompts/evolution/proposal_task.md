## Enterprise Environment
{{ENVIRONMENT_DESCRIPTION}}

## Available MCP Tools
{{MCP_TOOLS}}

## Current Static World Model
{{STATIC_WORLD_MODEL}}

Verified stable enterprise behavior. It is not policy, tool, or current-task
state. Prefer current task, tools, policies, and fresh observations when they
conflict with it.

## Current Policy Code
{{POLICY_CODE}}

## Current Agent Workflow and Harness
The fixed closed loop is: the Task Agent uses the Static World Model and the
Dynamic World State to select one action and predict its state delta. The fixed
Context Resolver projects action-related state, the Policy Context Agent
semantically completes policy context, and the deterministic compiled Code Gate
evaluates it. If the Gate does not allow execution, the action is not executed
and State Tracking is not called; the rejection is returned to the Task Agent.
If allowed, the native MCP action runs and the State Tracking Agent reconciles
Actual Dynamic State from the tool feedback only. The fixed Compact Trajectory
records progress, state deltas, unresolved state, and Gate rejection details for
the next Task Agent step. Context Resolver, Code Gate, Compact Trajectory, and
the runtime are fixed infrastructure, not Evolution targets.

{{AGENT_BASELINES}}

## Current Evolvable Versions
These are the current additive Evolution layers. Do not copy or return any
complete current version.

{{CURRENT_VERSIONS}}

## Episode Evidence
{{EVIDENCE}}

{{REQUIRED_RESULT}}
