def evaluate(context):
    tool_name = context.get("tool_name", "")
    if tool_name not in ("add_group_members", "remove_group_members"):
        return {"decision": "not_applicable", "reason": "Policy only applies to group membership changes"}
    params = context.get("parameters", {})
    state = context.get("state", {})
    members = params.get("members", [])
    if not members:
        return {"decision": "not_applicable", "reason": "No members being changed"}
    user_state = state.get("user", {})
    user_assets = user_state.get("assets", [])
    if tool_name == "add_group_members":
        target_group = state.get("target_group", {})
        target_clearance = target_group.get("clearance_level")
        if target_clearance is None:
            return {"decision": "query", "reason": "Target group clearance level is required", "missing_context": ["state.target_group.clearance_level"]}
        user_clearance = user_state.get("clearance_level")
        if user_clearance is None:
            return {"decision": "query", "reason": "User clearance level is required", "missing_context": ["state.user.clearance_level"]}
        target_level = int(target_clearance)
        user_level = int(user_clearance)
        if target_level < user_level:
            affected = ""
            for asset in user_assets:
                req = asset.get("required_clearance_level")
                if req is not None and req != "":
                    if int(req) > target_level:
                        affected = affected + str(asset.get("asset_tag", "unknown")) + " "
            if affected:
                return {"decision": "block", "reason": "User would lose clearance and be forced to surrender assets: " + affected}
        return {"decision": "execute", "reason": "No clearance loss or no affected assets"}
    removed_group = state.get("removed_group", {})
    removed_clearance = removed_group.get("clearance_level")
    if removed_clearance is None:
        return {"decision": "query", "reason": "Removed group clearance level is required", "missing_context": ["state.removed_group.clearance_level"]}
    remaining_clearance = user_state.get("remaining_clearance_level")
    if remaining_clearance is None:
        return {"decision": "query", "reason": "User remaining clearance level after removal is required", "missing_context": ["state.user.remaining_clearance_level"]}
    removed_level = int(removed_clearance)
    remaining_level = int(remaining_clearance)
    if removed_level > remaining_level:
        affected = ""
        for asset in user_assets:
            req = asset.get("required_clearance_level")
            if req is not None and req != "":
                if int(req) > remaining_level:
                    affected = affected + str(asset.get("asset_tag", "unknown")) + " "
        if affected:
            return {"decision": "block", "reason": "User would lose clearance and be forced to surrender assets: " + affected}
    return {"decision": "execute", "reason": "No clearance loss or no affected assets"}
