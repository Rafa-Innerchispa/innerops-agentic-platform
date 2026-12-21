import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from inneros_core_runtime import vultr_api_transport as transport


def config(tmp_path,monkeypatch,**updates):
    key=tmp_path/'ssh-key';key.write_text('TEST ONLY')
    cfg={'transport':'ssh','host':'45.32.171.62','user':'root','identity_file':str(key)}
    cfg.update(updates);path=tmp_path/'transport.json';path.write_text(json.dumps(cfg))
    monkeypatch.setenv('INNEROS_VULTR_TRANSPORT_CONFIG',str(path))
    return cfg


def test_private_configuration_and_stdin_only_credential(tmp_path,monkeypatch):
    cfg=config(tmp_path,monkeypatch);assert transport.configuration()==cfg
    calls=[]
    def execute(command,**kw):
        calls.append((command,kw));return SimpleNamespace(returncode=0,stdout='{"ok":true,"data":{"account":{"active":true}}}')
    monkeypatch.setattr(transport.subprocess,'run',execute)
    result=transport.request(cfg,'GET','/account','TEST-PRIVATE-TOKEN')
    assert result['account']['active']
    command,kwargs=calls[0]
    assert 'TEST-PRIVATE-TOKEN' not in str(command)
    assert json.loads(kwargs['input'])['token']=='TEST-PRIVATE-TOKEN'
    assert '-oStrictHostKeyChecking=yes' in command and '-oBatchMode=yes' in command


@pytest.mark.parametrize('change',[{'host':'host;malicious'},{'user':'-oProxyCommand=bad'},{'transport':'proxy'},{'identity_file':'relative'}])
def test_invalid_config_fails_closed(tmp_path,monkeypatch,change):
    config(tmp_path,monkeypatch,**change)
    with pytest.raises(RuntimeError,match='Invalid private'):
        transport.configuration()


def test_timeout_does_not_retry_or_fallback_and_does_not_echo_key(tmp_path,monkeypatch):
    cfg=config(tmp_path,monkeypatch);calls=[]
    def execute(command,**kw):
        calls.append(command);raise subprocess.TimeoutExpired(command,50,output='TEST-SECRET')
    monkeypatch.setattr(transport.subprocess,'run',execute)
    with pytest.raises(RuntimeError) as result:
        transport.request(cfg,'POST','/instances','TEST-SECRET',{'label':'example'})
    assert len(calls)==1 and 'TEST-SECRET' not in str(result.value)


def test_only_vultr_operations_are_allowed_in_remote_bridge():
    payload={'method':'GET','path':'https://other.example/','token':'TEST-SECRET','timeout':1}
    result=subprocess.run([sys.executable,'-c',transport.REMOTE],input=json.dumps(payload),text=True,capture_output=True)
    assert json.loads(result.stdout)=={'ok':False,'error':'invalid_vultr_bridge_request'}
