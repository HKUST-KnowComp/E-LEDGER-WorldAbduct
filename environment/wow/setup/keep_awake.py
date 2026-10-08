#!/usr/bin/env python3
"""Keep an awake ServiceNow PDI active with a low-rate read-only request."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import random
import signal
import sys
import tempfile
import threading
from urllib.parse import urlsplit

import requests
from dotenv import load_dotenv


DEFAULT_INTERVAL_SECONDS = 20 * 60
MIN_INTERVAL_SECONDS = 5 * 60
DEFAULT_TIMEOUT_SECONDS = 30
MAX_JITTER_SECONDS = 60

LOGGER = logging.getLogger("servicenow_keepalive")
STOP_EVENT = threading.Event()


def parse_args() -> argparse.Namespace:
    project_dir = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description=(
            "Periodically issue one authenticated, read-only request to a ServiceNow "
            "instance. This can reduce short-term PDI hibernation while an experiment runs."
        )
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=project_dir / ".env",
        help="dotenv file containing SNOW_INSTANCE_URL, SNOW_INSTANCE_UNAME, and SNOW_INSTANCE_PWD",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=DEFAULT_INTERVAL_SECONDS,
        help=f"seconds between requests (minimum {MIN_INTERVAL_SECONDS})",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="request timeout in seconds",
    )
    parser.add_argument("--once", action="store_true", help="make one request and exit")
    parser.add_argument(
        "--log-file",
        type=Path,
        help="optional rotating log file (1 MiB, two backups); logs never contain credentials",
    )
    args = parser.parse_args()

    if not args.once and args.interval < MIN_INTERVAL_SECONDS:
        parser.error(f"--interval must be at least {MIN_INTERVAL_SECONDS} seconds")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    return args


def configure_logging(log_file: Path | None) -> None:
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    LOGGER.addHandler(stream_handler)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=1024 * 1024,
            backupCount=2,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        LOGGER.addHandler(file_handler)

    LOGGER.setLevel(logging.INFO)


def load_config(env_file: Path) -> tuple[str, tuple[str, str]]:
    if not env_file.is_file():
        raise ValueError(f"Environment file does not exist: {env_file}")

    # The explicitly selected file is authoritative for this standalone process.
    load_dotenv(env_file, override=True)
    instance_url = os.getenv("SNOW_INSTANCE_URL", "").strip().rstrip("/")
    username = os.getenv("SNOW_INSTANCE_UNAME", "").strip()
    password = os.getenv("SNOW_INSTANCE_PWD", "")

    missing = [
        name
        for name, value in (
            ("SNOW_INSTANCE_URL", instance_url),
            ("SNOW_INSTANCE_UNAME", username),
            ("SNOW_INSTANCE_PWD", password),
        )
        if not value
    ]
    if missing:
        raise ValueError(f"Missing required values in {env_file}: {', '.join(missing)}")

    parsed = urlsplit(instance_url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("SNOW_INSTANCE_URL must be an HTTPS URL without embedded credentials")

    return instance_url, (username, password)


def acquire_instance_lock(instance_url: str):
    lock_key = hashlib.sha256(instance_url.encode("utf-8")).hexdigest()[:12]
    lock_path = Path(tempfile.gettempdir()) / f"servicenow-keepalive-{os.getuid()}-{lock_key}.lock"
    lock_file = lock_path.open("w", encoding="ascii")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        lock_file.close()
        raise RuntimeError("A keepalive process is already running for this instance") from error
    lock_file.write(f"{os.getpid()}\n")
    lock_file.flush()
    return lock_file


def probe_instance(
    session: requests.Session,
    instance_url: str,
    timeout_seconds: int,
) -> bool:
    endpoint = f"{instance_url}/api/now/table/sys_properties"
    try:
        response = session.get(
            endpoint,
            params={
                "sysparm_limit": "1",
                "sysparm_fields": "sys_id",
                "sysparm_exclude_reference_link": "true",
            },
            timeout=(10, timeout_seconds),
        )
    except requests.RequestException as error:
        LOGGER.warning("Keepalive request failed: %s", error.__class__.__name__)
        return False

    content_type = response.headers.get("Content-Type", "").lower()
    if response.status_code == 200 and "application/json" in content_type:
        LOGGER.info("Keepalive succeeded (HTTP 200)")
        return True

    body_prefix = response.text[:4096].lower()
    if "hibernat" in body_prefix:
        LOGGER.warning("The PDI is hibernating; wake it from the Developer Site")
    elif response.status_code in (401, 403):
        LOGGER.error("Authentication failed (HTTP %s); check the instance credentials", response.status_code)
    else:
        LOGGER.warning(
            "Unexpected response (HTTP %s, content type %s)",
            response.status_code,
            content_type or "unknown",
        )
    return False


def install_signal_handlers() -> None:
    def request_stop(signum, _frame) -> None:
        LOGGER.info("Received signal %s; stopping", signum)
        STOP_EVENT.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)


def main() -> int:
    args = parse_args()
    configure_logging(args.log_file)

    try:
        instance_url, credentials = load_config(args.env_file)
        lock_file = acquire_instance_lock(instance_url)
    except (OSError, RuntimeError, ValueError) as error:
        LOGGER.error("%s", error)
        return 2

    hostname = urlsplit(instance_url).hostname
    session = requests.Session()
    session.auth = credentials
    session.headers.update(
        {
            "Accept": "application/json",
            "User-Agent": "world-of-workflows-pdi-keepalive/1.0",
        }
    )

    try:
        LOGGER.info("Monitoring %s with a read-only request", hostname)
        if args.once:
            return 0 if probe_instance(session, instance_url, args.timeout) else 1

        install_signal_handlers()
        while not STOP_EVENT.is_set():
            probe_instance(session, instance_url, args.timeout)
            jitter = random.uniform(-MAX_JITTER_SECONDS, MAX_JITTER_SECONDS)
            wait_seconds = max(MIN_INTERVAL_SECONDS, args.interval + jitter)
            LOGGER.info("Next request in about %.0f minutes", wait_seconds / 60)
            STOP_EVENT.wait(wait_seconds)
        return 0
    finally:
        session.close()
        lock_file.close()


if __name__ == "__main__":
    sys.exit(main())
