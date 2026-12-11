#!/usr/bin/env python3
"""Install to ~/.config/inneros-msp/operator_credential_process.py for Evolution Bedrock."""
from __future__ import annotations

import configparser
import json
import sys
from pathlib import Path

import boto3
from botocore.config import Config

HOME = Path.home()
CREDS = HOME / ".config" / "inneros-msp" / "operator-static.ini"
ACCOUNT = "202111353246"
OPERATOR_ARN = f"arn:aws:iam::{ACCOUNT}:user/inneros-msp-operator"
SECTION = "innerchispa-msp"
REGION = "us-east-1"


def _load_operator_keys() -> tuple[str, str]:
    if not CREDS.is_file() or CREDS.is_symlink():
        raise RuntimeError("operator_credentials_missing")
    parser = configparser.RawConfigParser()
    parser.read(CREDS, encoding="utf-8")
    if not parser.has_section(SECTION):
        raise RuntimeError("operator_section_missing")
    access = parser.get(SECTION, "aws_access_key_id", fallback="").strip()
    secret = parser.get(SECTION, "aws_secret_access_key", fallback="").strip()
    if not access.startswith("AKIA") or len(secret) < 20:
        raise RuntimeError("operator_static_keys_invalid")
    return access, secret


def main() -> int:
    try:
        access, secret = _load_operator_keys()
        cfg = Config(connect_timeout=5, read_timeout=10, retries={"total_max_attempts": 1})
        session = boto3.Session(
            aws_access_key_id=access,
            aws_secret_access_key=secret,
            region_name=REGION,
        )
        sts = session.client("sts", config=cfg)
        if sts.get_caller_identity().get("Arn") != OPERATOR_ARN:
            raise RuntimeError("operator_identity_mismatch")
        token = sts.get_session_token(DurationSeconds=3600)["Credentials"]
        payload = {
            "Version": 1,
            "AccessKeyId": token["AccessKeyId"],
            "SecretAccessKey": token["SecretAccessKey"],
            "SessionToken": token["SessionToken"],
            "Expiration": token["Expiration"].isoformat().replace("+00:00", "Z"),
        }
        print(json.dumps(payload))
        return 0
    except Exception as exc:
        name = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        print("InnerOS Evolution operator profile unavailable: " + name, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())