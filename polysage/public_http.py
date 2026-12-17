"""Connection-reusing public market-data transport; no wallet/SDK settings."""
import atexit
import io
import ssl
import time
from email.utils import parsedate_to_datetime
import threading
from urllib.error import HTTPError, URLError

import requests


_cooldowns = {}
_guard = threading.Lock()


def check_limit(host):
    with _guard:
        wait = _cooldowns.get(host, 0) - time.monotonic()
    if wait > 0:
        raise OSError(f"{host} public HTTP cooldown ({wait:.1f}s)")


def defer(host, headers, default):
    raw = (headers or {}).get("Retry-After", "")
    try:
        seconds = int(raw) if raw.isdigit() else parsedate_to_datetime(raw).timestamp()-time.time()
    except (ValueError, OverflowError, TypeError, OSError):
        seconds = default
    with _guard:
        _cooldowns[host] = max(_cooldowns.get(host, 0), time.monotonic()+max(1, seconds))


class PublicOnlyAuth(requests.auth.AuthBase):
    def __call__(self, request):
        request.headers.pop('Authorization', None)
        return request


_session = requests.Session()
# Suppress implicit .netrc credentials while retaining proxy and CA settings.
_session.auth = PublicOnlyAuth()


_local = threading.local()
_local.session = _session


def session():
    if not hasattr(_local, 'session'):
        _local.session = requests.Session()
        _local.session.auth = PublicOnlyAuth()
    return _local.session


def close():
    if hasattr(_local, 'session'):
        _local.session.close()


atexit.register(close)


def urlopen(request, timeout):
    """Small urllib-compatible boundary so validation/retry logic stays shared."""
    method = request.get_method()
    if method != 'GET' and not (method == 'POST' and
                              request.full_url == 'https://clob.polymarket.com/books'):
        raise ValueError('Only public market-data reads are permitted')
    try:
        with session().request(method, request.full_url, data=request.data,
                              headers=dict(request.header_items()), timeout=timeout,
                              allow_redirects=False) as response:
            if response.status_code != 200:
                raise HTTPError(request.full_url, response.status_code,
                                response.reason, response.headers, None)
            return io.BytesIO(response.content)
    except requests.exceptions.SSLError as error:
        kind = (ssl.SSLCertVerificationError if 'CERTIFICATE_VERIFY_FAILED' in str(error)
                else ssl.SSLError)
        raise URLError(kind('Public market-data TLS failure')) from error
    except requests.exceptions.Timeout as error:
        raise URLError(TimeoutError('Public market-data request timed out')) from error
    except requests.exceptions.RequestException as error:
        cause = error
        while cause:
            if isinstance(cause, PermissionError):
                raise PermissionError("Public data socket denied by local network policy") from error
            cause = cause.__cause__ or cause.__context__
        raise URLError(ConnectionError('Public market-data connection failed')) from error
