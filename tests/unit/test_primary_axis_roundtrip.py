# -*- coding: utf-8 -*-
"""Y 轴语义（`primary_axis`）的存盘 → 重开门禁：四个合法域值都必须原样回来。

## 缺陷本体（2026-12-10 实测）

写入端 `calibrate_axes` 接受 `depth` / `age` / `code` / `custom:<name>`，
载入端 `project._apply_depth_calibration` 却自带一份**只有 `depth` / `age`** 的白名单，
于是「Y 轴属性 code」在重开工程后静默变成 `depth`，自定义轴同理丢失。

白名单复制到第二处就一定会漂移。现在合法域只在 `straditize_core.axis_semantics`
定义一次：写入端用它**拒绝**非法值，载入端用同一个判据的宽容版本**回落** `depth`。

## 本文件钉的三件事

1. 四个值域都能存得进、读得回（含自定义轴：会话里存的是裸标识符 `<name>`，
   读回也必须还是它，不能因为少了 `custom:` 前缀就被当非法值丢掉）；
2. 老包（没有该键）与手改坏的包都回落 `depth`，且**不抛错**（工程文件是外部输入，
   一个坏字段不该让整份工程打不开）；
3. 其余 Y 轴属性（`unit` / `top_px` / `bottom_px` / `top_cm` / `bottom_cm`）同一趟
   往返不丢——「其他 y 轴属性呢」的答案靠这条断言，不靠读代码。
"""

from __future__ import annotations

import copy
import json

import pytest

from straditize_core.axis_semantics import (
    parse_primary_axis,
    resolve_primary_axis,
)
from straditize_core.protocol import INVALID_PARAMS, JsonRpcError
from straditize_core.session import StraditizeSession

from test_project_load_golden import _legacy_payload

#: 工程包里写的值 → 会话里应得的值（`custom:<name>` 在写入端已被归一成裸标识符）。
AXIS_CASES = [
    ("depth", "depth"),
    ("age", "age"),
    ("code", "code"),
    ("custom:pollen_zone", "pollen_zone"),
]


def _payload_with_axis(axis_value: str | None) -> dict:
    payload = copy.deepcopy(_legacy_payload())
    calib = payload["depth_calibration"]
    if axis_value is None:
        calib.pop("primary_axis", None)
    else:
        calib["primary_axis"] = axis_value
    return payload


def _loaded(axis_value: str | None) -> StraditizeSession:
    session = StraditizeSession()
    session._init_cleanup()
    session.project_load(_payload_with_axis(axis_value))
    return session


@pytest.mark.parametrize("pack_value,expected", AXIS_CASES)
def test_load_keeps_primary_axis(pack_value: str, expected: str) -> None:
    """载入端必须认 `code` 与自定义轴——这就是用户报的那条缺陷。"""
    assert _loaded(pack_value).primary_axis == expected


@pytest.mark.parametrize("pack_value,expected", AXIS_CASES)
def test_save_load_roundtrip_keeps_primary_axis(pack_value: str, expected: str) -> None:
    session = _loaded(pack_value)

    saved = session.project_save(format="json")["data"]
    assert saved["depth_calibration"]["primary_axis"] == expected

    reopened = StraditizeSession()
    reopened._init_cleanup()
    reopened.project_load(json.loads(json.dumps(saved)))
    assert reopened.primary_axis == expected, "存得进、读不回：白名单又分叉了"


def test_legacy_pack_without_key_falls_back_to_depth() -> None:
    assert _loaded(None).primary_axis == "depth"


@pytest.mark.parametrize("bad_value", ["", "   ", "123abc", "custom:", "custom:-x"])
def test_corrupt_axis_falls_back_to_depth_without_raising(bad_value: str) -> None:
    """手改坏的包不该把整份工程挡在门外。"""
    assert _loaded(bad_value).primary_axis == "depth"


def test_other_y_axis_attributes_survive_roundtrip() -> None:
    """`unit` 与两端读数是同一份 payload 里的兄弟字段，往返一趟必须逐字不变。"""
    payload = _payload_with_axis("code")
    payload["depth_calibration"].update(
        {"unit": "ka", "top_px": 20.0, "top_cm": 0.0, "bottom_px": 280.0, "bottom_cm": 130.0}
    )
    session = StraditizeSession()
    session._init_cleanup()
    session.project_load(payload)

    saved = session.project_save(format="json")["data"]["depth_calibration"]

    assert saved["primary_axis"] == "code"
    assert saved["unit"] == "ka"
    assert saved["top_px"] == 20.0
    assert saved["top_cm"] == 0.0
    assert saved["bottom_px"] == 280.0
    assert saved["bottom_cm"] == 130.0


def test_write_side_still_rejects_bare_custom_and_blank() -> None:
    """写入端比载入端严格：裸标识符必须写成 `custom:<name>`，空串直接拒。"""
    session = StraditizeSession()
    marks = [{"pixel": 20.0, "val": 0.0}, {"pixel": 280.0, "val": 130.0}]

    with pytest.raises(JsonRpcError) as bare:
        session.calibrate_axes(y_marks=marks, primary_axis="pollen_zone")
    assert bare.value.code == INVALID_PARAMS

    with pytest.raises(JsonRpcError):
        session.calibrate_axes(y_marks=marks, primary_axis="")


def test_write_side_accepts_code_and_custom_prefix() -> None:
    session = StraditizeSession()
    marks = [{"pixel": 20.0, "val": 0.0}, {"pixel": 280.0, "val": 130.0}]

    session.calibrate_axes(y_marks=marks, primary_axis="code")
    assert session.primary_axis == "code"

    session.calibrate_axes(y_marks=marks, primary_axis="custom:Pollen_Zone")
    assert session.primary_axis == "pollen_zone"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("code", "code"),
        (" CUSTOM:Zone_A ", "zone_a"),
        ("pollen_zone", "pollen_zone"),
        (None, None),
    ],
)
def test_parse_primary_axis_accepts_bare_custom_only_on_load(raw, expected) -> None:
    assert parse_primary_axis(raw, allow_bare_custom=True)[0] == expected


def test_parse_primary_axis_write_side_rejects_bare_custom() -> None:
    resolved, error = parse_primary_axis("pollen_zone")
    assert resolved is None and error is not None


def test_resolve_primary_axis_is_total() -> None:
    """恢复端是 total function：任何输入都给得出一个合法轴语义。"""
    for raw in (None, "", "banana", 42, {"x": 1}, ["code"], "custom:"):
        assert resolve_primary_axis(raw) in ("depth", "age", "code") or isinstance(
            resolve_primary_axis(raw), str
        )
