"""Synthetic CDSE credential/renewal tests: no actual vault or live service."""
import json
import sys
from types import SimpleNamespace

import pytest

from opensarship.sentinel1 import cdse, credentials

ENV = ("CDSE_USERNAME","CDSE_PASSWORD","CDSE_ACCESS_TOKEN","CDSE_REFRESH_TOKEN","CDSE_TOTP")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ENV:
        monkeypatch.delenv(k,raising=False)


def token(i, refresh=True):
    return dict(access_token=f"access-{i}",refresh_token=f"refresh-{i}" if refresh else None,expires_in=100)


def test_saved_credentials_recover_expired_refresh(monkeypatch, capsys):
    calls=[]
    clock=[0]
    def request(data):
        calls.append(data.copy())
        if data["grant_type"]=="refresh_token":
            raise cdse.TokenRejected("CDSE token grant rejected (HTTP 400)")
        return token(len(calls))
    def load():
        return ("synthetic-name","synthetic-password")
    ts=cdse.Tokens(request=request,clock=lambda:clock[0],load_credentials=load)
    assert ts.get()=="access-1"
    clock[0]=100
    assert ts.get()=="access-3"
    assert [c["grant_type"] for c in calls]==["password","refresh_token","password"]
    assert calls[0]==calls[2]
    assert "synthetic" not in repr(ts) and not capsys.readouterr().out


def test_prompt_relogin_without_mfa_prompts_once(monkeypatch):
    prompts=iter(["user","password",""])
    monkeypatch.setattr(cdse,"secure_prompt",lambda _:next(prompts))
    calls=[]
    def request(data):
        calls.append(data)
        if data["grant_type"]=="refresh_token":
            raise cdse.TokenRejected("expired")
        return token(len(calls))
    ts=cdse.Tokens(prompt=True,request=request)
    assert ts.get()=="access-1"
    assert ts.get(force=True)=="access-3"
    assert calls[0]==calls[-1]


def test_prompt_mfa_fresh_code_only_on_new_login(monkeypatch):
    prompts=iter(["user","password","111111","222222"])
    monkeypatch.setattr(cdse,"secure_prompt",lambda _:next(prompts))
    calls=[]
    def request(data):
        calls.append(data)
        if data["grant_type"]=="refresh_token":
            raise cdse.TokenRejected("expired")
        return token(len(calls))
    ts=cdse.Tokens(prompt=True,request=request)
    ts.get()
    ts.get(force=True)
    assert calls[0]["totp"]=="111111" and "totp" not in calls[1] and calls[2]["totp"]=="222222"


def test_environment_mfa_requires_new_code(monkeypatch):
    for k,v in zip(("CDSE_USERNAME","CDSE_PASSWORD","CDSE_TOTP"),("user","password","111111")):
        monkeypatch.setenv(k,v)
    calls=[]
    def request(data):
        calls.append(data)
        if data["grant_type"]=="refresh_token":
            raise cdse.TokenRejected("expired")
        return token(len(calls))
    ts=cdse.Tokens(request=request)
    ts.get()
    with pytest.raises(cdse.AuthenticationError,match="fresh code"):
        ts.get(force=True)
    assert len(calls)==2


def test_external_refresh_rejection_does_not_switch_accounts(monkeypatch):
    monkeypatch.setenv("CDSE_REFRESH_TOKEN","external-refresh")
    def no_vault():
        pytest.fail("must not query different account")
    def request(data):
        assert data["grant_type"]=="refresh_token"
        raise cdse.TokenRejected("expired")
    ts=cdse.Tokens(request=request,load_credentials=no_vault)
    with pytest.raises(cdse.AuthenticationError,match="fresh token"):
        ts.get()


def test_transient_refresh_retries_without_password_relogin():
    calls=[]
    sleeps=[]
    def request(data):
        calls.append(data["grant_type"])
        if len(calls)==2:
            raise cdse.TransientError("identity failure",2)
        return token(len(calls))
    ts=cdse.Tokens(request=request,load_credentials=lambda:("u","p"),sleep=sleeps.append)
    assert ts.get()=="access-1" and ts.get(force=True)=="access-3"
    assert calls==["password","refresh_token","refresh_token"] and sleeps==[2]


def test_terminal_transient_refresh_no_password_retry():
    calls=[]
    def request(data):
        calls.append(data["grant_type"])
        if len(calls)>1:
            raise cdse.TransientError("identity unavailable")
        return token(1)
    ts=cdse.Tokens(request=request,load_credentials=lambda:("u","p"),sleep=lambda _:None)
    ts.get()
    with pytest.raises(cdse.AuthenticationError,match="after retries"):
        ts.get(force=True)
    assert calls==["password","refresh_token","refresh_token","refresh_token"]


def test_no_refresh_token_password_relogin():
    calls=[]
    def request(data):
        calls.append(data)
        return token(len(calls),refresh=False)
    ts=cdse.Tokens(request=request,load_credentials=lambda:("u","p"))
    assert ts.get()=="access-1" and ts.get(force=True)=="access-2"
    assert calls[0]==calls[1]


def test_password_failure_not_retried():
    calls=[]
    def request(data):
        calls.append(data)
        raise cdse.TokenRejected("invalid credentials")
    ts=cdse.Tokens(request=request,load_credentials=lambda:("u","p"))
    with pytest.raises(cdse.AuthenticationError,match="invalid credentials"):
        ts.get()
    assert len(calls)==1


def test_partial_environment_fails_without_mixing_accounts(monkeypatch):
    monkeypatch.setenv("CDSE_USERNAME","env-name")
    def fail():
        pytest.fail("must not combine credentials")
    with pytest.raises(cdse.AuthenticationError,match="Supply local"):
        cdse.Tokens(load_credentials=fail).get()


def test_os_vault_roundtrip_and_forget(monkeypatch):
    store={}
    class FakeVault:
        def get_password(self,service,entry):
            return store.get((service,entry))
        def set_password(self,service,entry,value):
            store[service,entry]=value
        def delete_password(self,service,entry):
            del store[service,entry]
    FakeVault.__module__="keyring.backends.Windows"
    monkeypatch.setitem(sys.modules,"keyring",SimpleNamespace(get_keyring=FakeVault))
    assert credentials.load() is None
    credentials.save("name","pw")
    assert credentials.load()==("name","pw")
    assert set(json.loads(next(iter(store.values()))))=={"username","password"}
    assert credentials.forget() is True and credentials.forget() is False


def test_untrusted_keyring_backend_refused(monkeypatch):
    monkeypatch.setitem(sys.modules,"keyring",SimpleNamespace(get_keyring=lambda:object()))
    with pytest.raises(credentials.CredentialError,match="native OS"):
        credentials.save("u","p")


def test_vault_error_does_not_echo_secret(monkeypatch):
    class Vault:
        def get_password(self,*args):
            raise RuntimeError("synthetic-private-secret")
    monkeypatch.setattr(credentials,"_backend",lambda:Vault())
    with pytest.raises(credentials.CredentialError) as exc:
        credentials.load()
    assert "synthetic" not in str(exc.value)


def test_save_auth_verifies_before_vault_update(monkeypatch):
    prompts=iter(["name","pw","name","pw"])
    monkeypatch.setattr(cdse,"secure_prompt",lambda _:next(prompts))
    saved=[]
    monkeypatch.setattr(credentials,"save",lambda *pair:saved.append(pair))
    def reject(data):
        raise cdse.TokenRejected("rejected")
    with pytest.raises(cdse.AuthenticationError):
        cdse.save_auth(request=reject)
    assert not saved
    cdse.save_auth(request=lambda data:token(1))
    assert saved==[("name","pw")]


def test_auth_cli_no_scene_plan_and_no_secrets(monkeypatch,capsys):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import acquire_sentinel1
    calls=[]
    monkeypatch.setattr(cdse,"save_auth",lambda:calls.append("save"))
    monkeypatch.setattr(credentials,"forget",lambda:calls.append("forget") or True)
    assert acquire_sentinel1.main(["--save-auth"])==0
    assert acquire_sentinel1.main(["--forget-auth"])==0
    assert calls==["save","forget"]
    assert "OS vault" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        acquire_sentinel1.main(["--save-auth","--scene-plan","not-a-plan.csv"])
