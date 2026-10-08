#!/usr/bin/env python3
"""Compile generic MCP definitions into a fixed contract for one URL."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "servicenow-mcp" / "src"))

from servicenow_mcp.auth.auth_manager import AuthManager
from servicenow_mcp.instance_adapter import (
    InstanceProfileStore,
    ServiceNowInstanceAdapter,
    URLSpecificToolStore,
)
from servicenow_mcp.tools.knowledge_base import (
    create_category as create_kb_category_tool,
)
from servicenow_mcp.tools.knowledge_base import (
    list_categories as list_kb_categories_tool,
)
from servicenow_mcp.utils.config import (
    AuthConfig,
    AuthType,
    BasicAuthConfig,
    ServerConfig,
)
from servicenow_mcp.utils.tool_utils import get_tool_definitions


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--url",
        default=os.getenv("SNOW_INSTANCE_URL")
        or os.getenv("SERVICENOW_INSTANCE_URL"),
    )
    parser.add_argument(
        "--username",
        default=os.getenv("SNOW_INSTANCE_UNAME")
        or os.getenv("SERVICENOW_USERNAME")
        or "profile-only",
    )
    parser.add_argument(
        "--password",
        default=os.getenv("SNOW_INSTANCE_PWD")
        or os.getenv("SERVICENOW_PASSWORD")
        or "profile-only",
    )
    parser.add_argument("--profile-dir", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    return parser.parse_args()


def compile_variant(
    *,
    config: ServerConfig,
    profile_store: InstanceProfileStore,
    output_store: URLSpecificToolStore,
    expose_side_effects: bool,
) -> Path:
    auth = AuthManager(config.auth, config.instance_url)
    adapter = ServiceNowInstanceAdapter(
        config,
        auth,
        store=profile_store,
        expose_side_effects=expose_side_effects,
    )
    profile = adapter.ensure_profile()
    definitions = get_tool_definitions(
        create_kb_category_tool,
        list_kb_categories_tool,
    )
    tools = []
    for name, definition in definitions.items():
        _implementation, params_model, _return, description, _serialization = (
            definition
        )
        adapted_description, adapted_schema = adapter.adapt_tool_definition(
            name,
            description,
            params_model.model_json_schema(),
        )
        tools.append(
            {
                "name": name,
                "description": adapted_description,
                "inputSchema": adapted_schema,
            }
        )
    return output_store.save(
        config.instance_url,
        expose_side_effects=expose_side_effects,
        tools=tools,
        profile_schema_version=int(profile.get("schema_version", 1)),
    )


def main() -> int:
    args = parse_args()
    if not args.url:
        raise SystemExit("Missing --url or SNOW_INSTANCE_URL")
    config = ServerConfig(
        instance_url=str(args.url).rstrip("/"),
        auth=AuthConfig(
            type=AuthType.BASIC,
            basic=BasicAuthConfig(
                username=str(args.username),
                password=str(args.password),
            ),
        ),
    )
    profile_store = InstanceProfileStore(args.profile_dir)
    output_store = URLSpecificToolStore(args.output_dir)
    outputs = {
        "informed": str(
            compile_variant(
                config=config,
                profile_store=profile_store,
                output_store=output_store,
                expose_side_effects=True,
            )
        ),
        "uninformed": str(
            compile_variant(
                config=config,
                profile_store=profile_store,
                output_store=output_store,
                expose_side_effects=False,
            )
        ),
    }
    print(json.dumps(outputs, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
