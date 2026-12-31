#!/usr/bin/env python3
"""credential_process for inneros-msp-consumer — InnerOSMSPLabConsumerRole only."""
import configparser
import json
import os
from pathlib import Path
import subprocess
import sys

AWS = "/home/rlopez/.local/bin/aws"
HOME_DIR = Path("/home/rlopez")
CONFIG = HOME_DIR / ".aws/config"
EMPTY_KEYS = HOME_DIR / ".config/inneros-msp/empty-credentials"
SOURCE = "inneros-msp-deployer-login"
ROLE_PROFILE = "inneros-msp-consumer-sts"
ACCOUNT = "202111353246"
USER_ARN = f"arn:aws:iam::{ACCOUNT}:user/inneros-msp-deployer"
ROLE_ARN = f"arn:aws:iam::{ACCOUNT}:role/InnerOSMSPLabConsumerRole"
ROLE_PREFIX = f"arn:aws:sts::{ACCOUNT}:assumed-role/InnerOSMSPLabConsumerRole/"


def checked_profile() -> bool:
    cfg = configparser.RawConfigParser()
    cfg.read(CONFIG)
    source = cfg[f"profile {SOURCE}"]
    role = cfg[f"profile {ROLE_PROFILE}"]
    if source.get("login_session") != USER_ARN:
        raise RuntimeError("owner_deployer_login_required")
    if role.get("role_arn") != ROLE_ARN or role.get("source_profile") != SOURCE:
        raise RuntimeError("consumer_role_configuration_mismatch")
    if role.get("duration_seconds") != "3600":
        raise RuntimeError("consumer_role_duration_mismatch")
    return True


def environment() -> dict[str, str]:
    env = dict(os.environ)
    for key in list(env):
        if key.startswith("AWS_"):
            env.pop(key)
    env.update(
        {
            "HOME": str(HOME_DIR),
            "AWS_CONFIG_FILE": str(CONFIG),
            "AWS_SHARED_CREDENTIALS_FILE": str(EMPTY_KEYS),
            "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_PAGER": "",
            "AWS_CLI_AUTO_PROMPT": "off",
            "AWS_DEFAULT_REGION": "us-east-1",
        }
    )
    return env


def aws_json(profile: str, *args: str) -> dict:
    result = subprocess.run(
        [AWS, "--profile", profile, "--region", "us-east-1", "--output", "json", "--no-cli-pager", *args],
        capture_output=True,
        text=True,
        env=environment(),
        timeout=45,
    )
    if result.returncode:
        raise RuntimeError("consumer_temporary_session_unavailable")
    return json.loads(result.stdout)


def credentials() -> dict[str, str]:
    checked_profile()
    source = aws_json(SOURCE, "sts", "get-caller-identity")
    if source.get("Account") != ACCOUNT or source.get("Arn") != USER_ARN:
        raise RuntimeError("source_identity_mismatch")
    role = aws_json(ROLE_PROFILE, "sts", "get-caller-identity")
    if role.get("Account") != ACCOUNT or not str(role.get("Arn", "")).startswith(ROLE_PREFIX):
        raise RuntimeError("consumer_assumed_role_identity_mismatch")
    output = aws_json(ROLE_PROFILE, "configure", "export-credentials", "--format", "process")
    if output.get("Version") != 1 or not all(output.get(k) for k in ("AccessKeyId", "SecretAccessKey", "SessionToken", "Expiration")):
        raise RuntimeError("consumer_temporary_credentials_incomplete")
    return {k: output[k] for k in ("Version", "AccessKeyId", "SecretAccessKey", "SessionToken", "Expiration")}


def main() -> int:
    try:
        result = credentials()
    except Exception as exc:
        reason = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        print("InnerOS MSP consumer profile unavailable: " + reason, file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())