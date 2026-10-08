#!/usr/bin/env python3
"""Discover and persist a credential-free ServiceNow instance profile."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "servicenow-mcp" / "src"))

from servicenow_mcp.auth.auth_manager import AuthManager
from servicenow_mcp.instance_adapter import (
    InstanceProfileStore,
    ServiceNowInstanceAdapter,
)
from servicenow_mcp.utils.config import (
    AuthConfig,
    AuthType,
    BasicAuthConfig,
    ServerConfig,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Read effective Data Lookup, metadata, and Business Rule behavior "
            "from a ServiceNow URL and write its MCP adaptation profile."
        )
    )
    parser.add_argument(
        "--url",
        default=os.getenv("SNOW_INSTANCE_URL")
        or os.getenv("SERVICENOW_INSTANCE_URL"),
    )
    parser.add_argument(
        "--username",
        default=os.getenv("SNOW_INSTANCE_UNAME")
        or os.getenv("SERVICENOW_USERNAME"),
    )
    parser.add_argument(
        "--password",
        default=os.getenv("SNOW_INSTANCE_PWD")
        or os.getenv("SERVICENOW_PASSWORD"),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help=(
            "Profile directory. Defaults to SERVICENOW_INSTANCE_PROFILE_DIR "
            "or the servicenow-mcp/instance_profiles directory."
        ),
    )
    parser.add_argument(
        "--skip-tool-compilation",
        action="store_true",
        help="Refresh only the profile, without rebuilding URL-specific tools.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    missing = [
        name
        for name, value in (
            ("url", args.url),
            ("username", args.username),
            ("password", args.password),
        )
        if not value
    ]
    if missing:
        raise SystemExit(f"Missing required connection values: {', '.join(missing)}")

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
    store = InstanceProfileStore(args.output_dir)
    adapter = ServiceNowInstanceAdapter(
        config,
        AuthManager(config.auth, config.instance_url),
        store=store,
    )
    profile = adapter.refresh_profile()
    path = store.path_for(config.instance_url)
    summary = {
        "instance_host": profile["instance_host"],
        "profile_path": str(path),
        "priority_tables": sorted(
            profile.get("derived_rules", {}).get("priority", {})
        ),
        "asset_assignment_rules": len(
            profile.get("known_side_effects", {})
            .get("assignment", {})
            .get("rules", [])
        ),
        "discovery_errors": profile.get("discovery_errors", []),
    }
    print(json.dumps(summary, indent=2))
    if not args.skip_tool_compilation:
        compiler = Path(__file__).with_name(
            "compile_url_specific_mcp_tools.py"
        )
        command = [
            sys.executable,
            str(compiler),
            "--url",
            config.instance_url,
            "--username",
            str(args.username),
            "--password",
            str(args.password),
        ]
        if args.output_dir is not None:
            command.extend(["--profile-dir", str(args.output_dir)])
        subprocess.run(command, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
