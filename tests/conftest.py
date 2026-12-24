"""Keep test runs from writing to the live data/ folder.

walkforward.py and analysis.py use relative paths to data/*.json, so any
test that calibrates or runs walk-forward would overwrite production state.
Redirect those paths into a per-test temporary directory.
"""
import pytest

import mercuryedge.analysis as analysis
import mercuryedge.walkforward as walkforward


@pytest.fixture(autouse=True)
def _isolate_data_files(tmp_path, monkeypatch):
    calibration = tmp_path / "calibration.json"
    walkforward_path = tmp_path / "walkforward.json"
    for module in (walkforward, analysis):
        monkeypatch.setattr(module, "CALIBRATION_PATH", calibration)
        monkeypatch.setattr(module, "WALKFORWARD_PATH", walkforward_path)
    yield
