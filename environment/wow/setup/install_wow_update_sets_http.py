#!/usr/bin/env python3
"""Install WoW ServiceNow update sets without a browser dependency.

The script uses the normal ServiceNow upload form for the XML transfer and the
official instance-local CI/CD Update Set API for preview/commit/progress.  It is
idempotent: a committed remote update set is skipped, while a loaded or
previewed set is resumed.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
SETUP_DIR = ROOT / "wow_bench" / "data" / "setup_files"
UPDATE_SETS = {
    "EWM-World": SETUP_DIR / "world_of_workflows.xml",
    "PublishArticleAPI": SETUP_DIR / "publish_article_api.xml",
    "RefTableAPI": SETUP_DIR / "ref_table_update2.xml",
    "ACLOverrides": SETUP_DIR / "acl_overrides.xml",
}
DEFAULT_REPORT = ROOT.parents[1] / "log" / "wow" / "setup" / "wow_update_set_installation.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_input_value(page: str, name: str) -> str:
    match = re.search(
        (
            r"<input(?=[^>]*name=[\"']"
            + re.escape(name)
            + r"[\"'])[^>]*>"
        ),
        page,
        re.IGNORECASE,
    )
    if not match:
        raise RuntimeError(f"Upload form input {name!r} was not found.")
    value = re.search(r"value=[\"']([^\"']*)", match.group(0), re.IGNORECASE)
    return html.unescape(value.group(1)) if value else ""


class UpdateSetInstaller:
    def __init__(
        self,
        *,
        url: str,
        username: str,
        password: str,
        timeout: float,
        poll_seconds: float,
    ):
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.poll_seconds = poll_seconds
        self.username = username
        self.password = password
        self.ui = requests.Session()
        login = self.ui.post(
            f"{self.url}/login.do",
            data={
                "user_name": username,
                "user_password": password,
                "sys_action": "sysverb_login",
            },
            timeout=timeout,
            allow_redirects=True,
        )
        login.raise_for_status()
        self.api = requests.Session()
        self.api.auth = (username, password)
        self.api.headers.update(
            {"Accept": "application/json", "Content-Type": "application/json"}
        )

    def find(self, name: str) -> dict[str, Any] | None:
        response = self.api.get(
            f"{self.url}/api/now/table/sys_remote_update_set",
            params={
                "sysparm_query": f"name={name}^ORDERBYDESCsys_created_on",
                "sysparm_fields": "sys_id,name,state,sys_created_on",
                "sysparm_limit": 1,
                "sysparm_display_value": "false",
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        values = response.json().get("result", [])
        return values[0] if values else None

    def upload(self, *, path: Path, name: str) -> dict[str, Any]:
        page = self.ui.get(
            (
                f"{self.url}/upload.do?sysparm_target=sys_remote_update_set"
                "&sysparm_referring_url=sys_remote_update_set_list.do"
            ),
            timeout=self.timeout,
        )
        page.raise_for_status()
        form = {
            key: _extract_input_value(page.text, key)
            for key in [
                "sysparm_ck",
                "sysparm_upload_prefix",
                "sysparm_referring_url",
                "sysparm_target",
            ]
        }
        with path.open("rb") as update_set:
            response = self.ui.post(
                f"{self.url}/sys_upload.do",
                data=form,
                files={
                    "attachFile": (
                        path.name,
                        update_set,
                        "text/xml",
                    )
                },
                timeout=max(self.timeout, 180),
                allow_redirects=True,
            )
        response.raise_for_status()
        deadline = time.monotonic() + max(self.timeout, 180)
        while time.monotonic() < deadline:
            record = self.find(name)
            if record:
                return record
            time.sleep(self.poll_seconds)
        raise RuntimeError(f"Uploaded update set {name!r} was not discovered.")

    def _wait_progress(self, progress_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + max(self.timeout * 4, 600)
        last: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            response = self.api.get(
                f"{self.url}/api/sn_cicd/progress/{progress_id}",
                timeout=self.timeout,
            )
            response.raise_for_status()
            result = response.json().get("result", {})
            last = result
            if str(result.get("status")) not in {"0", "1"}:
                return result
            if result.get("percent_complete") == 100:
                return result
            time.sleep(self.poll_seconds)
        raise RuntimeError(
            f"CI/CD progress {progress_id} timed out; last={last}"
        )

    def _start(self, action: str, sys_id: str) -> dict[str, Any]:
        response = self.api.post(
            f"{self.url}/api/sn_cicd/update_set/{action}/{sys_id}",
            json={},
            timeout=max(self.timeout, 180),
        )
        response.raise_for_status()
        result = response.json().get("result", {})
        progress_id = result.get("links", {}).get("progress", {}).get("id")
        if not progress_id:
            if str(result.get("status")) == "2":
                return result
            raise RuntimeError(
                f"{action} did not return a progress id: {result}"
            )
        completed = self._wait_progress(progress_id)
        # Some instance versions return status=1 ("Running") together with
        # percent_complete=100 after the async operation has actually
        # finished. Treat a completed progress percentage as terminal.
        if (
            str(completed.get("status")) != "2"
            and completed.get("percent_complete") != 100
        ):
            raise RuntimeError(f"{action} failed: {completed}")
        return completed

    def install(self, *, name: str, path: Path) -> dict[str, Any]:
        started_at = _now()
        record = self.find(name)
        if record and record.get("state") == "committed":
            return {
                "name": name,
                "path": str(path),
                "status": "already_committed",
                "remote_update_set": record,
                "started_at": started_at,
                "completed_at": _now(),
            }
        if not record:
            record = self.upload(path=path, name=name)
        preview = None
        if record.get("state") == "loaded":
            preview = self._start("preview", record["sys_id"])
            record = self.find(name) or record
        commit = None
        if record.get("state") != "committed":
            commit = self._start("commit", record["sys_id"])
            record = self.find(name) or record
        if record.get("state") != "committed":
            raise RuntimeError(
                f"Update set {name!r} did not reach committed state: {record}"
            )
        return {
            "name": name,
            "path": str(path),
            "status": "committed",
            "remote_update_set": record,
            "preview": preview,
            "commit": commit,
            "started_at": started_at,
            "completed_at": _now(),
        }


def main() -> None:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(
        description="Install WoW update sets via HTTP and CI/CD APIs."
    )
    parser.add_argument(
        "names",
        nargs="*",
        choices=sorted(UPDATE_SETS),
        default=["EWM-World", "PublishArticleAPI"],
    )
    parser.add_argument("--timeout", type=float, default=90.0)
    parser.add_argument("--poll-seconds", type=float, default=3.0)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()

    installer = UpdateSetInstaller(
        url=os.environ["SNOW_INSTANCE_URL"],
        username=os.environ["SNOW_INSTANCE_UNAME"],
        password=os.environ["SNOW_INSTANCE_PWD"],
        timeout=args.timeout,
        poll_seconds=args.poll_seconds,
    )
    report = {
        "generated_at": _now(),
        "instance": os.environ["SNOW_INSTANCE_URL"].split("//", 1)[-1],
        "credentials_persisted": False,
        "results": [],
    }
    for name in args.names:
        report["results"].append(
            installer.install(name=name, path=UPDATE_SETS[name])
        )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
