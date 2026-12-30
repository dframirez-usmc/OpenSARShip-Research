"""Official CDSE catalogue and authenticated OData transport.

No access/refresh token, credentials, signed URL or provider error body is
persisted in scientific artifacts. Optional passwords reside only in an OS vault. HTTP redirects are bounded and allowlisted; TLS is never disabled.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
import getpass
import hashlib
import json
import logging
import os
import re
import time
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, build_opener
from urllib.error import HTTPError, URLError
import warnings

from ..ossdd import cdse as prior
from ..products import SENTINEL1_PATTERN, POLARIZATION_MAP
from ..split_exports import require
from .planning import stamp
from . import credentials

IDENTITY = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
DOWNLOAD = "https://download.dataspace.copernicus.eu/odata/v1/Products"
DOWNLOAD_HOSTS = {"download.dataspace.copernicus.eu", "zipper.dataspace.copernicus.eu"}
RETRYABLE = {408, 429, 500, 502, 503, 504}
MAX_TOKEN_BYTES = 64 * 1024


class ServiceError(RuntimeError):
    """Sanitized service failure; never include response text or underlying URL."""


class AuthenticationError(ServiceError):
    """Sanitized authentication failure, including exhaustion of renewal."""


class TokenRejected(AuthenticationError):
    """Identity service explicitly rejected the grant."""


class TransientError(ServiceError):
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


def now():
    return datetime.now(timezone.utc).isoformat()


def fetch_catalogue(url):
    # The existing exact-name request already returns documented Checksum,
    # ContentLength, Name and Attributes fields. No authorization needed.
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "OpenSARShip-Research/0.22"})
    with build_opener(prior.NoRedirect()).open(request, timeout=30) as response:
        raw = response.read(prior.MAX_BYTES + 1)
    if len(raw) > prior.MAX_BYTES:
        raise ValueError("Catalogue response exceeds bounded metadata size")
    return raw


def checksums(item):
    result = []
    raw = item.get("Checksum")
    if not isinstance(raw, list):
        return result
    for c in raw:
        if not isinstance(c, dict):
            continue
        algorithm, value = c.get("Algorithm"), c.get("Value")
        # Persist only hex digests with known algorithms, not arbitrary text.
        if isinstance(algorithm, str) and isinstance(value, str):
            a = algorithm.lower().replace("-", "")
            if a in ("md5", "sha1", "sha256") and re.fullmatch("[0-9a-fA-F]{%s}" % {"md5":32,"sha1":40,"sha256":64}[a], value):
                result.append(dict(algorithm=a, value=value.lower(), scope="catalogue_representation_unspecified"))
    return sorted(result, key=lambda x: (x["algorithm"], x["value"]))


def normalize_exact(scene_id, raw, expected_uuid=None):
    # Preserve earlier conservative normalization without altering the v0.21
    # generator or replay semantics. A unique exact response and UUID are required.
    result = prior.normalize(scene_id, raw)
    status = result["status"]
    record = result["matches"][0] if status == "exact_name_unique" else None
    rejects = []
    if record is not None:
        if result["returned_rows"] != 1:
            rejects.append("unexpected_nonexact_rows")
        from uuid import UUID
        try:
            valid_uuid = str(UUID(record["id"])) == record["id"]
        except (ValueError, TypeError, AttributeError):
            valid_uuid = False
        if not valid_uuid:
            rejects.append("invalid_uuid")
        if expected_uuid is not None and record["id"] != expected_uuid:
            rejects.append("uuid_changed")
        if record["online"] is not True:
            rejects.append("not_confirmed_online")
        if type(record["content_length"]) is not int or record["content_length"] <= 0:
            rejects.append("size_unavailable")
        m = SENTINEL1_PATTERN.fullmatch(scene_id)
        try:
            values = [datetime.fromisoformat(record[k].replace("Z", "+00:00")) for k in ("content_start", "content_end")]
            if any(v.tzinfo is None for v in values) or not all(0 <= (v-stamp(m[k])).total_seconds() < 1
                      for v,k in zip(values, ("start_time", "stop_time"))):
                rejects.append("acquisition_time_conflict")
        except (ValueError, AttributeError, TypeError, OverflowError):
            rejects.append("acquisition_time_unavailable")
        attrs = defaultdict(list)
        for attr in record["attributes"]:
            attrs[attr["name"]].append(attr["value"])
        for key, value in {"orbitNumber": int(m["absolute_orbit"]),
                           "platformSerialIdentifier": m["satellite"][-1],
                           "operationalMode": m["acquisition_mode"], "instrumentMode": m["acquisition_mode"],
                           "productType": f"{m['acquisition_mode']}_{m['product_code']}_{m['processing_level']}{m['product_class']}"}.items():
            if key in attrs and attrs[key] != [value]:
                rejects.append(key + "_conflict")
        pols = attrs.get("polarisationChannels")
        if pols is not None and (len(pols) != 1 or not isinstance(pols[0], str) or
                               set(re.split(r"[&+,/ ]+", pols[0].upper())) != set(POLARIZATION_MAP[m["polarization_code"]])):
            rejects.append("polarisation_conflict")
        item = next(i for i in json.loads(raw)["value"] if i["Name"] == scene_id + ".SAFE")
        record["provider_checksums"] = checksums(item)
    return dict(scene_id=scene_id, expected_uuid=expected_uuid, queried_utc=now(),
                status=status if record is None else "blocked" if rejects else "eligible",
                reasons=rejects, response_sha256=result["response_sha256"], record=record,
                returned_rows=result["returned_rows"])


def normalize(product, raw):
    return normalize_exact(product.scene_id, raw, product.uuid)


def lookup_exact(scene_id, expected_uuid=None, fetcher=fetch_catalogue, sleep=time.sleep):
    for attempt in range(3):
        try:
            return normalize_exact(scene_id, fetcher(prior.query(scene_id)), expected_uuid)
        except HTTPError as exc:
            status = "http_" + str(exc.code)
            if exc.code not in RETRYABLE:
                break
        except (URLError, TimeoutError, OSError):
            status = "network_unavailable"
        except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
            status = "invalid_catalogue_response"
            break
        if attempt < 2:
            sleep(2**attempt)
    return dict(scene_id=scene_id, expected_uuid=expected_uuid, queried_utc=now(),
                status=status, reasons=[], response_sha256=None, record=None, returned_rows=0)


def lookup(product, fetcher=fetch_catalogue, sleep=time.sleep):
    return lookup_exact(product.scene_id, product.uuid, fetcher, sleep)


def discover(scene_id, fetcher=fetch_catalogue, sleep=time.sleep):
    """Resolve a previously unknown UUID only from a unique exact-name response."""
    return lookup_exact(scene_id, None, fetcher, sleep)


@contextmanager
def quiet_transport():
    # Requests/urllib3 debug logging and http.client wire debugging can expose
    # credentials/URLs. Suppress library logs, refuse wire-level debugging.
    import http.client
    require(http.client.HTTPConnection.debuglevel == 0 and http.client.HTTPSConnection.debuglevel == 0, "Disable HTTP wire debugging before CDSE access")
    loggers = [logging.getLogger(n) for n in ("requests", "urllib3", "urllib3.connectionpool")]
    levels = [l.level for l in loggers]
    try:
        for logger in loggers:
            logger.setLevel(logging.CRITICAL + 1)
        yield
    finally:
        for logger, level in zip(loggers, levels):
            logger.setLevel(level)


def secure_prompt(label):
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(label)
        except (getpass.GetPassWarning, EOFError):
            raise ServiceError("Secure prompt unavailable; use transient local environment credentials") from None


def manual_session():
    """Disable Requests' implicit redirect-body consumption.

    Even allow_redirects=False can run resolve_redirects to prepare Response.next,
    which reads the entire redirect response body. This transport owns redirects
    explicitly and must not read those bytes outside our payload limits.
    """
    import requests

    class ManualRedirectSession(requests.Session):
        def resolve_redirects(self, *args, **kwargs):
            return iter(())

    return ManualRedirectSession()


def token_request(data):
    import requests
    from urllib3.exceptions import HTTPError as StreamError
    with quiet_transport():
        try:
            # Never follow a redirect with a password, refresh token or TOTP.
            with manual_session() as session:
                session.trust_env = False  # no netrc or implicit proxy credentials
                with session.post(IDENTITY, data=data, timeout=(20, 40), stream=True,
                                  allow_redirects=False) as response:
                    if response.status_code in (400, 401, 403):
                        raise TokenRejected(f"CDSE token grant rejected (HTTP {response.status_code})")
                    if response.status_code in RETRYABLE:
                        raw_retry = response.headers.get("Retry-After", "")
                        delay = int(raw_retry) if raw_retry.isascii() and raw_retry.isdigit() and len(raw_retry) <= 9 else None
                        if delay is not None and delay > 120:
                            raise AuthenticationError("CDSE identity service requested a longer retry interval; rerun later")
                        raise TransientError(f"CDSE token service HTTP {response.status_code}", delay)
                    if response.status_code != 200:
                        raise AuthenticationError(f"CDSE token request rejected (HTTP {response.status_code})")
                    raw = response.raw.read(MAX_TOKEN_BYTES + 1, decode_content=True)
                    require(len(raw) <= MAX_TOKEN_BYTES, "Oversized CDSE token response")
                    return json.loads(raw)
        except ServiceError:
            raise
        except (requests.RequestException, StreamError, TimeoutError, OSError):
            raise TransientError("CDSE token service connection failed (network or TLS)") from None
        except Exception:
            raise AuthenticationError("CDSE token request failed (invalid response)") from None


class Tokens:
    """Reuse memory-only login credentials; recover rejected refresh grants.

    Explicit external tokens are not silently replaced with another account.
    TOTP is single-use and never stored in the OS vault.
    """
    def __init__(self, *, prompt=False, request=token_request, clock=time.monotonic,
                 sleep=time.sleep, load_credentials=credentials.load):
        self._prompt, self._request, self._clock = prompt, request, clock
        self._sleep, self._load_credentials = sleep, load_credentials
        self._access = self._refresh = self._password_pair = None
        self._expires = 0.0
        self._initialized = False
        self._mfa = False
        self._totp = None
        self.service_token_issued = False

    def __repr__(self):
        return "Tokens(<redacted>)"

    def _apply(self, data):
        for attempt in range(3):
            try:
                response = self._request(dict(client_id="cdse-public", **data))
                break
            except TransientError as exc:
                if attempt == 2:
                    raise AuthenticationError("CDSE identity service temporarily unavailable after retries") from None
                self._sleep(max(2**attempt, exc.retry_after or 0))
        try:
            access = response["access_token"]
            refresh = response.get("refresh_token")
            expiry = response["expires_in"]
            if not isinstance(access, str) or not access or type(expiry) not in (int, float) or not 0 < expiry <= 86400:
                raise ValueError
            if refresh is not None and (not isinstance(refresh, str) or not refresh):
                raise ValueError
        except (KeyError, TypeError, AttributeError, ValueError):
            raise AuthenticationError("Invalid CDSE token response") from None
        # Only a refresh grant may retain its previous refresh token.
        self._access = access
        self._refresh = refresh or (self._refresh if data["grant_type"] == "refresh_token" else None)
        self._expires = self._clock() + max(0, expiry - 30)
        self.service_token_issued = True

    def _initialize(self):
        if self._prompt:
            name = secure_prompt("CDSE username: ")
            password = secure_prompt("CDSE password: ")
            self._totp = secure_prompt("CDSE 2FA code (blank if disabled): ") or None
        else:
            self._refresh = os.environ.get("CDSE_REFRESH_TOKEN") or None
            self._access = os.environ.get("CDSE_ACCESS_TOKEN") or None
            if self._access or self._refresh:
                self._expires = self._clock() + 300
                return
            name, password = os.environ.get("CDSE_USERNAME"), os.environ.get("CDSE_PASSWORD")
            self._totp = os.environ.get("CDSE_TOTP") or None
            if not name and not password:
                try:
                    stored = self._load_credentials()
                except credentials.CredentialError as exc:
                    raise AuthenticationError(str(exc)) from None
                if stored is not None:
                    name, password = stored
        if not name or not password:
            raise AuthenticationError("Supply local CDSE credentials, use --save-auth or --prompt-auth")
        self._password_pair = (name, password)
        self._mfa = bool(self._totp)

    def _password_login(self):
        if self._password_pair is None:
            raise AuthenticationError("CDSE token expired or rejected; rerun with a fresh token or secure login")
        name, password = self._password_pair
        totp, self._totp = self._totp, None
        if self._mfa and not totp:
            if not self._prompt:
                raise AuthenticationError("CDSE MFA renewal requires a fresh code; rerun with --prompt-auth")
            totp = secure_prompt("CDSE fresh 2FA code: ")
            if not totp:
                raise AuthenticationError("CDSE MFA renewal requires a fresh code")
        data = dict(grant_type="password", username=name, password=password)
        if totp:
            data["totp"] = totp
        self._apply(data)

    def get(self, force=False):
        try:
            if not self._initialized:
                self._initialize()
                self._initialized = True
            if self._access and not force and self._clock() < self._expires:
                return self._access
            self._access = None
            if self._refresh:
                try:
                    self._apply(dict(grant_type="refresh_token", refresh_token=self._refresh))
                    return self._access
                except TokenRejected:
                    # Long sessions can outlive the refresh grant. Make one new
                    # password login, not another request with a rejected grant.
                    self._refresh = None
            self._password_login()
            return self._access
        except AuthenticationError:
            raise
        except ServiceError as exc:
            raise AuthenticationError(str(exc)) from None


def save_auth(*, request=token_request):
    """Verify a password-only account locally before replacing its vault entry."""
    name = secure_prompt("CDSE username: ")
    password = secure_prompt("CDSE password: ")
    if not name or not password:
        raise AuthenticationError("Both CDSE username and password are required")
    tokens = Tokens(request=request)
    tokens._apply(dict(grant_type="password", username=name, password=password))
    credentials.save(name, password)


def allowed_url(url):
    try:
        p = urlsplit(url)
        return (p.scheme == "https" and p.hostname in DOWNLOAD_HOSTS and p.port in (None, 443)
                and p.username is None and p.password is None and not p.fragment)
    except ValueError:
        return False


def download_url(product):
    return f"{DOWNLOAD}({product.uuid})/$value"


def manifest_url(product):
    """Request only the small original SAFE manifest, never the product ZIP."""
    from uuid import UUID
    require(str(UUID(product.uuid)) == product.uuid and SENTINEL1_PATTERN.fullmatch(product.scene_id),
            "Expected exact product UUID and full scene name")
    return f"{DOWNLOAD}({product.uuid})/Nodes({product.safe_name})/Nodes(manifest.safe)/$value"


def open_download(product, token, headers):
    return _open_url(download_url(product), token, headers)


def open_manifest(product, token):
    return _open_url(manifest_url(product), token, {"Accept": "application/xml, text/xml, application/octet-stream"})


@contextmanager
def _open_url(url, token, headers):
    import requests
    with quiet_transport(), manual_session() as session:
        # Avoid implicit netrc credentials; no forwarding to arbitrary hosts.
        session.trust_env = False
        for _ in range(5):
            if not allowed_url(url):
                raise ServiceError("CDSE download redirect outside the approved HTTPS hosts")
            try:
                response = session.get(url, headers={"Authorization": "Bearer " + token,
                    "Accept-Encoding": "identity", **headers}, timeout=(30, 90),
                    stream=True, allow_redirects=False)
            except requests.RequestException:
                raise TransientError("CDSE connection failed (network or TLS)") from None
            with response:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("Location")
                    if not location:
                        raise ServiceError("CDSE redirect missing location")
                    try:
                        url = urljoin(url, location)
                    except ValueError:
                        raise ServiceError("Invalid CDSE redirect") from None
                    continue
                yield response
                return
        raise ServiceError("CDSE download redirect limit exceeded")
