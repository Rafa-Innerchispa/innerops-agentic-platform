# Evolution — autenticación durable operador Bedrock (Intel)

## Proveedor efectivo

- Perfil: `innerchispa-msp` en `~/.aws/config`
- Mecanismo: `credential_process` → `~/.config/inneros-msp/operator_credential_process.py`
- Origen: claves IAM del usuario `inneros-msp-operator` solo en `~/.config/inneros-msp/operator-static.ini` (0600)
- Renovación: `sts:GetSessionToken` (3600 s) en cada refresh del SDK; **no** copia de caché AMD

## Comprobaciones

```bash
python3 -c "import boto3; s=boto3.Session(profile_name='innerchispa-msp'); c=s.get_credentials(); print(c.method, bool(c.get_frozen_credentials().token))"
/home/rlopez/innerops-agentic-platform/worktrees/inneros-autonomous-msp-evolution/scripts/evolution_aws_auth_watch.py
```

Timer usuario: `inneros-evolution-aws-auth-watch.timer` (cada 8 min). Borra `AWS_AUTH_READY` si el probe STS falla.

## MFA vs sesión

- **Operador Evolution:** no usa `inneros-msp-deployer-login`; no requiere MFA en cada hora si `GetSessionToken` sigue autorizado para el usuario operador.
- **MSP deployer/consumer:** cadena separada con MFA &lt; 900 s al `AssumeRole`; ver `AWS_MSP_TEMPORARY_DEPLOYER_PROFILE.md`.

## Instalación (sin secretos en Git)

```bash
install -m 700 platform/scripts/aws_evolution_operator_credentials.py ~/.config/inneros-msp/operator_credential_process.py
```

Añadir en `[profile innerchispa-msp]`:

```ini
credential_process = /usr/bin/python3 /home/rlopez/.config/inneros-msp/operator_credential_process.py
```

No commitear `operator-static.ini`.