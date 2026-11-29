import pytest


@pytest.fixture(autouse=True)
def own_cache_folder(monkeypatch, tmp_path_factory):
    monkeypatch.setenv("RULEDRIFT_CACHE_DIR", str(tmp_path_factory.mktemp("cache")))
