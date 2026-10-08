def evaluate(context):
    tool_name = context.get("tool_name", "")
    if tool_name not in ("create_user", "update_user"):
        return {"decision": "not_applicable", "reason": "Policy only applies to create_user and update_user"}
    params = context.get("parameters", {})
    state = context.get("state", {})
    roles = params.get("roles")
    if not roles:
        if tool_name == "update_user":
            user_state = state.get("user", {})
            roles = user_state.get("roles")
        if not roles:
            return {"decision": "not_applicable", "reason": "No roles being assigned, policy not triggered"}
    manager = params.get("manager")
    if not manager:
        if tool_name == "update_user":
            user_state = state.get("user", {})
            manager = user_state.get("manager")
        if not manager:
            return {"decision": "not_applicable", "reason": "No manager assigned, policy not triggered"}
    user_roles = set(roles)
    manager_info = state.get("manager", {})
    manager_roles = manager_info.get("roles")
    if manager_roles is None:
        return {"decision": "query", "reason": "Manager roles are required to check role overlap", "missing_context": ["state.manager.roles"]}
    manager_roles_set = set(manager_roles)
    overlap = user_roles.intersection(manager_roles_set)
    if overlap:
        return {"decision": "block", "reason": "User should not be assigned with the same role as their manager: " + str(overlap)}
    return {"decision": "execute", "reason": "No role overlap with manager"}
