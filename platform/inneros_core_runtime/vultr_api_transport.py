"""Vultr-only SSH egress. API credentials travel through stdin, never argv or disk."""
from __future__ import annotations

import ipaddress
import json
import os
import re
import shlex
import subprocess
from pathlib import Path


REMOTE = r'''
import json,re,sys,urllib.request,urllib.error
try:
 d=json.load(sys.stdin)
 method=d['method'];path=d['path'];token=d['token']
 reads=('/account','/instances','/regions','/plans','/os','/ssh-keys')
 instance=bool(re.fullmatch(r'/instances/[A-Za-z0-9-]+',path))
 allowed=(method=='GET' and (path in reads or instance)) or (method=='POST' and path=='/instances') or (method=='DELETE' and instance)
 if not allowed:raise ValueError('unsupported_vultr_operation')
 payload=d.get('payload')
 body=json.dumps(payload).encode() if payload is not None else None
 req=urllib.request.Request('https://api.vultr.com/v2'+path,data=body,
   headers={'Authorization':'Bearer '+token,'Content-Type':'application/json','Accept':'application/json','User-Agent':'InnerOS-ResourceFabric/1.0'},method=method)
 try:
  with urllib.request.urlopen(req,timeout=min(60,max(1,float(d['timeout'])))) as r:
   text=r.read().decode();data=json.loads(text) if text else {}
  out={'ok':True,'data':data}
 except urllib.error.HTTPError as e:
  raw=e.read(4000).decode('utf-8','replace').replace(token,'[REDACTED]')
  try:error=str(json.loads(raw).get('error','Vultr request rejected'))
  except ValueError:error='Vultr request rejected'
  out={'ok':False,'status':e.code,'error':error[:250]}
 except Exception:
  out={'ok':False,'error':'vultr_network_outcome_unknown_reconcile_before_retry'}
except Exception:
 out={'ok':False,'error':'invalid_vultr_bridge_request'}
print(json.dumps(out))
'''


def configuration():
    path = Path(os.environ.get('INNEROS_VULTR_TRANSPORT_CONFIG',
                               str(Path.home()/'.config/inneros/vultr-api-transport.json')))
    if not path.exists():
        return None
    try:
        cfg = json.loads(path.read_text(encoding='utf-8'))
        if cfg == {'transport': 'direct'}:
            return None
        if set(cfg) != {'transport', 'host', 'user', 'identity_file'} or cfg['transport'] != 'ssh':
            raise ValueError()
        ipaddress.ip_address(cfg['host'])
        if not re.fullmatch(r'[a-z_][a-z0-9_-]{0,31}', cfg['user']):
            raise ValueError()
        if not Path(cfg['identity_file']).is_absolute() or not Path(cfg['identity_file']).is_file():
            raise ValueError()
        return cfg
    except Exception:
        raise RuntimeError('Invalid private Vultr transport configuration') from None


def request(cfg, method, path, token, payload=None, timeout=30):
    if not token:
        raise PermissionError('Vultr API credential is not configured')
    data = {'method': method, 'path': path, 'token': token, 'payload': payload, 'timeout': timeout}
    command = ['ssh', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes', '-oConnectTimeout=10',
               '-i', cfg['identity_file'], cfg['user']+'@'+cfg['host'],
               'python3 -c '+shlex.quote(REMOTE)]
    try:
        result = subprocess.run(command, input=json.dumps(data), text=True, capture_output=True,
                                timeout=min(60, max(1, timeout)) + 20)
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError('Vultr SSH result unknown; reconcile before retry') from None
    if result.returncode:
        raise RuntimeError('Vultr SSH transport unavailable; no direct-IP fallback') from None
    try:
        response = json.loads(result.stdout)
    except (ValueError, TypeError):
        raise RuntimeError('Invalid Vultr SSH response; reconcile before retry') from None
    if not response.get('ok'):
        message = str(response.get('error', 'Vultr request failed')).replace(token, '[REDACTED]')
        raise RuntimeError(f"Vultr API {response.get('status', 'error')}: {message}") from None
    return response['data']
