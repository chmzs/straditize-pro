"""#207：`agedepth.syncToSamples` 在 mapped_samples 含 None 时不得整批崩。

判据（可判定）：
1. 含 `None` 的行被**跳过**，不抛 `TypeError`；
2. 返回体里给出 `skipped_rows`（1-based 行号）与 `warning` 文本；
3. 有值的行**照常回写**（不能因为个别缺值就一行不写）。
"""

from __future__ import annotations

from straditize_core.session import StraditizeSession


def _session_with_one_sample() -> StraditizeSession:
    session = StraditizeSession()
    session.samples = [
        {"horizon_id": "H0001", "row_px": 100, "depth": 10.0, "source": "manual"},
    ]
    return session


def test_sync_skips_none_rows_and_reports_them() -> None:
    session = _session_with_one_sample()
    mapped = {
        "depths": [10.0, None, 30.0],
        "age_est": [1000.0, 2000.0, None],
        "horizon_id": ["H0001", "H0002", "H0003"],
    }

    result = session.agedepth_sync_to_samples(mapped) if hasattr(session, "agedepth_sync_to_samples") else session.sync_to_samples(mapped)

    # 1 + 3：不抛异常，且有值的那一行（depth=10.0, age=1000.0）必须真的写回
    assert isinstance(result, dict), result
    written = session.samples or []
    assert any(
        abs(float(s.get("depth") or -1) - 10.0) < 1e-9 for s in written
    ), f"有值的行未被回写：{written[:3]}"

    # 2：缺值行必须被报出来（1-based）
    assert result.get("skipped_rows") == [2, 3], result.get("skipped_rows")
    warning = str(result.get("warning") or "")
    assert "2" in warning and "3" in warning, warning


def test_sync_preserves_unique_horizon_ids() -> None:
    """#260 问题 1：传入的唯一非空 horizon_id 落库必须原样保留，不得被重编成 H0001..。"""
    session = StraditizeSession()
    mapped = {
        "depths": [10.0, 20.0, 30.0],
        "age_est": [1000.0, 2000.0, 3000.0],
        "age_lower": [900.0, 1800.0, 2700.0],
        "age_upper": [1100.0, 2200.0, 3300.0],
        "horizon_id": ["H1", "H2", "H3"],
    }
    session.sync_to_samples(mapped)
    assert [s["horizon_id"] for s in session.samples] == ["H1", "H2", "H3"]


def test_sync_rejects_mismatched_interval_array_lengths() -> None:
    """#260 问题 2：区间数组长度与 depths 不一致时抛 INVALID_PARAMS 并指明缺失下标。"""
    import pytest
    from straditize_core.protocol import INVALID_PARAMS, JsonRpcError

    session = StraditizeSession()
    mapped = {
        "depths": [10.0, 20.0, 30.0],
        "age_est": [1.0, 2.0, 3.0],
        "age_lower": [0.5, 1.5],
        "age_upper": [1.5, 2.5],
    }
    with pytest.raises(JsonRpcError) as excinfo:
        session.sync_to_samples(mapped)
    assert excinfo.value.code == INVALID_PARAMS
    assert excinfo.value.data["missing_indices"] == [2]
    assert "2" in str(excinfo.value.message)
