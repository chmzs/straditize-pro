# -*- coding: utf-8 -*-
"""编辑类与导出类公开 API 的契约测试。

这批方法此前零覆盖（全库 111 个公开 API 无测试），其中 `column_remove` /
`column_update` / `point_*` 的类型标注写着 `col_index: int | str`，
但实现直接 `int(col_index)` —— 真实列 id 形如 ``roi_1_col01``，`int()` 会抛
ValueError，被 dispatcher 兜成 -32603 内部错误而不是干净的 -32602 参数错误。

本文件按「标注即契约」断言：传 int 要能用，传列 id 也要能用。
"""

from __future__ import annotations

import unittest

from straditize_core.protocol import JsonRpcError
from straditize_core.session import StraditizeSession


def _make_session() -> StraditizeSession:
    s = StraditizeSession()
    s.load_image(sample_key="hoya")
    # load_image 会自动建一个建议取数区；这里清掉并按 Hoya 实测边界重建
    s._init_rois()
    s.roi_create(name="pollen", x0=315, x1=1946, y0=511, y1=1311, composition=True)
    s.detect_columns([315, 1946], [511, 1311])
    return s


class TestColumnEditAcceptsIndexOrId(unittest.TestCase):
    """`int | str` 是写在签名上的承诺，int 与列 id 都必须可用。"""

    def setUp(self) -> None:
        self.session = _make_session()
        assert self.session.columns, "detect_columns 应产出列"
        self.col = self.session.columns[0]
        self.idx = int(self.col["col_index"])
        self.col_id = self.col["id"]

    def test_column_update_by_index_renames(self) -> None:
        res = self.session.column_update(self.idx, {"name": "RenamedByIndex"})
        self.assertTrue(res["success"])
        self.assertEqual(self.session.columns[self.idx]["name"], "RenamedByIndex")

    def test_column_update_by_id_renames(self) -> None:
        """传列 id 也必须成功——签名声明 `int | str`。"""
        self.assertNotEqual(self.col_id, str(self.idx), "前提：列 id 不是纯数字")
        res = self.session.column_update(self.col_id, {"name": "RenamedById"})
        self.assertTrue(res["success"])
        self.assertEqual(self.session.columns[self.idx]["name"], "RenamedById")

    def test_column_update_unknown_id_is_clean_rpc_error(self) -> None:
        """未知列要抛 JsonRpcError(-32602)，不能漏成 ValueError/-32603。"""
        with self.assertRaises(JsonRpcError) as ctx:
            self.session.column_update("no_such_column", {"name": "x"})
        self.assertEqual(ctx.exception.code, -32602)

    def test_column_remove_by_index(self) -> None:
        n = len(self.session.columns)
        self.session.column_remove(self.idx)
        self.assertEqual(len(self.session.columns), n - 1)

    def test_column_remove_by_id(self) -> None:
        n = len(self.session.columns)
        self.session.column_remove(self.col_id)
        self.assertEqual(len(self.session.columns), n - 1)

    def test_point_add_move_remove_roundtrip_by_id(self) -> None:
        """控制点三件套按列 id 走一遍完整往返。

        控制点结构是 ``{y: x}``——y 是行（深度）固定，x 是该行的取值；
        因此 ``point_move(col, y, new_x)`` 改的是 x，键保持不变。
        """
        s = self.session
        add = s.point_add(self.col_id, 700.0, 420.0, "peak")
        self.assertTrue(add["success"])
        self.assertEqual(s.control_points[self.idx][700], 420.0)

        s.point_move(self.col_id, 700.0, 999.0)
        self.assertEqual(s.control_points[self.idx][700], 999.0, "point_move 应改 x")
        self.assertIn(700, s.control_points[self.idx], "y 键必须保持不变")

        s.point_remove(self.col_id, 700.0)
        self.assertNotIn(700, s.control_points[self.idx], "point_remove 应删掉控制点")
        self.assertEqual(s.control_points[self.idx], {})

    def test_point_move_unknown_column_is_clean_rpc_error(self) -> None:
        with self.assertRaises(JsonRpcError) as ctx:
            self.session.point_add("no_such_column", 700.0, 420.0)
        self.assertEqual(ctx.exception.code, -32602)

    def test_column_remove_migrates_point_stores_and_taxa_names(self) -> None:
        """删除中间列后，后续列的 column_points / control_points / taxa_names 必须随 col_index 同步左移，绝不张冠李戴。"""
        s = StraditizeSession()
        r_id = s.roi_create(name="pollen", composition=True)["roi"]["id"]
        s.columns = [
            {
                "col_index": 0,
                "id": f"{r_id}_col01",
                "name": "Pinus",
                "species": "Pinus",
                "roi_id": r_id,
                "start": 100.0,
                "end": 200.0,
                "startX": 100.0,
                "endX": 200.0,
                "x_ticks": [{"px": 100.0, "value": 0.0}, {"px": 200.0, "value": 100.0}],
            },
            {
                "col_index": 1,
                "id": f"{r_id}_col02",
                "name": "Betula",
                "species": "Betula",
                "roi_id": r_id,
                "start": 200.0,
                "end": 300.0,
                "startX": 200.0,
                "endX": 300.0,
                "x_ticks": [{"px": 200.0, "value": 0.0}, {"px": 300.0, "value": 100.0}],
            },
            {
                "col_index": 2,
                "id": f"{r_id}_col03",
                "name": "Quercus",
                "species": "Quercus",
                "roi_id": r_id,
                "start": 300.0,
                "end": 400.0,
                "startX": 300.0,
                "endX": 400.0,
                "x_ticks": [{"px": 300.0, "value": 0.0}, {"px": 400.0, "value": 100.0}],
            },
        ]
        s.taxa_names = ["Pinus", "Betula", "Quercus"]
        s.samples = [{"row_px": 50, "depth": 10.0, "source": "manual"}]
        # Pinus=25%, Betula=60%, Quercus=85%
        s.column_points = {
            0: [{"row": 50, "x": 125.0}],
            1: [{"row": 50, "x": 260.0}],
            2: [{"row": 50, "x": 385.0}],
        }
        s.control_points = {
            0: {50: 125.0},
            1: {50: 260.0},
            2: {50: 385.0},
        }

        # 删除中间列 Betula (index 1)
        s.column_remove(1)

        self.assertEqual([c["name"] for c in s.columns], ["Pinus", "Quercus"])
        self.assertEqual(s.columns[0]["endX"], 300.0)
        self.assertEqual([c["col_index"] for c in s.columns], [0, 1])
        self.assertEqual(s.taxa_names, ["Pinus", "Quercus"])
        self.assertEqual(set(s.column_points.keys()), {0, 1})
        self.assertEqual(s.column_points[1][0]["x"], 385.0)
        self.assertEqual(s.control_points[1][50], 385.0)

        # 验证导出与 QA 读到的 Quercus 数值仍是 85.0%，而非被删列的残留或空值
        dfs = s.get_roi_dataframes()
        self.assertEqual(dfs["pollen"]["Pinus"].tolist(), [25.0])
        self.assertEqual(dfs["pollen"]["Quercus"].tolist(), [85.0])

    def test_ocr_engine_caches_onnx_sessions_singleton(self) -> None:
        """OcrTaxaRecognitionEngine 多次实例化必须复用同一组 ONNX InferenceSession。"""
        from straditize_core.ocr import OcrTaxaRecognitionEngine

        e1 = OcrTaxaRecognitionEngine()
        e2 = OcrTaxaRecognitionEngine()
        if e1.sess_rec is not None:
            self.assertIs(e1.sess_rec, e2.sess_rec)
        if e1.sess_det is not None:
            self.assertIs(e1.sess_det, e2.sess_det)


class TestExportReadinessAndOutputs(unittest.TestCase):
    """导出三件套零覆盖补齐：就绪清单、CSV、TAR。"""

    def setUp(self) -> None:
        self.session = _make_session()

    def test_get_export_readiness_ready_when_named_and_has_columns(self) -> None:
        """规则一：用户命名 + 有列 + **列已标定** -> 就绪。

        第三个条件（标定）是 B-12 补上的。原用例只声明"命名 + 有列"，而 fixture
        是零标定会话，于是它把"零标定也算就绪"钉成了规范——那是照着当时的实现写
        的镜像测试，不承载业务意图：就绪清单对全部列未标定的会话报"已就绪"，等于
        把"程序默认值"放行成"用户读数"。

        改写而不是删除，让它继续守住命名与列数两条规则，同时不再为伪刻度背书。
        """
        r = self.session.get_export_readiness()
        self.assertIn("sheets", r)
        self.assertIn("readiness_missing", r)
        self.assertEqual(r["primary_roi"], "pollen")
        self.assertEqual(r["readiness_missing"], [], "命名与列数两条规则仍须满足")

        # fixture 里一列都没标定 → 第三个条件不满足 → 不就绪
        self.assertFalse(
            r["ready"],
            "零标定会话仍报 ready=True —— 就绪清单没有检查标定（B-12）",
        )
        self.assertEqual(r["calibrated_count"], 0)
        self.assertEqual(r["column_count"], len(self.session.columns))
        self.assertEqual(len(r["uncalibrated_columns"]), len(self.session.columns))
        self.assertFalse(r["provenance"]["all_calibrated"])

        # 把每一列都标定后，三个条件齐全 → 就绪
        for index, column in enumerate(self.session.columns):
            start = float(column["start"])
            end = float(column["end"])
            self.session.calibrate_column_xticks(
                index,
                ticks=[
                    {"px": start + 20, "value": 0.0},
                    {"px": end - 20, "value": 40.0},
                ],
                unit="%",
            )

        calibrated = self.session.get_export_readiness()
        self.assertTrue(calibrated["ready"], "全部列标定后必须就绪")
        self.assertEqual(calibrated["calibrated_count"], len(self.session.columns))
        self.assertEqual(calibrated["uncalibrated_columns"], [])
        self.assertTrue(calibrated["provenance"]["all_calibrated"])

    def test_get_export_readiness_flags_default_named_roi(self) -> None:
        """规则二：name_source 仍是 default 的 ROI 必须被拦在就绪清单外。"""
        s = StraditizeSession()
        s.load_image(sample_key="hoya")
        s._init_rois()
        # 不传 name -> 由 roi_create 自动生成 roi_1，name_source 应为 default
        created = s.roi_create(x0=315, x1=1946, y0=511, y1=1311)["roi"]
        self.assertEqual(created["name_source"], "default")

        r = s.get_export_readiness()
        self.assertIn(
            created["name"],
            r["readiness_missing"],
            "默认命名的 ROI 必须出现在 readiness_missing",
        )
        self.assertFalse(r["ready"])

    def test_export_csv_header_matches_columns(self) -> None:
        # 导出守卫要求深度标定（export.py 的 CALIBRATION_ERROR）。本用例钉的是
        # 「表头列数 = 深度 + 分列数」，不是守卫本身，所以先在**真实 RPC** 上把
        # Y 两点标定做掉，让它跑到内容层；断言一字未改。
        self.session.calibrate_axes(
            y_marks=[{"pixel": 511.0, "val": 0.0}, {"pixel": 1311.0, "val": 150.0}],
            unit="cm",
        )
        if self.session.columns:
            c0 = self.session.columns[0]
            sx = float(c0.get("startX", c0.get("start", 315.0)))
            self.session.calibrate_column_xticks(
                0, [{"px": sx, "value": 0.0}, {"px": sx + 40.0, "value": 100.0}]
            )
        csv_text = self.session.export_csv()
        header = csv_text.splitlines()[0].split(",")
        self.assertEqual(header[0], "depth", "CSV 首列必须是深度")
        self.assertEqual(
            len(header), len(self.session.columns) + 1, "表头列数 = 深度 + 分列数"
        )

    def test_export_tar_roundtrips_through_base64(self) -> None:
        """export.tar 走 base64；解码后必须是可解析的 UStar 包。"""
        import base64
        import io
        import tarfile

        res = self.session.export_tar()
        self.assertTrue(res["success"])
        raw = base64.b64decode(res["tar_base64"])
        with tarfile.open(fileobj=io.BytesIO(raw)) as tf:
            names = tf.getnames()
        self.assertIn("manifest.json", names)
        self.assertIn("data.csv", names)


class TestRoiListShape(unittest.TestCase):
    def test_roi_list_returns_records_with_id_and_bounds(self) -> None:
        res = _make_session().roi_list()
        self.assertEqual(len(res["rois"]), 1)
        roi = res["rois"][0]
        for key in ("id", "name", "xlim", "ylim"):
            self.assertIn(key, roi, f"roi 记录缺字段 {key}")
        self.assertEqual(roi["xlim"], [315.0, 1946.0])
        self.assertEqual(roi["ylim"], [511.0, 1311.0])


if __name__ == "__main__":
    unittest.main()


class TestColumnAxisStrokeOverride(unittest.TestCase):
    """列级轴粗覆盖（ARCHITECTURE §6.4）：合法值生效、None 清除、非法值当场 -32602。

    为什么不能靠软回落：`resolve_axis_stroke` 会把 0/负数/非数当"未覆盖"退回组值，
    于是用户改完看到的是"成功了"，实际绿线一动不动且没有任何报错。
    """

    def setUp(self) -> None:
        self.session = _make_session()
        self.idx = int(self.session.columns[0]["col_index"])
        group = self.session.rois[0]["x_groups"][0]
        self.session.columns[self.idx]["x_group_id"] = group["id"]
        group["value_per_px"] = 0.5
        group["axis_stroke_px"] = 7.0
        self.group = group

    def _zero(self) -> float:
        from straditize_core.session_parts.xscale import resolve_column_scale

        return resolve_column_scale(
            self.session, self.session.columns[self.idx]
        ).abs_px0

    def test_valid_override_moves_zero_point(self) -> None:
        start = float(self.session.columns[self.idx]["start"])
        self.assertAlmostEqual(self._zero(), start + 7.0, places=6)
        self.session.column_update(self.idx, {"axis_stroke_px": 9})
        self.assertAlmostEqual(self._zero(), start + 9.0, places=6)

    def test_none_clears_override(self) -> None:
        start = float(self.session.columns[self.idx]["start"])
        self.session.column_update(self.idx, {"axis_stroke_px": 9})
        self.assertIn("axis_stroke_px", self.session.columns[self.idx])
        self.session.column_update(self.idx, {"axis_stroke_px": None})
        self.assertNotIn("axis_stroke_px", self.session.columns[self.idx])
        self.assertAlmostEqual(self._zero(), start + 7.0, places=6)

    def test_zero_is_accepted_and_puts_the_zero_point_on_the_left_edge(self) -> None:
        """轴粗 0 合法：0 点 = 列左缘（有些图的轴线就贴在列左缘上）。"""
        start = float(self.session.columns[self.idx]["start"])
        self.session.column_update(self.idx, {"axis_stroke_px": 0})
        self.assertAlmostEqual(self._zero(), start, places=6)
        self.assertIn("axis_stroke_px", self.session.columns[self.idx])

    def test_out_of_range_or_non_numeric_is_rejected(self) -> None:
        # 0 不再算非法（0 点落在列左缘）；负数、超上限、非数值仍当场拒绝。
        for bad in (-3, 25, "abc"):
            with self.assertRaises(JsonRpcError) as ctx:
                self.session.column_update(self.idx, {"axis_stroke_px": bad})
            self.assertEqual(ctx.exception.code, -32602, f"{bad!r} 必须当场拒绝")
            self.assertNotIn(
                "axis_stroke_px",
                self.session.columns[self.idx],
                f"{bad!r} 不得静默落库",
            )
