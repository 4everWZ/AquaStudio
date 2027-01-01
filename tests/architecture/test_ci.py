import re
from pathlib import Path


def test_workbench_ci_uses_pinned_actions_and_read_only_permissions():
    workflow = (Path(__file__).parents[2] / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    actions = re.findall(r"uses:\s+(\S+)", workflow)
    assert actions and all(re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-]+@[0-9a-f]{40}", action) for action in actions)
    assert "permissions:\n  contents: read" in workflow
    assert not re.search(r":\s*write(?:-all)?\s*$", workflow, re.MULTILINE)


def test_platform_boundary_checks_run_on_ci():
    root = Path(__file__).parents[2]
    workflow = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "node --test scripts/plugin-boundaries.test.mjs" in workflow
    assert "pnpm lint" in workflow
    assert "uv run --locked pytest -q" in workflow


def test_ci_partitions_cover_all_files_once_regardless_of_collection_order():
    from collections import Counter

    import pytest

    from tools.ci.pytest_partition import selected_files

    workflow = (Path(__file__).parents[2] / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    partitions = [int(n) for n in re.search(r"partition: \[([\d, ]+)\]", workflow)[1].split(",")]
    assert sorted(partitions) == list(range(1, len(partitions) + 1))
    assert "--partition ${{ matrix.partition }}/${{ strategy.job-total }}" in workflow
    assert "fail-fast: false" in workflow
    assert "cpu-checks-${{ github.sha }}-${{ matrix.partition }}" in workflow
    paths = [str(n % 17) for n in range(53)]
    covered = Counter()
    for n in partitions:
        partition = f"{n}/{len(partitions)}"
        assigned = selected_files(paths, partition)
        assert assigned == selected_files(reversed(paths), partition)
        covered.update(assigned)
    assert covered == Counter(set(paths))
    for invalid in ("0/5", "6/5", "1/0", "x"):
        with pytest.raises(pytest.UsageError):
            selected_files(paths, invalid)
