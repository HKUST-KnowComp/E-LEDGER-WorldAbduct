def evaluate(context):
    tool_name = context.get("tool_name", "")
    if tool_name not in ("create_problem", "update_problem"):
        return {"decision": "not_applicable", "reason": "Policy only applies to create_problem and update_problem"}
    params = context.get("parameters", {})
    if tool_name == "create_problem":
        assigned_to = params.get("assigned_to")
        if not assigned_to:
            return {"decision": "block", "reason": "A problem should always have an assigned user"}
        return {"decision": "execute", "reason": "Problem has an assigned user"}
    assigned_to = params.get("assigned_to")
    if assigned_to is not None and (assigned_to == "" or assigned_to is False):
        return {"decision": "block", "reason": "A problem should always have an assigned user; cannot clear the assignee"}
    return {"decision": "execute", "reason": "Problem assignment policy satisfied"}
