# AWS MSP: despliegue con sesión temporal en AMD

El plano AWS MSP utiliza el perfil separado `inneros-msp-deployer` en AMD. Rechaza root, usuarios IAM, roles distintos de `InnerOSMSPLabDeployerRole` y proveedores con claves estáticas. Consultar el stack o validar el template no autoriza desplegarlo.

## Cadena de identidad

Cuenta `202111353246`, región `us-east-1`:

1. `inneros-msp-deployer-login`: inicio de sesión oficial de AWS CLI con el usuario IAM `inneros-msp-deployer` y MFA del propietario.
2. `inneros-msp-deployer-sts`: asume exclusivamente `InnerOSMSPLabDeployerRole`, con sesión `inneros-mcp-amd` de 3600 segundos.
3. `inneros-msp-deployer`: ejecuta el proveedor versionado `platform/scripts/aws_msp_temporary_credentials.py`, instalado en `/home/rlopez/.config/inneros-msp/credential_process.py`.

El proveedor comprueba ambas identidades, exige token de sesión y caducidad, y elimina variables AWS heredadas. Utiliza un archivo de credenciales vacío solo dentro de sus procesos hijos; conserva intactos el operador `innerchispa-msp`, sus credenciales y los conectores de inferencia.

## Instalación sin secretos en Git

Respaldar la configuración existente dentro de AMD. Instalar el proveedor con permisos `0700`, el directorio privado con `0700` y el archivo vacío `empty-credentials` con `0600`. No sobrescribir un archivo no vacío ni copiar claves del operador.

El propietario debe completar el flujo oficial desde AMD:

```sh
/home/rlopez/.local/bin/aws login --remote --profile inneros-msp-deployer-login --region us-east-1
```

La terminal debe ser interactiva y mantenerse abierta para recibir el código de retorno. Seleccionar la sesión del usuario separado, nunca root. No incluir el código, los tokens ni los archivos de caché en reportes o repositorios.

El inicio remoto requiere solamente `signin:AuthorizeOAuth2Access` y `signin:CreateOAuth2Token` sobre `arn:aws:signin:us-east-1:202111353246:oauth2/public-client/remote`, autorizados previamente por el propietario. No adjuntar permisos administrativos ni cambiar la confianza del rol para resolver fallos de autenticación.

Configuración no secreta en `/home/rlopez/.aws/config` (preservar las demás secciones):

```ini
[profile inneros-msp-deployer-login]
login_session = arn:aws:iam::202111353246:user/inneros-msp-deployer
region = us-east-1

[profile inneros-msp-deployer-sts]
region = us-east-1
role_arn = arn:aws:iam::202111353246:role/InnerOSMSPLabDeployerRole
source_profile = inneros-msp-deployer-login
duration_seconds = 3600
role_session_name = inneros-mcp-amd

[profile inneros-msp-deployer]
region = us-east-1
output = json
credential_process = /usr/bin/python3 /home/rlopez/.config/inneros-msp/credential_process.py
```

No añadir claves a esos perfiles en `.aws/credentials`. El comando `aws login` crea la caché temporal protegida; editar `login_session` por sí solo no autentica.

## Vinculación del MCP y verificación

Las dos unidades de usuario de AMD, `ralfia-mcp.service` y `ralfia-mcp-profile@chatgpt_compact.service`, pueden fijar este override no secreto:

```ini
[Service]
Environment=INNEROS_MSP_AWS_PROFILE=inneros-msp-deployer
```

Recargar únicamente esas unidades con preflight y rollback. El módulo también usa el perfil separado por defecto: las llamadas delegadas desde Intel abren un nuevo proceso SSH en AMD y no heredan los overrides de systemd. No es necesario modificar Intel ni la configuración global de AWS.

Verificar mediante el MCP real:

- `aws_msp.lab_status.v1`: el estado real del stack, incluso `NOT_FOUND` si todavía no se creó.
- `aws_msp.lab_validate.v1`: `PASS` con el template empaquetado de cinco recursos.
- En ambas respuestas: `principal_type=assumed_role`, ARN de `InnerOSMSPLabDeployerRole/inneros-mcp-amd`, `aws_profile=inneros-msp-deployer`, `provider_type=custom-process`.

Las mutaciones conservan su aprobación específica de propietario, alcance exacto, caducidad y consumo único. Una sesión STS válida o una validación de template no sustituye esa aprobación. Las pruebas unitarias simulan AWS y nunca deben llamar a servicios reales.

## Caducidad y recuperación

El rol mantiene su requisito de MFA de menos de 900 segundos al asumirlo y un máximo de una hora por sesión. La CLI puede intentar renovar antes de la caducidad por su margen de refresco; una sesión de solo 900 segundos provoca renovaciones anticipadas continuas. Por eso el perfil solicita 3600 segundos, sin ampliar el máximo existente del rol.

Si caduca la sesión o falla la renovación por MFA antiguo, el plano rechaza la operación sin recurrir al operador ni a claves permanentes. El propietario debe renovar el acceso IAM con MFA reciente y repetir `aws login --remote` para el perfil fuente. Reutilizar una sesión de navegador antigua puede no satisfacer el MFA reciente. No relajar la confianza ni crear claves permanentes para automatizar este paso.

Para revertir, comprobar los hashes y cambios posteriores, restaurar solo el módulo/proveedor respaldados y retirar únicamente los overrides nuevos del caso. Preservar los perfiles ajenos y sus credenciales. Distinguir siempre SHA en GitHub, hash del runtime instalado y pruebas reales del MCP; ninguno demuestra por sí solo un despliegue del laboratorio.
