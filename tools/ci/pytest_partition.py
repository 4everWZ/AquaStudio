"""Opt-in CI distribution by test file. Local pytest discovery is unchanged."""

import pytest


def pytest_addoption(parser):
    parser.addoption("--partition", help="One-based CI partition, e.g. 2/5")


def selected_files(paths, partition):
    try:
        index, count = map(int, partition.split("/"))
        if not 1 <= index <= count:
            raise ValueError
    except ValueError as exc:
        raise pytest.UsageError("Expected --partition INDEX/TOTAL with 1 <= INDEX <= TOTAL") from exc
    return set(sorted(set(paths))[index - 1::count])


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    partition = config.getoption("partition")
    if not partition:
        return
    paths = selected_files((item.path for item in items), partition)
    selected, deselected = [], []
    for item in items:
        (selected if item.path in paths else deselected).append(item)
    config.hook.pytest_deselected(items=deselected)
    items[:] = selected
