import pytest

from tests.helpers import library


@pytest.fixture(scope="session")
def lib():
    return library()
