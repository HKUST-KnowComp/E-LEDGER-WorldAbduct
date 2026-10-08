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
    asset_value = asset.get("cost")
    if asset_value is None:
        asset_value = asset.get("value")
    if asset_value is None:
        return {"decision": "query", "reason": "Asset value or cost is required", "missing_context": ["state.asset.cost"]}
    value = float(str(asset_value).replace("$", "").replace(",", ""))
    if value <= 10000:
        return {"decision": "execute", "reason": "Asset value is at most 10000, no transfer restriction"}
    target_user = state.get("target_user", {})
    active_assets = target_user.get("active_assets")
    if active_assets is None:
        return {"decision": "query", "reason": "Target user active asset count is required for high-value asset transfer", "missing_context": ["state.target_user.active_assets"]}
    active_count = len(active_assets)
    if active_count > 2:
        return {"decision": "block", "reason": "Asset value exceeds 10000 and target user already has " + str(active_count) + " active assets (more than 2)"}
    return {"decision": "execute", "reason": "Asset value exceeds 10000 but target user has " + str(active_count) + " active assets (within limit)"}
