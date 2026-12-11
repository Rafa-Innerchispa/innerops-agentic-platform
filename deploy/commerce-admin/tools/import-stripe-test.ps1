Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$ErrorActionPreference = 'Stop'
$form = New-Object Windows.Forms.Form
$form.Text = 'InnerChispa · Conectar Stripe de pruebas'
$form.ClientSize = New-Object Drawing.Size(620,385)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.Font = New-Object Drawing.Font('Segoe UI',10)
$label = New-Object Windows.Forms.Label
$label.SetBounds(24,20,570,165)
$label.Text = "Introduce una clave RESTRINGIDA de PRUEBAS (rk_test_) de la cuenta innerchispa.us.`r`n`r`nPermisos para preparar la integración: cuenta (lectura), Checkout Sessions (escritura) y Webhook Endpoints (escritura). No habilites transferencias, pagos a terceros ni acceso bancario.`r`n`r`nSe validará la cuenta y se guardará cifrada en Owner Vault. Este paso no activa cobros ni cambia Baires. La clave no se enviará al chat."
$form.Controls.Add($label)
$box = New-Object Windows.Forms.TextBox
$box.SetBounds(24,195,570,30)
$box.UseSystemPasswordChar = $true
$form.Controls.Add($box)
$status = New-Object Windows.Forms.Label
$status.SetBounds(24,275,570,75)
$form.Controls.Add($status)
$save = New-Object Windows.Forms.Button
$save.Text = 'Validar y guardar clave de pruebas'
$save.SetBounds(24,235,310,32)
$form.Controls.Add($save)
$cancel = New-Object Windows.Forms.Button
$cancel.Text = 'Cerrar'
$cancel.SetBounds(470,235,124,32)
$cancel.Add_Click({$form.Close()})
$form.Controls.Add($cancel)
$save.Add_Click({
  if ($box.Text -notmatch '^rk_test_[A-Za-z0-9]+$') {$status.Text = 'Se requiere una clave restringida rk_test_. No se admiten claves de producción.'; return}
  $save.Enabled = $false
  $status.Text = 'Validando de forma privada...'
  $form.Refresh()
  try {
    $payload = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($box.Text))
    # Payload travels only through encrypted SSH stdin, never argv, files or logs.
    $code = @'
import base64,sys,json,urllib.request,urllib.error
sys.path.insert(0,'/home/rlopez/inneros/inneros_core/platform')
from inneros_core_runtime import owner_vault
key=base64.b64decode('__PAYLOAD__').decode()
try:
 req=urllib.request.Request('https://api.stripe.com/v1/account',headers={'Authorization':'Bearer '+key})
 with urllib.request.urlopen(req,timeout=20) as r:account=json.load(r)
 if account.get('id')!='acct_1UiGzYEcRognqHZB':raise ValueError('account_mismatch')
 old=owner_vault.get_owner_credential('test_secret_key',category='stripe',reveal=True)
 if old and old.get('secret') and old['secret']!=key:raise ValueError('existing_key_requires_reconciliation')
 result=owner_vault.save_owner_credential(key='test_secret_key',secret=key,category='stripe',label='InnerChispa Commerce sandbox restricted key',metadata={'account_id':account['id'],'environment':'test','purpose':'commerce_only','runtime_installed':False},actor='RAFAEL')
 if not result.get('ok'):raise ValueError('vault_save_failed')
 print(json.dumps({'ok':True,'account_id':account['id'],'saved_encrypted':True,'runtime_installed':False}))
except urllib.error.HTTPError as e:
 print(json.dumps({'ok':False,'error':'stripe_permission_or_key_error','http_status':e.code}));sys.exit(1)
except Exception:
 print(json.dumps({'ok':False,'error':'account_or_vault_validation_failed'}));sys.exit(1)
'@
    $code = $code.Replace('__PAYLOAD__',$payload)
    $psi = New-Object Diagnostics.ProcessStartInfo
    $psi.FileName = 'ssh.exe'
    $psi.Arguments = '-o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes ralfiia-amd /home/rlopez/projects/raphiia-openai/venv/bin/python3 -'
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $process = [Diagnostics.Process]::Start($psi)
    $process.StandardInput.Write($code)
    $process.StandardInput.Close()
    $answer = $process.StandardOutput.ReadToEnd()
    $discardedErrors = $process.StandardError.ReadToEnd()
    $process.WaitForExit()
    if ($process.ExitCode -ne 0) {throw 'validation_failed'}
    $result = $answer | ConvertFrom-Json
    if (!$result.ok) {throw 'validation_failed'}
    $box.Clear()
    $status.Text = 'Clave validada y guardada cifrada. Vuelve a Codex y escribe: clave guardada. Aún falta instalarla en Commerce y completar el pago de prueba.'
  } catch {
    $status.Text = 'No se guardó la clave. Revisa la cuenta, los permisos y la conexión con AMD. No pegues la clave en el chat.'
    $save.Enabled = $true
  } finally {
    $payload = $null; $code = $null; $answer = $null; $discardedErrors = $null
  }
})
$form.Add_FormClosed({$box.Clear()})
[void]$form.ShowDialog()
