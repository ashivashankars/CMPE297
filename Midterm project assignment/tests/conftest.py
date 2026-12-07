import os

import pytest


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    """A throwaway harness home with the scripted brain."""
    monkeypatch.setenv("AOH_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text('backend = "scripted"\napproval_timeout_s = 3\n')
    from aoh import config
    return config.load()


@pytest.fixture
def worker(cfg):
    from aoh.worker import Worker
    return Worker(cfg, log=lambda *a: None)
