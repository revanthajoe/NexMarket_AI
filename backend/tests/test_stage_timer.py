import time

import pytest

from app.services.ai.stage_timer import StageTimer


def test_stage_accumulates_repeated_calls():
    timer = StageTimer()
    for attempt in (1, 2):
        with timer.stage("sdxl", attempt=attempt):
            time.sleep(0.01)
    snap = timer.snapshot()
    assert [c["attempt"] for c in snap["calls"]] == [1, 2]
    assert snap["stages_s"]["sdxl"] >= 0.02
    assert snap["total_s"] >= snap["stages_s"]["sdxl"]


def test_stage_is_recorded_even_when_it_raises():
    timer = StageTimer()
    with pytest.raises(RuntimeError):
        with timer.stage("compose"):
            raise RuntimeError("boom")
    assert "compose" in timer.snapshot()["stages_s"]


def test_snapshot_is_json_safe():
    import json

    timer = StageTimer()
    with timer.stage("vl_eval", attempt=1):
        pass
    json.dumps(timer.snapshot())
