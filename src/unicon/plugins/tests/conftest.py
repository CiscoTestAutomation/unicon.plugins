import os

import pytest


@pytest.fixture(scope='session', autouse=True)
def _mock_device_pythonwarnings():
    with pytest.MonkeyPatch.context() as monkeypatch:
        warning_filters = []
        existing = os.environ.get('PYTHONWARNINGS')
        if existing is not None:
            warning_filters.append(existing)
        warning_filters.extend([
            'ignore:DSA is deprecated and support will be removed in a future release. Use a more modern signature algorithm.:UserWarning:asyncssh.crypto.misc',
            'ignore:DSA is deprecated and support will be removed in a future release. Use a more modern signature algorithm.:UserWarning:asyncssh.crypto.dsa',
            'ignore:DSA is deprecated and support will be removed in a future release. Use a more modern signature algorithm.:UserWarning:OpenSSL.crypto',
        ])
        monkeypatch.setenv('PYTHONWARNINGS', ','.join(warning_filters))
        yield
