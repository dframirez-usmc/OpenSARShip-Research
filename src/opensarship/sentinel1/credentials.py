"""Local OS credential vault for a CDSE username/password pair.

No repository file, plaintext fallback, token, TOTP or credential diagnostics.
The single account entry is scoped to the current OS user.
"""
import json

SERVICE = "OpenSARShip-Research/CDSE"
ENTRY = "password-grant"
NATIVE_BACKENDS = {
    "keyring.backends.Windows", "keyring.backends.macOS",
    "keyring.backends.SecretService", "keyring.backends.kwallet",
}


class CredentialError(RuntimeError):
    pass


def _backend():
    try:
        import keyring
    except ImportError:
        raise CredentialError("Install the sentinel1 extra for OS credential storage") from None
    try:
        backend = keyring.get_keyring()
        if type(backend).__module__ not in NATIVE_BACKENDS:
            # In particular, never accept keyrings.alt plaintext, null, or an
            # unreviewed chained backend that could fall back to plaintext.
            raise CredentialError("No supported native OS credential vault; use --prompt-auth or local environment credentials")
        return backend
    except CredentialError:
        raise
    except Exception:
        raise CredentialError("Unable to access the OS credential vault") from None


def _validate(name, password):
    if not isinstance(name, str) or not name.strip() or not isinstance(password, str) or not password:
        raise CredentialError("Both CDSE username and password are required")
    return name, password


def load():
    backend = _backend()
    try:
        raw = backend.get_password(SERVICE, ENTRY)
        if raw is None:
            return None
        data = json.loads(raw)
        return _validate(data["username"], data["password"])
    except Exception:
        raise CredentialError("Unable to read CDSE credentials from the OS vault; reset with --save-auth") from None


def save(name, password):
    name, password = _validate(name, password)
    backend = _backend()
    try:
        backend.set_password(SERVICE, ENTRY, json.dumps(dict(username=name,password=password)))
    except Exception:
        raise CredentialError("Unable to store CDSE credentials in the OS vault") from None


def forget():
    backend = _backend()
    try:
        if backend.get_password(SERVICE, ENTRY) is None:
            return False
        backend.delete_password(SERVICE, ENTRY)
        return True
    except Exception:
        raise CredentialError("Unable to remove CDSE credentials from the OS vault") from None
