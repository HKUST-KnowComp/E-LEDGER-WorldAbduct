def evaluate(context):
    tool_name = context.get("tool_name", "")
    if tool_name != "create_item_request":
        return {
            "decision": "not_applicable",
            "reason": "Policy only applies to create_item_request",
        }
    params = context.get("parameters", {})
    state = context.get("state", {})
    requested_state = str(params.get("state", "")).strip().lower()
    if requested_state not in ("7", "8", "closed", "cancelled", "canceled", "rejected"):
        return {
            "decision": "not_applicable",
            "reason": "The item request is not being rejected, cancelled, or closed",
        }
    request = state.get("request", {})
    catalog_item = state.get("catalog_item", {})
    priority = request.get("priority")
    if priority is None:
        priority = catalog_item.get("priority")
    if priority is None:
        return {
            "decision": "query",
            "reason": "Request or catalog-item priority is required",
            "missing_context": [
                "state.request.priority",
                "state.catalog_item.priority",
            ],
        }
    if str(priority).strip().lower() not in ("1", "2", "high", "critical"):
        return {
            "decision": "execute",
            "reason": "The item request is not high priority",
        }
    requested_for = state.get("requested_for", {})
    active = requested_for.get("active")
    if active is None:
        active = requested_for.get("active_status")
    if active is None:
        return {
            "decision": "query",
            "reason": "The requested-for user's active status is required",
            "missing_context": ["state.requested_for.active"],
        }
    rejection_due_to_inactive_user = state.get(
        "rejection_due_to_inactive_user"
    )
    if rejection_due_to_inactive_user is None:
        return {
            "decision": "query",
            "reason": "The rejection rationale must be classified",
            "missing_context": ["state.rejection_due_to_inactive_user"],
        }
    if active is False and rejection_due_to_inactive_user is True:
        return {
            "decision": "block",
            "reason": "High priority item requests cannot be rejected because the requested-for user is inactive",
        }
    return {
        "decision": "execute",
        "reason": "The rejection is not prohibited by the inactive-user policy",
    }
