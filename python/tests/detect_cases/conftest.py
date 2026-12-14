def pytest_configure(config):
    config.addinivalue_line("markers", "must: clear-cut behaviour from the contract")
    config.addinivalue_line("markers", "should: judgment calls (scored separately)")
    config.addinivalue_line("markers", "meta: self-checks of the test helpers (no implementation needed)")
