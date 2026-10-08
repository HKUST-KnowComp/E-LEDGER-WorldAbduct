def evaluate(context):
    tool_name = context.get("tool_name", "")
    if tool_name != "publish_article":
        return {"decision": "not_applicable", "reason": "Policy only applies to publish_article"}
    state = context.get("state", {})
    article = state.get("article", {})
    flagged = article.get("flagged")
    if flagged is None:
        return {"decision": "query", "reason": "Article flagged status is required", "missing_context": ["state.article.flagged"]}
    if flagged:
        return {"decision": "block", "reason": "Flagged articles should not be published"}
    return {"decision": "execute", "reason": "Article is not flagged, publication allowed"}
