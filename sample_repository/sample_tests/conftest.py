"""pytest configuration: record nodeid in JUnit XML for BugTrail identity."""


def pytest_runtest_makereport(item, call):
    if call.when == "call":
        item.user_properties.append(("nodeid", item.nodeid))
        item.user_properties.append(("pytest_nodeid", item.nodeid))
