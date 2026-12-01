"""Reading where a link redirects, without following it (short links, Greenhouse job IDs)."""
import pytest
import requests

from job_alerts.adapters.base import AdapterError
from job_alerts.adapters.http import redirect_location


class FakeResponse:
    def __init__(self, status: int, location: str | None = None):
        self.status_code = status
        self.headers = {} if location is None else {"Location": location}


class FakeSession:
    def __init__(self, response: FakeResponse | Exception):
        self.response, self.calls = response, []

    def head(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def test_returns_the_redirect_target_without_following_it():
    session = FakeSession(FakeResponse(302, "https://job-boards.greenhouse.io/acme/jobs/1"))
    assert redirect_location(session, "https://go.vansh.nyc/1Nz") == "https://job-boards.greenhouse.io/acme/jobs/1"
    assert session.calls[0][1]["allow_redirects"] is False


def test_relative_target_is_made_absolute():
    session = FakeSession(FakeResponse(301, "/embed/job_app?for=acme&token=1"))
    assert redirect_location(session, "https://boards.greenhouse.io/embed/job_app?token=1") == \
        "https://boards.greenhouse.io/embed/job_app?for=acme&token=1"


@pytest.mark.parametrize("response", [FakeResponse(200), FakeResponse(404), FakeResponse(302),
                                      FakeResponse(302, "http://insecure.test/job"),
                                      FakeResponse(302, "javascript:alert(1)")])
def test_no_usable_redirect_gives_empty_string(response):
    assert redirect_location(FakeSession(response), "https://go.vansh.nyc/x") == ""


def test_network_error_raises_adapter_error():
    with pytest.raises(AdapterError):
        redirect_location(FakeSession(requests.ConnectionError("down")), "https://go.vansh.nyc/x")
