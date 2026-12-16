"""Connection-reusing public market-data transport; no wallet/SDK settings."""
import atexit
import io
import ssl
from urllib.error import HTTPError, URLError

import requests


class PublicOnlyAuth(requests.auth.AuthBase):
    def __call__(self, request):
        request.headers.pop('Authorization', None)
        return request


_session = requests.Session()
# Suppress implicit .netrc credentials while retaining proxy and CA settings.
_session.auth = PublicOnlyAuth()


def close():
    _session.close()


atexit.register(close)


def urlopen(request, timeout):
    """Small urllib-compatible boundary so validation/retry logic stays shared."""
    method = request.get_method()
    if method != 'GET' and not (method == 'POST' and
                              request.full_url == 'https://clob.polymarket.com/books'):
        raise ValueError('Only public market-data reads are permitted')
    try:
        with _session.request(method, request.full_url, data=request.data,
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
        raise URLError(ConnectionError('Public market-data connection failed')) from error
