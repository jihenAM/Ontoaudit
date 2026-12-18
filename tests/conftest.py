"""Skip the tests that need RiceDO when it has not been downloaded (see README)."""
import inspect, os
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RICEDO = [os.path.join(ROOT, "ontologies", f"RiceDO_v{v}.owl") for v in ("1.1", "1.2")]


def pytest_collection_modifyitems(config, items):
    missing = {os.path.basename(p) for p in RICEDO if not os.path.exists(p)}
    if not missing:
        return
    skip = pytest.mark.skip(reason=f"{', '.join(sorted(missing))} not found; see README, 'RiceDO'")
    for item in items:
        try:
            src = inspect.getsource(item.function)
        except (OSError, TypeError):
            src = ""
        params = " ".join(map(str, getattr(getattr(item, "callspec", None), "params", {}).values()))
        if "RICE" in src or "RiceDO" in src or "RiceDO" in params or "renamed" in item.nodeid:
            item.add_marker(skip)
