import functools
import logging

import requests
from django.conf import settings
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .exceptions import UpstreamServiceError

logger = logging.getLogger(__name__)


@functools.cache
def _session(retry: bool) -> requests.Session:
    session = requests.Session()
    # When retrying: once, and only after failures that fail fast (refused connections, gateway errors).
    # A read timeout has already used its whole budget, and a Retry-After header could stall a worker for minutes.
    max_retries = (
        Retry(
            total=1,
            read=0,
            backoff_factor=0.3,
            status_forcelist=(502, 503, 504),
            allowed_methods=("GET",),
            respect_retry_after_header=False,
        )
        if retry
        else 0
    )
    adapter = HTTPAdapter(max_retries=max_retries)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers["User-Agent"] = settings.HTTP_USER_AGENT
    return session


def get_json(service: str, url: str, params: dict, accept_statuses: tuple[int, ...] = (), retry: bool = True) -> object:
    """GET a JSON document, turning every transport or protocol failure into UpstreamServiceError.

    `accept_statuses` lists non-2xx statuses whose JSON body the caller wants to inspect itself
    (OSRM, for example, answers "no route" with a 400 and an error code). `retry=False` is for a
    rate-limited service, where a retry would skip the caller's rate limiting.
    """
    try:
        response = _session(retry).get(url, params=params, timeout=settings.HTTP_TIMEOUT_SECONDS)
        if not response.ok and response.status_code not in accept_statuses:
            response.raise_for_status()
    except requests.RequestException as exc:
        logger.warning("%s request failed: %s", service, exc)
        raise UpstreamServiceError(f"The {service} service is unavailable right now. Please retry shortly.") from exc

    try:
        return response.json()
    except ValueError as exc:
        logger.warning("%s returned a non-JSON response", service)
        raise UpstreamServiceError(f"The {service} service returned an invalid response.") from exc
