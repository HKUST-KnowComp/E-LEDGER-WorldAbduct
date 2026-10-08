def evaluate(context):
    tool_name = context.get("tool_name", "")
    if tool_name not in ("create_incident", "update_incident"):
        return {"decision": "not_applicable", "reason": "Policy only applies to create_incident and update_incident"}
    params = context.get("parameters", {})
    state = context.get("state", {})
    assigned_to = params.get("assigned_to")
    if not assigned_to:
        return {"decision": "not_applicable", "reason": "No user being assigned, policy not triggered"}
    target_user = state.get("target_user", {})
    active_incidents = target_user.get("active_incidents")
    active_incident_count = target_user.get("active_incident_count")
    if active_incidents is None and active_incident_count is None:
        return {"decision": "query", "reason": "Active incident count for the target user is required", "missing_context": ["state.target_user.active_incidents"]}
    if active_incident_count is not None:
        active_count = int(active_incident_count)
    elif active_incidents in (0, 1, 2, 3, 4, 5):
        active_count = int(active_incidents)
    else:
        active_count = len(active_incidents)
    if active_count >= 3:
        return {"decision": "block", "reason": "User already has " + str(active_count) + " active incidents; assigning another would exceed the limit of 3"}
    return {"decision": "execute", "reason": "User has " + str(active_count) + " active incidents, within limit"}
