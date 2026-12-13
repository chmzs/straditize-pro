"""ROI session mixin managing multiple digitisation regions."""

from __future__ import annotations

import math

import re
from typing import Any

from ..protocol import INVALID_PARAMS, JsonRpcError
from .xscale import (
    normalize_scale_type,
    recalculate_group_slope_from_calib_mark,
    resolve_axis_stroke,
    store_exaggeration,
)

ROI_NAME_PATTERN = re.compile(r"^[\w\u4e00-\u9fa5-]{1,31}$")


def _normalize_group_unit(value: object) -> str:
    """组单位的唯一入口：去空白，空串当场拒绝。

    单位是标签，但下游三处都拿它判量纲（列载荷 `unit` / LiPD `units` / 随包
    `plot_strat.R` 的 `scale.percent`）。空串会让「是不是百分比」无从判断，
    所以写入端就拒，而不是存进去让三个出口各自猜。
    """
    text = str(value).strip()
    if not text:
        raise JsonRpcError(
            INVALID_PARAMS,
            '组的 unit 不能为空：它决定导出与随包 R 脚本按不按百分比画（默认 "%"）。',
        )
    return text


class RoiMixin:
    """ROI lifecycle, multi-ROI state, and form defaults."""

    rois: list[dict[str, Any]]
    primary_roi_id: str | None
    active_roi_id: str | None
    _roi_counter: int

    def _init_rois(self) -> None:
        """Initialise multi-ROI storage."""
        self.rois = []
        self.primary_roi_id = None
        self.active_roi_id = None
        self._roi_counter = 0

    def _validate_roi_name(self, name: str, current_roi_id: str | None = None) -> None:
        """Validate ROI name format and uniqueness."""
        if not isinstance(name, str) or not ROI_NAME_PATTERN.match(name):
            raise JsonRpcError(
                -32602,
                f"参数格式不合规：ROI 名称 '{name}' 格式不合法。名称必须为 1-31 位中英文字符、数字或连字符，不得包含空格或斜杠。",
            )
        for r in getattr(self, "rois", []):
            if r["name"] == name and r["id"] != current_roi_id:
                raise JsonRpcError(
                    -32002,
                    f"命名冲突：区域名称 '{name}' 已存在。同一项目中 ROI 名称必须唯一，请修改名称。",
                )

    def _get_roi(self, roi_id: str) -> dict[str, Any]:
        """Look up an ROI by id or raise -32001."""
        for r in getattr(self, "rois", []):
            if r["id"] == roi_id:
                return r
        raise JsonRpcError(
            -32001,
            f"前置状态缺失：未找到 ROI '{roi_id}'。请在【步骤 2: ROI】中先创建或选取该有效区。",
        )

    def roi_create(
        self,
        name: str | None = None,
        x0: float = 0.0,
        x1: float = 0.0,
        y0: float = 0.0,
        y1: float = 0.0,
        composition: bool = True,
    ) -> dict[str, Any]:
        """Create a new ROI."""
        if not hasattr(self, "rois") or self.rois is None:
            self._init_rois()

        existing_ids = {str(r.get("id")) for r in self.rois}
        if name is None:
            # 默认名与 id 同号：一起推进，直到既不撞既有 id 也不撞既有名字
            while True:
                self._roi_counter += 1
                roi_id = f"roi_{self._roi_counter}"
                if roi_id not in existing_ids and all(
                    r.get("name") != roi_id for r in self.rois
                ):
                    break
            name = roi_id
            name_source = "default"
        else:
            name_source = "user"
            # `_roi_counter` 只在 `_init_rois` 里归零，而 `project_load` 直接替换
            # `self.rois`、**不恢复计数器**（`_restore_rois`）。所以载入含 `roi_1`
            # 的工程包后计数器仍是 0，下一次创建又得到 `roi_1` —— 两个 ROI 同 id：
            # 界面两张卡片都显示「主区」、都按 `col.roi_id === r.id` 声称拥有同一批列；
            # `roi_remove` 的级联也按 `roi_id` 匹配列（见本文件 roi_remove），删任一个
            # 都会把另一方的列一起删掉（用户手工数字化成果）。这里对**既有 id 集合**
            # 去重，与名字去重同一处：对老包、对计数器未恢复的路径都成立。
            self._roi_counter += 1
            roi_id = f"roi_{self._roi_counter}"
            while roi_id in existing_ids:
                self._roi_counter += 1
                roi_id = f"roi_{self._roi_counter}"

        self._validate_roi_name(name)

        default_grp_id = f"{roi_id}_grp1"
        default_grp = {
            "id": default_grp_id,
            "name": "默认组",
            "unit": "%",
            "plot_type": "area",
            "scale_type": "linear",
            "exaggeration_mult": None,
            "tick_layout": [{"rel": 0.0}, {"rel": 1.0}],
        }

        max_w = float(getattr(self, "width", 0) or 100000.0)
        max_h = float(getattr(self, "height", 0) or 100000.0)
        min_x = max(0.0, min(float(x0), float(x1)))
        max_x = (
            min(max_w, max(float(x0), float(x1)))
            if max_w > 0
            else max(float(x0), float(x1))
        )
        min_y = max(0.0, min(float(y0), float(y1)))
        max_y = (
            min(max_h, max(float(y0), float(y1)))
            if max_h > 0
            else max(float(y0), float(y1))
        )
        xlim = [min_x, max_x]
        ylim = [min_y, max_y]

        roi: dict[str, Any] = {
            "id": roi_id,
            "name": name,
            "name_source": name_source,
            "composition": bool(composition),
            "visible": True,
            "xlim": xlim,
            "ylim": ylim,
            "columns_stale": False,
            "form_defaults": None,
            "x_groups": [default_grp],
            "default_group_id": default_grp_id,
        }
        self.rois.append(roi)

        if self.primary_roi_id is None:
            self.primary_roi_id = roi_id
        if self.active_roi_id is None:
            self.active_roi_id = roi_id

        if self.active_roi_id == roi_id:
            self.data_xlim = list(xlim)
            self.data_ylim = list(ylim)

        record_history = getattr(self, "_record_history", None)
        if callable(record_history):
            record_history(f"Create ROI {name}")

        return {"roi": roi, "rois_count": len(self.rois)}

    def roi_update(
        self,
        roi_id: str | None = None,
        name: str | None = None,
        xlim: list[float] | None = None,
        ylim: list[float] | None = None,
        visible: bool | None = None,
        composition: bool | None = None,
        form_defaults: dict[str, Any] | None = None,
        columns_stale: bool | None = None,
        x0: float | None = None,
        x1: float | None = None,
        y0: float | None = None,
        y1: float | None = None,
        x: float | None = None,
        y: float | None = None,
        w: float | None = None,
        h: float | None = None,
    ) -> dict[str, Any]:
        """Update ROI properties."""
        if not hasattr(self, "rois") or self.rois is None:
            self._init_rois()

        if x is not None and w is not None:
            x0 = x
            x1 = x + w
        if y is not None and h is not None:
            y0 = y
            y1 = y + h

        if roi_id is None:
            roi_id = self.active_roi_id or (self.rois[0]["id"] if self.rois else None)

        if not roi_id or not any(r["id"] == roi_id for r in self.rois):
            # If no rois exist yet, create default one to stay backward compatible
            if any(v is not None for v in (x0, x1, y0, y1, xlim, ylim, x, y, w, h)):
                sug = (
                    self.suggest_data_region()
                    if (
                        hasattr(self, "suggest_data_region")
                        and getattr(self, "image", None) is not None
                    )
                    else {
                        "xMin": 0.0,
                        "xMax": getattr(self, "width", 100.0),
                        "yMin": 0.0,
                        "yMax": getattr(self, "height", 100.0),
                    }
                )
                curr_x = getattr(self, "data_xlim", None) or [sug["xMin"], sug["xMax"]]
                curr_y = getattr(self, "data_ylim", None) or [sug["yMin"], sug["yMax"]]
                bx0 = x0 if x0 is not None else (xlim[0] if xlim else curr_x[0])
                bx1 = x1 if x1 is not None else (xlim[1] if xlim else curr_x[1])
                by0 = y0 if y0 is not None else (ylim[0] if ylim else curr_y[0])
                by1 = y1 if y1 is not None else (ylim[1] if ylim else curr_y[1])
                res = self.roi_create(name="pollen", x0=bx0, x1=bx1, y0=by0, y1=by1)
                r_created = res["roi"]
                self.active_roi_id = r_created["id"]
                self.data_xlim = list(r_created["xlim"])
                self.data_ylim = list(r_created["ylim"])
                if hasattr(self, "rois") and self.rois:
                    self.rois[0]["name_source"] = "default"
                self.grid_line_mask = None
                self.degrid_info = None
                return {
                    "roi": r_created,
                    "data_xlim": r_created["xlim"],
                    "data_ylim": r_created["ylim"],
                    "roi_box": (
                        r_created["xlim"][0],
                        r_created["ylim"][0],
                        r_created["xlim"][1],
                        r_created["ylim"][1],
                    ),
                    "success": True,
                }
            raise JsonRpcError(-32602, f"ROI '{roi_id}' not found.")

        roi = self._get_roi(roi_id)

        # 半截坐标参数**不许静默忽略**：只给 `x0` 或只给 `y0` 时下面的分支要求成对，
        # 于是 ROI 原地不动却返回 success —— 调用方以为改了（issue #13 现场：v2.0.4 上
        # `roi_update(y0=511, y1=1300)` 不生效，改 `ylim` 才对）。成对给现在已生效，
        # 但「只给一半」仍会被静默丢掉；宁可当场拒绝并说清替代写法。
        for pair_label, first_value, second_value, list_alias in (
            ("x0/x1", x0, x1, "xlim"),
            ("y0/y1", y0, y1, "ylim"),
        ):
            if (first_value is None) != (second_value is None):
                raise JsonRpcError(
                    INVALID_PARAMS,
                    f"roi.update 的 {pair_label} 必须成对给：只给一个时 ROI 不会变化，"
                    f"属于静默忽略。两个都给，或改用 {list_alias}（例如 {list_alias}=[a, b]）。",
                )

        # Coordinate changes
        coord_changed = False
        new_xlim = list(roi["xlim"])
        new_ylim = list(roi["ylim"])
        max_w = float(getattr(self, "width", 0) or 100000.0)
        max_h = float(getattr(self, "height", 0) or 100000.0)

        if xlim is not None and len(xlim) == 2:
            min_x = max(0.0, min(float(xlim[0]), float(xlim[1])))
            max_x = (
                min(max_w, max(float(xlim[0]), float(xlim[1])))
                if max_w > 0
                else max(float(xlim[0]), float(xlim[1]))
            )
            new_xlim = [min_x, max_x]
            coord_changed = True
        elif x0 is not None and x1 is not None:
            min_x = max(0.0, min(float(x0), float(x1)))
            max_x = (
                min(max_w, max(float(x0), float(x1)))
                if max_w > 0
                else max(float(x0), float(x1))
            )
            new_xlim = [min_x, max_x]
            coord_changed = True

        if ylim is not None and len(ylim) == 2:
            min_y = max(0.0, min(float(ylim[0]), float(ylim[1])))
            max_y = (
                min(max_h, max(float(ylim[0]), float(ylim[1])))
                if max_h > 0
                else max(float(ylim[0]), float(ylim[1]))
            )
            new_ylim = [min_y, max_y]
            coord_changed = True
        elif y0 is not None and y1 is not None:
            min_y = max(0.0, min(float(y0), float(y1)))
            max_y = (
                min(max_h, max(float(y0), float(y1)))
                if max_h > 0
                else max(float(y0), float(y1))
            )
            new_ylim = [min_y, max_y]
            coord_changed = True

        if coord_changed:
            roi["xlim"] = new_xlim
            roi["ylim"] = new_ylim
            # per-ROI columns_stale: only mark this ROI stale
            roi["columns_stale"] = True
            if self.active_roi_id == roi_id:
                self.data_xlim = list(new_xlim)
                self.data_ylim = list(new_ylim)
                self.grid_line_mask = None
                self.degrid_info = None

        if name is not None and name != roi["name"]:
            self._validate_roi_name(name, current_roi_id=roi_id)
            roi["name"] = name
            roi["name_source"] = "user"

        if visible is not None:
            roi["visible"] = bool(visible)

        if composition is not None:
            roi["composition"] = bool(composition)

        if form_defaults is not None:
            roi["form_defaults"] = form_defaults

        if columns_stale is not None:
            roi["columns_stale"] = bool(columns_stale)

        record_history = getattr(self, "_record_history", None)
        if callable(record_history):
            record_history(f"Update ROI {roi['name']}")

        return {
            "roi": roi,
            "data_xlim": roi["xlim"],
            "data_ylim": roi["ylim"],
            "roi_box": (roi["xlim"][0], roi["ylim"][0], roi["xlim"][1], roi["ylim"][1]),
            "success": True,
        }

    def roi_remove(
        self, roi_id: str, confirm_drop_columns: bool = False
    ) -> dict[str, Any]:
        """Remove an ROI and cascade-delete its columns.

        ## 为什么要显式确认（2026-11-10 用户缺陷）

        级联会**真的删掉**该 ROI 下的全部列（`user` 数字化出来的成果），而且没有撤销
        入口、没有确认弹窗、也没有提示。用户删掉一个"误建的空分区"，丢的是另一个分区
        的 4 列——界面上两张卡片的删除按钮长得一模一样。

        所以：**有列且未显式确认 → 报 -32002**，文案说清"会删几列"。空 ROI 不受影响
        （删空分区是纯整理动作，拦下来只会让最常见的清理多一步）。
        """
        if not hasattr(self, "rois") or self.rois is None:
            self._init_rois()

        roi = self._get_roi(roi_id)

        doomed_columns = [
            c for c in getattr(self, "columns", []) if c.get("roi_id") == roi_id
        ]
        if doomed_columns and not confirm_drop_columns:
            raise JsonRpcError(
                -32002,
                f"确认删除：分区 '{roi.get('name') or roi_id}' 下有 {len(doomed_columns)} 列，"
                "删除该分区会把这些列一并删除且无法撤销。确认无误请带 "
                "confirm_drop_columns=true 重试。",
            )

        self.rois.remove(roi)

        # Cascade delete columns belonging to this ROI and re-index point stores
        removed_column_ids: list[str] = []
        kept_columns = []
        removed_indices: set[int] = set()
        for idx, col in enumerate(getattr(self, "columns", [])):
            col.setdefault("col_index", idx)
            if col.get("roi_id") == roi_id:
                cid = col.get("id") or f"col_{col.get('col_index')}"
                removed_column_ids.append(cid)
                c_idx = col.get("col_index")
                if isinstance(c_idx, int):
                    removed_indices.add(c_idx)
            else:
                kept_columns.append(col)
        self.columns = kept_columns
        if hasattr(self, "taxa_names") and self.taxa_names:
            self.taxa_names = [
                n for i, n in enumerate(self.taxa_names) if i not in removed_indices
            ]
        reindex = getattr(self, "_reindex_columns", None)
        if callable(reindex):
            reindex(sync_taxa_names=False)

        # Re-assign active and primary if deleted
        if self.active_roi_id == roi_id:
            if (
                self.primary_roi_id
                and self.primary_roi_id != roi_id
                and any(r["id"] == self.primary_roi_id for r in self.rois)
            ):
                self.active_roi_id = self.primary_roi_id
            elif self.rois:
                self.active_roi_id = self.rois[0]["id"]
            else:
                self.active_roi_id = None

        if self.primary_roi_id == roi_id:
            if self.rois:
                self.primary_roi_id = self.rois[0]["id"]
            else:
                self.primary_roi_id = None

        if self.active_roi_id:
            active_roi = next(
                (r for r in self.rois if r["id"] == self.active_roi_id), None
            )
            if active_roi:
                self.data_xlim = list(active_roi["xlim"])
                self.data_ylim = list(active_roi["ylim"])
            else:
                self.data_xlim = None
                self.data_ylim = None
        else:
            self.data_xlim = None
            self.data_ylim = None

        record_history = getattr(self, "_record_history", None)
        if callable(record_history):
            record_history(f"Remove ROI {roi_id}")

        return {"success": True, "removed_column_ids": removed_column_ids}

    def roi_list(self) -> dict[str, Any]:
        """List all ROIs."""
        if not hasattr(self, "rois") or self.rois is None:
            self._init_rois()
        return {
            "rois": self.rois,
            "primary_roi_id": self.primary_roi_id,
            "active_roi_id": self.active_roi_id,
        }

    def roi_set_active(self, roi_id: str) -> dict[str, Any]:
        """Set the active ROI."""
        roi = self._get_roi(roi_id)
        self.active_roi_id = roi_id
        self.data_xlim = list(roi["xlim"])
        self.data_ylim = list(roi["ylim"])
        return {"active_roi_id": self.active_roi_id}

    def roi_set_primary(self, roi_id: str) -> dict[str, Any]:
        """Set the primary ROI."""
        self._get_roi(roi_id)
        self.primary_roi_id = roi_id
        return {"primary_roi_id": self.primary_roi_id}

    # ========================================================================
    # X-Groups within ROI Management (Design 2026-09-29 P2)
    # ========================================================================

    def roi_group_create(
        self,
        roi_id: str,
        name: str | None = None,
        unit: str = "%",
        plot_type: str = "area",
        scale_type: str = "linear",
        exaggeration_mult: float | None = None,
        tick_layout: list[dict[str, float]] | None = None,
    ) -> dict[str, Any]:
        """Create a new column group within an ROI (Invariant 1: 组在 ROI 内)."""
        # 组的 `scale_type` 和列的一样会被 `resolve_column_scale` 解析，所以同样要在
        # 写入端校验（审计 D-1）：否则一个拼错的组标度会先"创建成功"，等到某列回落到
        # 该组时才在读取端报 -32602。
        scale_type = normalize_scale_type(scale_type)
        unit = _normalize_group_unit(unit)
        roi = self._get_roi(roi_id)
        groups = roi.setdefault("x_groups", [])
        grp_num = len(groups) + 1
        grp_id = f"{roi_id}_grp{grp_num}"
        while any(g.get("id") == grp_id for g in groups):
            grp_num += 1
            grp_id = f"{roi_id}_grp{grp_num}"

        group_name = name or f"组 {grp_num}"
        layout = tick_layout or [{"rel": 0.0}, {"rel": 1.0}]

        grp: dict[str, Any] = {
            "id": grp_id,
            "name": group_name,
            "unit": unit,
            "plot_type": plot_type,
            "scale_type": scale_type,
            "exaggeration_mult": exaggeration_mult,
            "tick_layout": layout,
        }
        groups.append(grp)
        return {"roi_id": roi_id, "group": grp, "groups_count": len(groups)}

    def roi_group_update(
        self,
        roi_id: str,
        group_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Update properties of a column group within an ROI."""
        roi = self._get_roi(roi_id)
        groups = roi.setdefault("x_groups", [])
        target = next((g for g in groups if g.get("id") == group_id), None)
        if not target:
            raise JsonRpcError(
                -32602, f"Group '{group_id}' not found in ROI '{roi_id}'."
            )

        allowed_fields = (
            "name",
            "unit",
            "plot_type",
            "scale_type",
            "exaggeration_mult",
            "exagg_style",
            "tick_layout",
            # 组标度记忆：用户填的「每根齿单位数」是**输入量**、不是派生量，
            # 所以单独存一个字段（`ref_val_*` 是它乘格数后的派生值，反算会失真）。
            # 另外两个 ref_* 一并放行，避免以后再"写了被静默丢弃"。
            "ref_span_px",
            # 轴线粗：决定「0 点 = 左缘 + 轴线粗」这条绿线画在哪。
            # 此前只存在于前端内存变量 `axisStrokeOverride`，刷新即丢。
            "axis_stroke_px",
            "zero_value",
            "exclude_from_sum",
            # 组级斜率（值/px）：点齿标定的结果。组内各列共用它，
            # 每列的 0 点各自算 = 左缘 + 轴线粗（见 ARCHITECTURE §6.4）。
            "value_per_px",
            # 手动点选刻度齿的标记记忆：像素与用户输入的读数，随工程包持久化，载入后恢复在画布上。
            "calib_mark",
            # 组级二值化阈值覆写（0..255）；None = 继承全局 threshold。
            "threshold",
            # 组级颜色引导提取（#RRGGBB 列表）；None = 全色提取。
            "target_colors",
            # 组级背景/气候事件带排除色（#RRGGBB 列表）；None = 不排除。
            "exclude_colors",
            # 组级纹理形态学处理（'none' | 'remove' | 'fill'）；None/'none' = 关闭。
            "texture_mode",
        )
        default_gid = roi.get("default_group_id")
        is_single_or_primary = len(getattr(self, "rois", [])) <= 1 or roi_id == getattr(
            self, "primary_roi_id", None
        )

        def _col_in_group(col: dict[str, Any]) -> bool:
            col_roi = col.get("roi_id")
            if not (col_roi == roi_id or (col_roi is None and is_single_or_primary)):
                return False
            return (col.get("x_group_id") or default_gid) == group_id

        # 组形态写入时，只清理未显式设置列级覆盖的列（保留用户显式设置的列级 plot_type）。
        if "plot_type" in updates:
            for col in getattr(self, "columns", []) or []:
                if _col_in_group(col) and not col.get("_explicit_plot_type"):
                    col.pop("plot_type", None)
                    col.pop("plotType", None)

        # 组形态、纹理或颜色过滤发生实质变化时，失效受影响未锁定列的旧点位缓存，
        # 避免 Step 6 改完形态进 Step 7 仍残留按旧形态提取的黄点。
        morph_keys = ("plot_type", "texture_mode", "exclude_colors", "target_colors")
        if any(k in updates and updates[k] != target.get(k) for k in morph_keys):
            col_pts = getattr(self, "column_points", None)
            ctrl_pts = getattr(self, "control_points", None)
            for idx, col in enumerate(getattr(self, "columns", []) or []):
                if _col_in_group(col) and not col.get("is_locked"):
                    if isinstance(col_pts, dict):
                        col_pts.pop(idx, None)
                    if isinstance(ctrl_pts, dict):
                        ctrl_pts.pop(idx, None)

        # 组级斜率一旦写入，组内各列的 `x_ticks` 必须清掉：它们是旧的"每列两点"，
        # 与"组标定"是两个事实源，留着会让 resolve_column_scale 出现两种答案。
        if "value_per_px" in updates:
            for col in getattr(self, "columns", []) or []:
                if _col_in_group(col):
                    col["x_ticks"] = None
                    # 标定已由组斜率恢复，"标定被丢弃"的提示必须同批失效，
                    # 否则用户会看到"标定丢了"却实际已经能读数（自相矛盾）。
                    col["x_ticks_dropped"] = None

        old_group_stroke = resolve_axis_stroke(None, target)

        for field in allowed_fields:
            if field not in updates:
                continue
            value = updates[field]
            if field == "value_per_px":
                if value is None:
                    # 显式传 None 表示清空组级标定斜率，回到未标定状态 (#151)
                    target.pop("value_per_px", None)
                    continue
                # 组斜率是标定的一等输入，非法值必须**当场拒绝**：
                # 0 会让整列读数恒为 0（看着像"数据全缺失"），NaN/inf 会污染
                # 后续所有换算。这条与 scale_type 的白名单同一性质。
                try:
                    _v = float(value)  # type: ignore[arg-type]
                except (TypeError, ValueError):
                    raise JsonRpcError(
                        INVALID_PARAMS, f"value_per_px 必须是数字，收到 {value!r}"
                    ) from None
                if not math.isfinite(_v) or _v == 0:
                    raise JsonRpcError(
                        INVALID_PARAMS,
                        f"value_per_px 必须是有限非零数（收到 {_v!r}）："
                        "0 会让整列读数恒为 0，inf/NaN 会污染全部换算。",
                    )
                value = _v
            if field == "calib_mark" and value is None:
                target.pop("calib_mark", None)
                continue
            if field == "threshold":
                if value is None or (isinstance(value, str) and not value.strip()):
                    target.pop("threshold", None)
                    continue
                try:
                    _th = float(value)  # type: ignore[arg-type]
                except (TypeError, ValueError):
                    raise JsonRpcError(
                        INVALID_PARAMS, f"threshold 必须是数字，收到 {value!r}"
                    ) from None
                if not math.isfinite(_th) or _th < 0.0 or _th > 255.0:
                    raise JsonRpcError(
                        INVALID_PARAMS,
                        f"threshold 必须在 0 到 255 之间，收到 {_th!r}",
                    )
                value = _th
            if field in ("target_colors", "exclude_colors"):
                if value is None or (isinstance(value, (list, tuple)) and len(value) == 0):
                    target.pop(field, None)
                    continue
                from ..image import normalize_target_colors

                try:
                    norm_colors = normalize_target_colors(value)
                except ValueError as exc:
                    raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc
                if not norm_colors:
                    target.pop(field, None)
                    continue
                value = norm_colors
            if field == "texture_mode":
                from ..image import normalize_texture_mode

                try:
                    norm_tex = normalize_texture_mode(
                        None if value is None else str(value)
                    )
                except ValueError as exc:
                    raise JsonRpcError(INVALID_PARAMS, str(exc)) from exc
                if norm_tex == "none":
                    target.pop("texture_mode", None)
                    continue
                value = norm_tex
            if field == "unit":
                # 单位是下游判量纲的唯一依据（列载荷 / LiPD / 随包 R 脚本），
                # 空串必须在写入端拒掉，不能让三个出口各自猜。
                value = _normalize_group_unit(value)
            if field == "scale_type":
                # 同 `roi_group_create`：写入端校验，别让错拼的标度先存住、
                # 等到某列回落到该组时才在读取端报 -32602（审计 D-1）。
                value = normalize_scale_type(value)
            if field == "exaggeration_mult":
                # 倍率 >1 才有意义：走列级同一个归一入口（`store_exaggeration`），
                # 于是 `null` / 0 / 1 / 非数值一律落成"未放大"，库里不会留下
                # 一个会被 `px_to_value` 真除的坏因子。清空写的就是 None。
                holder: dict[str, Any] = {}
                store_exaggeration(holder, value)
                value = holder.get("exaggeration_mult")
            if field == "zero_value":
                if value is None or (isinstance(value, str) and not value.strip()):
                    target.pop("zero_value", None)
                    continue
                try:
                    _zv = float(value)  # type: ignore[arg-type]
                except (TypeError, ValueError):
                    raise JsonRpcError(
                        INVALID_PARAMS, f"zero_value 必须是数字，收到 {value!r}"
                    ) from None
                if not math.isfinite(_zv):
                    raise JsonRpcError(
                        INVALID_PARAMS, f"zero_value 必须是有限数值，收到 {_zv!r}"
                    )
                value = _zv
            if field == "exclude_from_sum":
                value = bool(value)
            if field == "exagg_style":
                if value is not None:
                    val_str = str(value).lower()
                    if val_str not in ("line", "area"):
                        raise JsonRpcError(
                            INVALID_PARAMS,
                            f"exagg_style 必须是 'line' 或 'area'，收到 {value!r}",
                        )
                    value = val_str
            target[field] = value

        # 改了组级 axis_stroke_px 或 zero_value 且未显式覆写 value_per_px 时，若组内已存标定齿锚点（calib_mark），
        # 按「新 0 点 = start + new_stroke」与新基准值自动重算斜率与距 0 点像素，保持蓝色标定线仍锁在原刻度齿上。
        if (
            "axis_stroke_px" in updates or "zero_value" in updates
        ) and "value_per_px" not in updates:
            group_cols = [
                (idx, col)
                for idx, col in enumerate(getattr(self, "columns", []) or [])
                if _col_in_group(col)
            ]
            recalculate_group_slope_from_calib_mark(
                target, group_cols, old_group_stroke=old_group_stroke
            )

        return {"roi_id": roi_id, "group": target}

    def roi_group_remove(
        self,
        roi_id: str,
        group_id: str,
    ) -> dict[str, Any]:
        """Remove a group from an ROI (cannot remove the only remaining group; columns fallback to default_group_id)."""
        roi = self._get_roi(roi_id)
        groups = roi.setdefault("x_groups", [])
        if len(groups) <= 1:
            raise JsonRpcError(
                -32602,
                f"不能删除 ROI '{roi_id}' 内唯一的组（每列必须恰属一组）。",
            )

        target = next((g for g in groups if g.get("id") == group_id), None)
        if not target:
            raise JsonRpcError(
                -32602, f"Group '{group_id}' not found in ROI '{roi_id}'."
            )

        groups.remove(target)
        if roi.get("default_group_id") == group_id:
            roi["default_group_id"] = groups[0]["id"]

        fallback_id = roi["default_group_id"]
        reassigned_count = 0
        is_single_or_primary = len(getattr(self, "rois", [])) <= 1 or roi_id == getattr(
            self, "primary_roi_id", None
        )
        for col in getattr(self, "columns", []):
            col_roi = col.get("roi_id")
            if (col_roi == roi_id or (col_roi is None and is_single_or_primary)) and col.get(
                "x_group_id"
            ) == group_id:
                col["x_group_id"] = fallback_id
                reassigned_count += 1

        return {
            "roi_id": roi_id,
            "removed_group_id": group_id,
            "fallback_group_id": fallback_id,
            "reassigned_columns_count": reassigned_count,
            "groups_count": len(groups),
        }
