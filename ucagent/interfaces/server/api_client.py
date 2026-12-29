"""Shared transport for authenticated controller and Master queries."""
import time

import requests

from ucagent.runtime.task_contracts import TaskUnavailable
from ucagent.util.timing import slow


class RequestError(ValueError):
    """Retain HTTP status so callers distinguish temporary unavailability from rejected actions."""

    def __init__(self, status_code, message):
        """Carry the bounded public response without exposing connection credentials."""
        super().__init__(message)
        self.status_code = status_code


class ApiClient:
    """Share authenticated requests across the project and management APIs."""

    def __init__(self, url, password="", *, timeout=15):
        """Retain management credentials privately; never include them in task projections."""
        self.url, self.password, self.timeout = url.rstrip("/"), password, timeout

    def request(self, method, path, *, body=None, params=None):
        """Return decoded API data, preserving transport and business failures."""
        start = time.monotonic()
        try:
            response = requests.request(method, self.url + path, json=body, params=params,
                                        auth=("", self.password), timeout=self.timeout, allow_redirects=False)
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as error:
            slow("API transport failure", time.monotonic() - start, threshold=0, method=method,
                 reason=type(error).__name__, timeout=self.timeout)
            raise TaskUnavailable(f"{method} {path} is unavailable: {type(error).__name__}") from error
        slow("API request", time.monotonic() - start, threshold=.5, severe=5, method=method, status=response.status_code)
        if response.status_code in {502, 503, 504}:
            raise TaskUnavailable(f"{method} {path}: HTTP {response.status_code}")
        if not 200 <= response.status_code < 300:
            raise RequestError(response.status_code, f"{method} {path}: HTTP {response.status_code}: {response.text[:2000]}")
        return response.json()
