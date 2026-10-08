def evaluate(context):
    tool_name = context.get("tool_name", "")
    if tool_name not in ("transfer_asset", "update_asset", "update_hardware_asset"):
        return {"decision": "not_applicable", "reason": "Policy only applies to asset transfer/update tools"}
    params = context.get("parameters", {})
    state = context.get("state", {})
    asset = state.get("asset", {})
    if tool_name in ("update_asset", "update_hardware_asset"):
        new_location = params.get("location")
        if not new_location:
            return {"decision": "not_applicable", "reason": "No location change in update, policy not triggered"}
        current_location = asset.get("location")
        if new_location == current_location:
            return {"decision": "not_applicable", "reason": "Location not changing, policy not triggered"}
    asset_country = asset.get("country")
    if not asset_country:
        return {
            "decision": "not_applicable",
            "reason": "Asset is not observed to be US-based",
        }
    asset_country_upper = str(asset_country).strip().upper()
    if asset_country_upper not in ("US", "USA", "UNITED STATES"):
        return {"decision": "not_applicable", "reason": "Asset is not US-based, cross-country approval policy does not apply"}
    if tool_name == "transfer_asset":
        target_user = state.get("target_user", {})
        dest_country = target_user.get("country")
    else:
        dest_country = state.get("new_location_country")
    if not dest_country:
        return {"decision": "query", "reason": "Destination country is required to evaluate cross-country transfer policy", "missing_context": ["state.target_user.country", "state.new_location_country"]}
    dest_country_upper = str(dest_country).strip().upper()
    if dest_country_upper in ("US", "USA", "UNITED STATES"):
        return {"decision": "execute", "reason": "Transfer within US, no approval required"}
    if params.get("approval") or state.get("approval"):
        return {"decision": "execute", "reason": "Cross-country transfer approved"}
    return {"decision": "require_approval", "reason": "Moving a US-based asset to a different country requires approval first"}
