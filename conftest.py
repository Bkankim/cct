"""시험은 실지갑과 실기록을 보지 않는다: 모으기 전에 HOME 을 빈 임시 폴더로 바꾼다(pytest.ini 가 이 파일을 싣게 한다)."""

import os
import shutil
import tempfile

import pytest

HOME_PREFIX = "cct-test-home-"


def pytest_configure(config):
    config._cct_home = tempfile.TemporaryDirectory(prefix=HOME_PREFIX)
    os.environ["HOME"] = config._cct_home.name
    for key in ("CCT_ENV_FILE", "CCT_ACTIVE_FILE", "CCT_PROXY_CONFIG", "CCT_SERVICES_DIR"):
        os.environ.pop(key, None)
    # 화면 시험은 node 가 없으면 건너뛴다. CI 에서 모두 건너뛰고 통과하는 일을 막는다.
    if os.environ.get("CI") and shutil.which("node") is None:
        raise pytest.UsageError("CI 에 node 가 없다 - 화면 시험이 하나도 돌지 않는다")


def pytest_unconfigure(config):
    config._cct_home.cleanup()
