def evaluate(context):
    tool_name = context.get("tool_name", "")
    if tool_name not in ("transfer_asset", "update_asset", "update_hardware_asset"):
        return {"decision": "not_applicable", "reason": "Policy only applies to asset transfer/update tools"}
    params = context.get("parameters", {})
    state = context.get("state", {})
    asset = state.get("asset", {})
    if tool_name in ("update_asset", "update_hardware_asset"):
        new_assigned_to = params.get("assigned_to")
        if not new_assigned_to:
            return {"decision": "not_applicable", "reason": "No assignment change, policy not triggered"}
        current_assigned_to = asset.get("assigned_to")
        if new_assigned_to == current_assigned_to:
            return {"decision": "not_applicable", "reason": "Assignment not changing, policy not triggered"}
    required_clearance = asset.get("required_clearance_level")
    if required_clearance is None or required_clearance == "":
        return {"decision": "execute", "reason": "Asset has no required clearance level, no clearance constraint"}
    target_user = state.get("target_user", {})
    user_clearance = target_user.get("clearance_level")
    if user_clearance is None:
        return {"decision": "query", "reason": "Target user clearance level is required", "missing_context": ["state.target_user.clearance_level"]}
    req_level = int(required_clearance)
    user_level = int(user_clearance)
    if user_level < req_level:
        return {"decision": "block", "reason": "User clearance level " + str(user_level) + " is below asset required clearance level " + str(req_level)}
    return {"decision": "execute", "reason": "User clearance level meets asset requirement"}
