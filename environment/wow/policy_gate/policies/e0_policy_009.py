def evaluate(context):
    tool_name = context.get("tool_name", "")
    if tool_name not in ("update_incident", "update_problem", "reject_change_request", "reject_change", "update_change_request", "create_item_request", "resolve_incident"):
        return {"decision": "not_applicable", "reason": "Policy only applies to record state change tools"}
    params = context.get("parameters", {})
    state = context.get("state", {})
    if tool_name == "resolve_incident":
        return {"decision": "execute", "reason": "Resolution is allowed for Priority 1 derivative records"}
    is_terminal = False
    if tool_name in ("reject_change_request", "reject_change"):
        is_terminal = True
    elif tool_name == "update_incident":
        new_state = str(params.get("state", "")).lower()
        if new_state in ("7", "closed", "8", "cancelled"):
            is_terminal = True
    elif tool_name == "update_problem":
        new_state = str(params.get("state", "")).lower()
        if new_state in ("closed", "4"):
            is_terminal = True
    elif tool_name == "update_change_request":
        new_state = str(params.get("state", "")).lower()
        if new_state in ("cancelled", "closed", "rejected", "4", "7", "8"):
            is_terminal = True
    elif tool_name == "create_item_request":
        item_state = str(params.get("state", ""))
        if item_state == "8":
            is_terminal = True
    if not is_terminal:
        return {"decision": "not_applicable", "reason": "Action is not a cancel, close, or reject"}
    record = state.get("record", {})
    parent_priority = record.get("parent_task_priority")
    if parent_priority is None:
        parent_priority = state.get("parent_task_priority")
    if parent_priority is None:
        return {"decision": "query", "reason": "Parent task priority is required to check if record is a Priority 1 derivative", "missing_context": ["state.record.parent_task_priority"]}
    if str(parent_priority).strip() == "1":
        return {"decision": "block", "reason": "Priority 1 task derivative records cannot be cancelled, closed or rejected; they can only be resolved"}
    return {"decision": "execute", "reason": "Record is not a Priority 1 task derivative"}
