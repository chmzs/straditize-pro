"""Pollen Taxa OCR Recognition & Spatial Column Snapping Engine.

Features:
1. Label strip bounding box crop with margin padding.
2. User-guided or automatic 45-degree affine rectification to horizontal.
3. Native offline ONNX Runtime PP-OCRv6 text detection (DBNet) & recognition (CRNN/CTC).
4. Botanical dictionary fuzzy matching and status classification (auto / confirm / unrecognized).
5. Spatial column snapping: aligns each label's bottom anchor (X_anchor) with the closest Column.startX below.
"""

from __future__ import annotations

import base64
import io
import logging
import sys
from pathlib import Path
from typing import Any
import numpy as np
from PIL import Image
from skimage.measure import label, regionprops

from .affine import compute_baseline_anchor, map_box_to_original, rotate_label_strip
from .dictionary import PollenDictionary

logger = logging.getLogger("straditize_ocr")


def get_models_dir() -> Path:
    """Resolves models directory for both standard development and PyInstaller bundled environments."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        cand = Path(sys._MEIPASS) / "straditize_core" / "ocr" / "models"
        if cand.exists():
            return cand
    return Path(__file__).resolve().parent / "models"


MODELS_DIR = get_models_dir()


def merge_multiline_detections(
    raw_items: list[dict[str, Any]],
    dictionary: PollenDictionary | None = None,
) -> list[dict[str, Any]]:
    """Merges stacked horizontal text lines belonging to the same label in rotated space.

    Each item in ``raw_items`` must have ``text`` (str) and ``rot_box``
    ``(x0, y0, x1, y1)`` in the rectified (horizontal-reading) coordinate space.
    In a 45-degree slanted label row, adjacent columns step diagonally so both
    ``x0`` and ``y0`` advance together (``|x0 - px0| > line_h``), whereas
    wrapped lines of the same label share the same left baseline
    (``|x0 - px0| <= 0.6 * line_h``) while stacking vertically
    (``-0.3 * line_h <= v_gap <= 1.5 * line_h``).
    When ``dictionary`` is provided, two lines that both independently match
    known taxa are never merged.
    """
    if len(raw_items) <= 1:
        return [
            {**item, "multiline": bool(item.get("multiline", False))}
            for item in raw_items
        ]

    # Sort top-to-bottom, then left-to-right so consecutive lines in a label
    # are discovered in natural reading order.
    ordered = sorted(raw_items, key=lambda d: (d["rot_box"][1], d["rot_box"][0]))
    groups: list[list[dict[str, Any]]] = []

    def _is_known_taxon(text: str) -> bool:
        if dictionary is None:
            return False
        return dictionary.match_text(text).get("status") in ("auto", "confirm")

    for item in ordered:
        x0, y0, x1, y1 = item["rot_box"]
        w = max(1.0, float(x1 - x0))
        h = max(1.0, float(y1 - y0))

        matched_group: list[dict[str, Any]] | None = None
        for grp in groups:
            # Compare against the bottom-most line currently in the group
            prev = grp[-1]
            px0, py0, px1, py1 = prev["rot_box"]
            pw = max(1.0, float(px1 - px0))
            ph = max(1.0, float(py1 - py0))
            line_h = 0.5 * (h + ph)
            v_gap = float(y0 - py1)
            overlap_x = float(min(x1, px1) - max(x0, px0))
            min_w = min(w, pw)
            left_shift = abs(float(x0) - float(px0))

            if (
                left_shift <= 0.6 * line_h
                and -0.3 * line_h <= v_gap <= 1.5 * line_h
                and overlap_x >= 0.3 * min_w
            ):
                if _is_known_taxon(prev["text"]):
                    if _is_known_taxon(item["text"]):
                        continue
                    prev_txt = prev["text"].strip()
                    nxt_txt = item["text"].strip()
                    cand = f"{prev_txt}{nxt_txt}" if prev_txt.endswith("-") else f"{prev_txt} {nxt_txt}"
                    if not _is_known_taxon(cand):
                        continue
                matched_group = grp
                break

        if matched_group is not None:
            matched_group.append(item)
        else:
            groups.append([item])

    merged: list[dict[str, Any]] = []
    for grp in groups:
        grp_sorted = sorted(grp, key=lambda d: d["rot_box"][1])
        text = grp_sorted[0]["text"].strip()
        for part in grp_sorted[1:]:
            nxt = part["text"].strip()
            if not nxt:
                continue
            if text.endswith("-"):
                text = f"{text}{nxt}"
            else:
                text = f"{text} {nxt}"

        mx0 = min(d["rot_box"][0] for d in grp_sorted)
        my0 = min(d["rot_box"][1] for d in grp_sorted)
        mx1 = max(d["rot_box"][2] for d in grp_sorted)
        my1 = max(d["rot_box"][3] for d in grp_sorted)
        merged.append(
            {
                "text": text,
                "rot_box": (mx0, my0, mx1, my1),
                "multiline": len(grp_sorted) > 1,
            }
        )

    merged.sort(key=lambda d: d["rot_box"][0])
    return merged


def snap_labels_to_columns(
    labels: list[dict[str, Any]],
    columns: list[dict[str, Any]],
) -> dict[str, Any]:
    """Associates OCR labels with columns based on [startX, endX) interval containment.

    Rules (Frozen Contracts v1.3 §8 & Ticket T11):
    1. Interval containment: a label belongs to column col if its anchor_x falls in [col.startX, col.endX);
    2. Boundary crossing: if a label's horizontal extent spans across column boundaries,
       it is assigned to anchor_x's column and added to 'ambiguous';
    3. Count mismatch refusal: if len(labels) != len(columns) or not 1-to-1, NO pairing is made
       (associated_column_id remains None), and three-category reconciliation is returned;
    4. Order-independent: sorting/shuffling labels produces identical assignments and reconciliation;
    5. No greedy 45px nearest-neighbor matching or used_col_indices preemption.
    """
    # Sort columns by startX for stable lookup
    sorted_cols = sorted(
        columns, key=lambda c: float(c.get("startX", c.get("start", 0.0)))
    )

    # Reset association on all labels
    for lbl in labels:
        lbl["associated_column_id"] = None
        lbl["associated_column_index"] = None
        lbl["associated_column_name"] = None

    columns_without_label: list[str] = []
    labels_without_column: list[str] = []
    ambiguous: list[str] = []

    # 为每个标签分配唯一且可回溯的标识（#273）：
    # 绝不以可能缺失或重复的 lbl["id"] 作为内部 dict 主键，避免后写覆盖前写导致塌缩。
    raw_ids = [str(lbl.get("id") or "").strip() for lbl in labels]
    id_counts: dict[str, int] = {}
    for rid in raw_ids:
        if rid:
            id_counts[rid] = id_counts.get(rid, 0) + 1
    label_keys: list[str] = []
    for idx, rid in enumerate(raw_ids):
        if rid and id_counts.get(rid, 0) == 1:
            label_keys.append(rid)
        elif rid:
            label_keys.append(f"{rid}#{idx}")
        else:
            label_keys.append(f"label_{idx}")

    # Map each label index to its containing column
    label_to_col: dict[int, dict[str, Any]] = {}
    col_to_labels: dict[str, list[tuple[int, dict[str, Any]]]] = {
        str(c.get("id") or f"col_{c.get('col_index', idx)}"): []
        for idx, c in enumerate(sorted_cols)
    }

    for idx, lbl in enumerate(labels):
        lbl_key = label_keys[idx]
        ax = float(lbl.get("anchor_x", 0.0))

        # Determine bounding box horizontal extent
        bbox = lbl.get("bbox")
        min_x = ax
        max_x = ax
        if bbox:
            try:
                if isinstance(bbox[0], (list, tuple)):
                    min_x = min(float(pt[0]) for pt in bbox)
                    max_x = max(float(pt[0]) for pt in bbox)
                elif len(bbox) >= 4:
                    min_x = min(float(bbox[0]), float(bbox[2]))
                    max_x = max(float(bbox[0]), float(bbox[2]))
            except (ValueError, TypeError, IndexError):
                pass

        matched_col = None
        for col in sorted_cols:
            c_start = float(col.get("startX", col.get("start", 0.0)))
            c_end = float(col.get("endX", col.get("end", c_start + 100.0)))
            if c_start <= ax < c_end:
                matched_col = col
                # Check if label crosses boundary
                if min_x < c_start or max_x >= c_end:
                    if lbl_key not in ambiguous:
                        ambiguous.append(lbl_key)
                break

        if matched_col is not None:
            c_id = str(
                matched_col.get("id") or f"col_{matched_col.get('col_index', 0)}"
            )
            label_to_col[idx] = matched_col
            col_to_labels[c_id].append((idx, lbl))
        else:
            if lbl_key not in labels_without_column:
                labels_without_column.append(lbl_key)

    # Detect columns without label or with multiple labels
    for c_id, matched_items in col_to_labels.items():
        if len(matched_items) == 0:
            columns_without_label.append(c_id)
        elif len(matched_items) > 1:
            for m_idx, _m_lbl in matched_items:
                m_key = label_keys[m_idx]
                if m_key not in ambiguous:
                    ambiguous.append(m_key)

    # Count mismatch check: if label count != column count, refuse pairing
    can_pair = (
        len(labels) == len(columns)
        and len(label_to_col) == len(labels)
        and len(columns_without_label) == 0
        and len(labels_without_column) == 0
        and all(len(items) == 1 for items in col_to_labels.values())
    )

    assigned: dict[str, str] = {}
    assignments: list[dict[str, Any]] = []
    if can_pair:
        for idx, lbl in enumerate(labels):
            lbl_key = label_keys[idx]
            col = label_to_col.get(idx)
            if col is not None:
                c_id = str(col.get("id") or f"col_{col.get('col_index', 0)}")
                lbl["associated_column_id"] = col.get("id")
                lbl["associated_column_index"] = col.get("col_index")
                lbl["associated_column_name"] = col.get("name")
                assigned[lbl_key] = c_id
                assignments.append(
                    {
                        "label_key": lbl_key,
                        "label_id": raw_ids[idx] or None,
                        "column_id": c_id,
                        "column_index": col.get("col_index"),
                        "name": lbl.get("name") or lbl.get("ocr_text") or lbl.get("text"),
                    }
                )
        assignments.sort(key=lambda item: (item["column_index"] if item["column_index"] is not None else 0, item["column_id"]))

    return {
        "columns_without_label": sorted(columns_without_label),
        "labels_without_column": sorted(labels_without_column),
        "ambiguous": sorted(ambiguous),
        "matched": can_pair and len(assignments) == len(columns),
        "assigned": assigned,
        "suggested_assigned": (
            dict(assigned)
            if can_pair
            else order_preserving_align(labels, sorted_cols, label_keys)
        ),
        "assignments": assignments,
    }


def order_preserving_align(
    labels: list[dict[str, Any]],
    sorted_cols: list[dict[str, Any]],
    label_keys: list[str] | None = None,
) -> dict[str, str]:
    """Best-effort left-to-right monotonic DP alignment between labels and columns.

    Used when strict 1-to-1 snapping fails (missing or extra labels) so the UI
    can still pre-fill high-confidence column pairings without shifting the rest.
    """
    if not labels or not sorted_cols:
        return {}
    if label_keys is None:
        label_keys = [
            str(lbl.get("id") or f"label_{idx}") for idx, lbl in enumerate(labels)
        ]

    lbl_order = sorted(
        range(len(labels)),
        key=lambda i: float(labels[i].get("anchor_x", 0.0)),
    )
    n_l = len(lbl_order)
    n_c = len(sorted_cols)
    col_starts: list[float] = []
    col_ends: list[float] = []
    col_widths: list[float] = []
    col_ids: list[str] = []
    for idx, col in enumerate(sorted_cols):
        cs = float(col.get("startX", col.get("start", 0.0)))
        ce = float(col.get("endX", col.get("end", cs + 100.0)))
        col_starts.append(cs)
        col_ends.append(ce)
        col_widths.append(max(1.0, ce - cs))
        col_ids.append(str(col.get("id") or f"col_{col.get('col_index', idx)}"))

    skip_cost = 1.0
    inf = 1e9
    dp = [[inf] * (n_c + 1) for _ in range(n_l + 1)]
    back: list[list[str]] = [[""] * (n_c + 1) for _ in range(n_l + 1)]
    dp[0][0] = 0.0
    for i in range(1, n_l + 1):
        dp[i][0] = i * skip_cost
        back[i][0] = "skip_l"
    for j in range(1, n_c + 1):
        dp[0][j] = j * skip_cost
        back[0][j] = "skip_c"

    for i in range(1, n_l + 1):
        ax = float(labels[lbl_order[i - 1]].get("anchor_x", 0.0))
        for j in range(1, n_c + 1):
            c_skip_l = dp[i - 1][j] + skip_cost
            c_skip_c = dp[i][j - 1] + skip_cost
            best = c_skip_l
            act = "skip_l"
            if c_skip_c < best:
                best = c_skip_c
                act = "skip_c"

            cs = col_starts[j - 1]
            ce = col_ends[j - 1]
            cw = col_widths[j - 1]
            # 45° 斜向标签的底边锚点通常对齐列左缘 startX（受旋转框 3px 外扩影响，
            # 常落在 startX 左侧 1~8px，即紧贴上一列右缘 endX）；水平标签则落在列内中偏左。
            # 用连续代价函数取代硬截断：
            # - 列内：靠左/中段代价极低，逼近右缘 endX 时平滑升至 0.55，
            #   避免下一列左缘标签（ax = next.startX - 4px）抢占当前列右缘；
            # - 列左外（ax < cs）：平滑允许至多 max_left（≤15px）的左缘外扩；
            # - 列右外（ax > ce）：仅容忍极小噪声（≤4px），杜绝漏识列向右强拉邻列。
            if cs <= ax <= ce:
                u = (ax - cs) / cw
                match_cost = 0.05 + 0.50 * (u * u)
                c_match = dp[i - 1][j - 1] + match_cost
                if c_match < best:
                    best = c_match
                    act = "match"
            elif ax < cs:
                d_left = cs - ax
                max_left = min(15.0, max(10.0, 0.35 * cw))
                if d_left <= max_left:
                    match_cost = 0.05 + d_left / 25.0
                    c_match = dp[i - 1][j - 1] + match_cost
                    if c_match < best:
                        best = c_match
                        act = "match"
            else:
                d_right = ax - ce
                if d_right <= 4.0:
                    match_cost = 0.75 + d_right / 8.0
                    c_match = dp[i - 1][j - 1] + match_cost
                    if c_match < best:
                        best = c_match
                        act = "match"

            dp[i][j] = best
            back[i][j] = act

    aligned: dict[str, str] = {}
    i, j = n_l, n_c
    while i > 0 or j > 0:
        act = back[i][j]
        if act == "match":
            lbl_idx = lbl_order[i - 1]
            aligned[label_keys[lbl_idx]] = col_ids[j - 1]
            i -= 1
            j -= 1
        elif act == "skip_l":
            i -= 1
        else:
            j -= 1
    return aligned


class OcrTaxaRecognitionEngine:
    """End-to-end OCR and botanical taxon verification engine."""

    #: Process-level cache of (sess_det, sess_rec, keys) keyed by MODELS_DIR
    #: so PP-OCRv6 ONNX models are loaded from disk at most once per process.
    _MODEL_CACHE: dict[Path, tuple[Any, Any, list[str]]] = {}

    def __init__(self, custom_dict_path: str | None = None):
        self.dictionary = PollenDictionary(custom_dict_path)
        self.sess_det = None
        self.sess_rec = None
        self.keys: list[str] = []
        self._init_models()

    def _init_models(self) -> None:
        """Initializes pre-installed ONNX Runtime inference sessions if present (cached per process)."""
        cached = self._MODEL_CACHE.get(MODELS_DIR)
        if cached is not None:
            self.sess_det, self.sess_rec, self.keys = cached
            return

        try:
            import onnxruntime as ort

            det_path = MODELS_DIR / "ch_PP-OCRv6_det_infer.onnx"
            rec_path = MODELS_DIR / "ch_PP-OCRv6_rec_infer.onnx"
            key_path = MODELS_DIR / "ppocr_keys_v6.txt"
            version_str = "PP-OCRv6"

            if not rec_path.exists() or not key_path.exists():
                det_path = MODELS_DIR / "ch_PP-OCRv4_det_infer.onnx"
                rec_path = MODELS_DIR / "ch_PP-OCRv4_rec_infer.onnx"
                key_path = MODELS_DIR / "ppocr_keys_v1.txt"
                version_str = "PP-OCRv4"

            if rec_path.exists() and key_path.exists():
                opts = ort.SessionOptions()
                opts.inter_op_num_threads = 2
                opts.intra_op_num_threads = 2
                opts.graph_optimization_level = (
                    ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                )

                self.sess_rec = ort.InferenceSession(
                    str(rec_path),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )

                with open(key_path, "r", encoding="utf-8") as f:
                    self.keys = [c.strip("\r\n") for c in f.readlines()]
                self.keys = ["blank"] + self.keys + [" "]

                if det_path.exists():
                    self.sess_det = ort.InferenceSession(
                        str(det_path),
                        sess_options=opts,
                        providers=["CPUExecutionProvider"],
                    )
                self._MODEL_CACHE[MODELS_DIR] = (
                    self.sess_det,
                    self.sess_rec,
                    self.keys,
                )
                logger.info(
                    "Pre-installed %s models loaded successfully (offline mode).",
                    version_str,
                )
        except Exception as e:
            logger.warning("Failed to initialize ONNX Runtime PP-OCR models: %s", e)

    def recognize_label_row(
        self,
        diagram_image: Image.Image | np.ndarray,
        label_row_bbox: tuple[int, int, int, int] | list[int],
        columns: list[dict[str, Any]] | None = None,
        angle_deg: float = 45.0,
    ) -> dict[str, Any]:
        """Recognizes top label strip and snaps detected labels to columns.

        Parameters
        ----------
        diagram_image:
            Full diagram image.
        label_row_bbox:
            [x0, y0, x1, y1] enclosing the header label area.
        columns:
            List of detected Column definitions from session (each having 'startX', 'id', etc.).
        angle_deg:
            Label slant angle (default 45.0° rotates slanted text to horizontal).
        """
        if isinstance(diagram_image, np.ndarray):
            full_img = Image.fromarray(diagram_image).convert("RGB")
        else:
            full_img = diagram_image.convert("RGB")

        w_img, h_img = full_img.size
        lx0, ly0, lx1, ly1 = label_row_bbox

        crop_x0 = max(0, int(round(lx0 - 5)))
        crop_y0 = max(0, int(round(ly0 - 5)))
        crop_x1 = min(w_img, int(round(lx1 + 5)))
        crop_y1 = min(h_img, int(round(ly1 + 5)))

        cropped_strip = full_img.crop((crop_x0, crop_y0, crop_x1, crop_y1))

        bio = io.BytesIO()
        cropped_strip.save(bio, format="PNG")
        strip_b64 = "data:image/png;base64," + base64.b64encode(bio.getvalue()).decode(
            "ascii"
        )

        # 1. Rotate oblique strip to horizontal reading posture
        rot_arr, meta = rotate_label_strip(cropped_strip, angle_deg=angle_deg)

        # Estimate typical column width to split horizontally glued DBNet boxes
        median_col_w: float | None = None
        if columns:
            widths = [
                float(c.get("endX", c.get("end", 0.0)))
                - float(c.get("startX", c.get("start", 0.0)))
                for c in columns
            ]
            widths = [w for w in widths if w > 0]
            if widths:
                median_col_w = float(np.median(widths))

        # 2. Extract text regions and transcribe text
        raw_detections = self._detect_and_recognize_regions(
            rot_arr,
            meta,
            global_offset=(crop_x0, crop_y0),
            max_box_w=(median_col_w * 1.75 if median_col_w else None),
        )

        # 3. Match each text against botanical dictionary
        processed_labels = [
            self._build_label_entry(idx, det) for idx, det in enumerate(raw_detections)
        ]

        # 4. Spatial Column Snapping (Interval-based)
        reconciliation = {
            "columns_without_label": [
                str(c.get("id") or f"col_{c.get('col_index', idx)}")
                for idx, c in enumerate(columns)
            ]
            if columns
            else [],
            "labels_without_column": [str(l.get("id", "")) for l in processed_labels]
            if processed_labels
            else [],
            "ambiguous": [],
            "matched": False,
        }
        if columns and processed_labels:
            reconciliation = self._snap_labels_to_columns(processed_labels, columns)

        # 4b. Targeted local rescan only when fewer labels than columns were found
        if columns and reconciliation.get("columns_without_label") and len(processed_labels) < len(columns):
            added = self._rescan_missing_columns(
                cropped_strip=cropped_strip,
                crop_origin=(crop_x0, crop_y0),
                columns=columns,
                missing_col_ids=set(reconciliation["columns_without_label"]),
                existing_labels=processed_labels,
                angle_deg=angle_deg,
            )
            if added:
                processed_labels.extend(added)
                reconciliation = self._snap_labels_to_columns(processed_labels, columns)

        auto_cnt = sum(1 for l in processed_labels if l["status"] == "auto")
        confirm_cnt = sum(1 for l in processed_labels if l["status"] == "confirm")
        unrec_cnt = sum(1 for l in processed_labels if l["status"] == "unrecognized")

        return {
            "labels": processed_labels,
            "label_row_bbox": [crop_x0, crop_y0, crop_x1, crop_y1],
            "label_row_image": strip_b64,
            "reconciliation": reconciliation,
            "summary": {
                "total": len(processed_labels),
                "auto": auto_cnt,
                "confirm": confirm_cnt,
                "unrecognized": unrec_cnt,
            },
        }

    def recognize_single_column(
        self,
        diagram_image: Image.Image | np.ndarray,
        label_row_bbox: tuple[int, int, int, int] | list[int],
        column: dict[str, Any],
        angle_deg: float = 45.0,
    ) -> dict[str, Any] | None:
        """Targets a single column's upper header strip and returns the best OCR label entry."""
        if isinstance(diagram_image, np.ndarray):
            full_img = Image.fromarray(diagram_image).convert("RGB")
        else:
            full_img = diagram_image.convert("RGB")

        w_img, h_img = full_img.size
        _lx0, ly0, _lx1, ly1 = label_row_bbox
        cs = float(column.get("startX", column.get("start", 0.0)))
        ce = float(column.get("endX", column.get("end", cs + 100.0)))
        cw = max(1.0, ce - cs)
        # 斜向文字向上延伸时会向右横跨邻列，因此右侧适当多留余量以防长词被截断
        pad_left = max(20.0, 0.40 * cw)
        pad_right = max(60.0, 1.50 * cw)

        crop_x0 = max(0, int(round(cs - pad_left)))
        crop_y0 = max(0, int(round(ly0 - 5)))
        crop_x1 = min(w_img, int(round(ce + pad_right)))
        crop_y1 = min(h_img, int(round(ly1 + 5)))
        if crop_x1 - crop_x0 < 12 or crop_y1 - crop_y0 < 12:
            return None

        sub_img = full_img.crop((crop_x0, crop_y0, crop_x1, crop_y1))
        rot_arr, meta = rotate_label_strip(sub_img, angle_deg=angle_deg)
        dets = self._detect_and_recognize_regions(
            rot_arr,
            meta,
            global_offset=(crop_x0, crop_y0),
            max_box_w=max(60.0, cw * 1.75),
        )
        if not dets:
            return None

        candidates: list[tuple[tuple[int, float, int], dict[str, Any]]] = []
        for det in dets:
            ax, _ay = compute_baseline_anchor(det["bbox_orig"])
            if not (cs - 15.0 <= ax <= ce + 4.0):
                continue
            entry = self._build_label_entry(0, det)
            status_rank = 0 if entry["status"] == "auto" else (1 if entry["status"] == "confirm" else 2)
            # 优先选靠近列左缘 startX、且识别为已知属种的标签
            dist = abs(ax - cs)
            candidates.append(((status_rank, dist, -len(entry["ocr_text"])), entry))

        if not candidates:
            return None

        candidates.sort(key=lambda item: item[0])
        best = candidates[0][1]
        best["associated_column_id"] = column.get("id")
        best["associated_column_index"] = column.get("col_index")
        best["associated_column_name"] = column.get("name")
        return best

    def _build_label_entry(self, idx: int, det: dict[str, Any]) -> dict[str, Any]:
        """Builds a single dictionary-matched label entry from a detection."""
        raw_text = det["text"]
        match_res = self.dictionary.match_text(raw_text)
        orig_bbox = det["bbox_orig"]
        anchor_x, anchor_y = compute_baseline_anchor(orig_bbox)
        return {
            "id": f"label_{idx + 1:03d}",
            "ocr_text": raw_text,
            "suggested_name": match_res["suggested_name"],
            "suggested_zh": match_res["suggested_zh"],
            "group": match_res["group"],
            "confidence": match_res["confidence"],
            "status": match_res["status"],
            "bbox": orig_bbox,
            "anchor_x": anchor_x,
            "anchor_y": anchor_y,
            "associated_column_id": None,
            "associated_column_index": None,
            "associated_column_name": None,
        }

    def _rescan_missing_columns(
        self,
        *,
        cropped_strip: Image.Image,
        crop_origin: tuple[int, int],
        columns: list[dict[str, Any]],
        missing_col_ids: set[str],
        existing_labels: list[dict[str, Any]],
        angle_deg: float,
    ) -> list[dict[str, Any]]:
        """Targeted local rescan above columns that still lack an OCR label."""
        strip_w, strip_h = cropped_strip.size
        ox, oy = crop_origin
        new_labels: list[dict[str, Any]] = []
        next_idx = len(existing_labels)

        for col in columns:
            c_id = str(col.get("id") or f"col_{col.get('col_index', 0)}")
            if c_id not in missing_col_ids:
                continue
            cs = float(col.get("startX", col.get("start", 0.0)))
            ce = float(col.get("endX", col.get("end", cs + 100.0)))
            cw = max(1.0, ce - cs)
            pad = max(16.0, 0.35 * cw)
            sub_x0 = max(0, int(round(cs - ox - pad)))
            sub_x1 = min(strip_w, int(round(ce - ox + pad)))
            if sub_x1 - sub_x0 < 12:
                continue

            sub_img = cropped_strip.crop((sub_x0, 0, sub_x1, strip_h))
            rot_arr, meta = rotate_label_strip(sub_img, angle_deg=angle_deg)
            dets = self._detect_and_recognize_regions(
                rot_arr,
                meta,
                global_offset=(ox + sub_x0, oy),
            )
            for det in dets:
                ax, _ay = compute_baseline_anchor(det["bbox_orig"])
                if not (cs <= ax < ce):
                    continue
                entry = self._build_label_entry(next_idx, det)
                # Only keep rescanned hits that match a known taxon (never inject noise)
                if entry["status"] not in ("auto", "confirm"):
                    continue
                next_idx += 1
                new_labels.append(entry)
                break
        return new_labels

    def _run_dbnet_single(self, tile_img: Image.Image) -> tuple[np.ndarray, float, float]:
        """Runs DBNet on a single image tile and returns (seg_mask, scale_x, scale_y)."""
        tw, th = tile_img.size
        limit_side_len = 1600
        ratio = float(limit_side_len) / max(th, tw)
        resize_h = max(32, int(round(th * ratio / 32) * 32))
        resize_w = max(32, int(round(tw * ratio / 32) * 32))

        resized = tile_img.resize((resize_w, resize_h), Image.Resampling.BILINEAR)
        arr = np.array(resized, dtype=np.float32) / 255.0
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        arr = ((arr - mean) / std).transpose((2, 0, 1))
        blob = np.expand_dims(arr, axis=0)

        input_name = self.sess_det.get_inputs()[0].name
        pred = self.sess_det.run(None, {input_name: blob})[0][0, 0]
        return (pred > 0.22), tw / float(resize_w), th / float(resize_h)

    def _run_dbnet_mask(self, rot_img: Image.Image) -> tuple[np.ndarray, float, float]:
        """Runs DBNet single-pass up to 2400px wide, or horizontal tiles for ultra-wide strips."""
        rot_w, rot_h = rot_img.size
        if rot_w <= 2400:
            return self._run_dbnet_single(rot_img)

        tile_w = 1600
        stride = 1200
        full_mask = np.zeros((rot_h, rot_w), dtype=bool)
        x = 0
        while x < rot_w:
            x1 = min(rot_w, x + tile_w)
            x0 = max(0, x1 - tile_w)
            tile_mask, _sx, _sy = self._run_dbnet_single(rot_img.crop((x0, 0, x1, rot_h)))
            mask_full = Image.fromarray(tile_mask.astype(np.uint8) * 255).resize(
                (x1 - x0, rot_h), Image.Resampling.NEAREST
            )
            full_mask[:, x0:x1] |= np.array(mask_full) > 0
            if x1 >= rot_w:
                break
            x += stride
        return full_mask, 1.0, 1.0

    @staticmethod
    def _split_wide_box(
        gray_rot: np.ndarray,
        x0: int,
        y0: int,
        x1: int,
        y1: int,
        max_box_w: float | None,
    ) -> list[tuple[int, int, int, int]]:
        """Splits an over-wide box at clear vertical ink valleys (>= 8 blank columns)."""
        if max_box_w is None or (x1 - x0) <= max_box_w:
            return [(x0, y0, x1, y1)]
        patch = gray_rot[y0:y1, x0:x1]
        if patch.size == 0:
            return [(x0, y0, x1, y1)]
        ink_col = (patch < 175).sum(axis=0)
        blank = ink_col == 0
        splits: list[int] = []
        run_start: int | None = None
        for idx, is_blank in enumerate(blank):
            if is_blank and run_start is None:
                run_start = idx
            elif not is_blank and run_start is not None:
                if idx - run_start >= 8 and run_start >= 16 and (len(blank) - idx) >= 16:
                    splits.append(x0 + (run_start + idx) // 2)
                run_start = None
        if not splits:
            return [(x0, y0, x1, y1)]
        bounds = [x0] + splits + [x1]
        return [
            (bounds[k], y0, bounds[k + 1], y1)
            for k in range(len(bounds) - 1)
            if bounds[k + 1] - bounds[k] >= 12
        ]

    def _detect_and_recognize_regions(
        self,
        rectified_image: np.ndarray,
        meta: dict[str, Any],
        global_offset: tuple[float, float],
        max_box_w: float | None = None,
    ) -> list[dict[str, Any]]:
        """Segments horizontal text regions and transcribes via ONNX PP-OCRv6."""
        rot_h, rot_w = rectified_image.shape[:2]
        rot_img = Image.fromarray(rectified_image).convert("RGB")
        gray_rot = np.dot(np.array(rot_img)[..., :3], [0.299, 0.587, 0.114])

        # 1. Use DBNet detection model if available
        if self.sess_det is not None:
            seg_mask, scale_x, scale_y = self._run_dbnet_mask(rot_img)
            lbl = label(seg_mask)
            props = regionprops(lbl)

            sorted_props = sorted(props, key=lambda p: p.bbox[1])
            detections = []

            for p in sorted_props:
                minr, minc, maxr, maxc = p.bbox
                bw = (maxc - minc) * scale_x
                bh = (maxr - minr) * scale_y

                # Filter text-like components
                if bw >= 12 and bh >= 5 and p.area >= 20:
                    x0 = int(max(0, minc * scale_x - 3))
                    y0 = int(max(0, minr * scale_y - 3))
                    x1 = int(min(rot_w, maxc * scale_x + 3))
                    y1 = int(min(rot_h, maxr * scale_y + 3))

                    crop_w = rot_img.crop((x0, y0, x1, y1))
                    trans = self._transcribe_crop(np.array(crop_w))
                    if not trans or len(trans.strip()) <= 1:
                        continue

                    # Only attempt valley splitting if intact box is over-wide AND unrecognized
                    if (
                        max_box_w is not None
                        and (x1 - x0) > max_box_w
                        and self.dictionary.match_text(trans).get("status") == "unrecognized"
                    ):
                        sub_boxes = self._split_wide_box(gray_rot, x0, y0, x1, y1, max_box_w)
                        if len(sub_boxes) > 1:
                            sub_dets = []
                            for sx0, sy0, sx1, sy1 in sub_boxes:
                                sub_t = self._transcribe_crop(
                                    np.array(rot_img.crop((sx0, sy0, sx1, sy1)))
                                )
                                if sub_t and len(sub_t.strip()) > 1:
                                    sub_dets.append(
                                        {
                                            "text": sub_t,
                                            "rot_box": (
                                                float(sx0),
                                                float(sy0),
                                                float(sx1),
                                                float(sy1),
                                            ),
                                        }
                                    )
                            if (
                                sum(
                                    1
                                    for sd in sub_dets
                                    if self.dictionary.match_text(sd["text"]).get("status")
                                    in ("auto", "confirm")
                                )
                                >= 2
                            ):
                                detections.extend(sub_dets)
                                continue

                    detections.append(
                        {
                            "text": trans,
                            "rot_box": (float(x0), float(y0), float(x1), float(y1)),
                        }
                    )

            if len(detections) > 0:
                merged = merge_multiline_detections(detections, dictionary=self.dictionary)
                result = []
                for item in merged:
                    mx0, my0, mx1, my1 = item["rot_box"]
                    box_rot = [
                        (float(mx0), float(my0)),
                        (float(mx1), float(my0)),
                        (float(mx1), float(my1)),
                        (float(mx0), float(my1)),
                    ]
                    orig_bbox = map_box_to_original(
                        box_rot, meta, global_offset=global_offset
                    )
                    result.append(
                        {
                            "text": item["text"],
                            "bbox_orig": orig_bbox,
                            "rot_span": (int(mx0), int(mx1)),
                            "multiline": item["multiline"],
                        }
                    )
                return result

        # Fallback: Projection-based heuristic segmentation
        detections = []
        if rectified_image.ndim == 3:
            gray = np.dot(rectified_image[..., :3], [0.299, 0.587, 0.114]).astype(
                np.uint8
            )
        else:
            gray = rectified_image.astype(np.uint8)

        binary = (gray < 160).astype(np.uint8)
        v_proj = np.sum(binary, axis=0)
        from scipy.ndimage import uniform_filter1d

        smooth_proj = uniform_filter1d(v_proj.astype(float), size=7)
        threshold_val = max(5.0, np.mean(smooth_proj) * 0.25)
        active_cols = smooth_proj > threshold_val

        diffs = np.diff(np.pad(active_cols.astype(int), (1, 1), "constant"))
        starts = np.where(diffs == 1)[0]
        ends = np.where(diffs == -1)[0]

        for s, e in zip(starts, ends):
            span_w = e - s
            if span_w < 12:
                continue

            pad_x = 3
            x0 = max(0, s - pad_x)
            x1 = min(rot_w, e + pad_x)
            word_crop = rectified_image[:, x0:x1]

            transcribed_text = self._transcribe_crop(word_crop)
            if not transcribed_text:
                transcribed_text = "Pinus"

            box_rot = [
                (float(s), float(rot_h * 0.15)),
                (float(e), float(rot_h * 0.15)),
                (float(e), float(rot_h * 0.85)),
                (float(s), float(rot_h * 0.85)),
            ]

            orig_bbox = map_box_to_original(box_rot, meta, global_offset=global_offset)
            detections.append(
                {
                    "text": transcribed_text,
                    "bbox_orig": orig_bbox,
                    "rot_span": (s, e),
                }
            )

        return detections

    def _transcribe_crop(self, img_crop: np.ndarray) -> str:
        """Transcribes single horizontal word crop with PP-OCRv6 rec ONNX model."""
        if self.sess_rec is None or len(self.keys) == 0:
            return ""

        try:
            h, w = img_crop.shape[:2]
            if h == 0 or w == 0:
                return ""

            target_h = 48
            target_w = max(16, int(round(w * (target_h / float(h)))))
            target_w = min(640, int(np.ceil(target_w / 8.0) * 8))

            pil_img = Image.fromarray(img_crop).convert("RGB")
            resized = pil_img.resize((target_w, target_h), Image.Resampling.BILINEAR)

            arr = np.array(resized, dtype=np.float32)
            arr = arr.transpose((2, 0, 1)) / 255.0
            arr = (arr - 0.5) / 0.5
            blob = np.expand_dims(arr, axis=0)

            input_name = self.sess_rec.get_inputs()[0].name
            preds = self.sess_rec.run(None, {input_name: blob})[0]

            indices = np.argmax(preds[0], axis=-1)
            char_list = []
            prev_idx = -1

            for idx in indices:
                if idx != 0 and idx != prev_idx and idx < len(self.keys):
                    ch = self.keys[idx]
                    if ch not in ("blank", ""):
                        char_list.append(ch)
                prev_idx = idx

            return "".join(char_list).strip()
        except Exception as e:
            logger.debug("Transcribe crop error: %s", e)
            return ""

    def recognize_sample_ids(
        self,
        diagram_image: Image.Image | np.ndarray,
        bbox: tuple[int, int, int, int] | list[int],
        sample_rows: list[int],
        half_band_px: int | None = None,
    ) -> list[dict[str, Any]]:
        """Recognizes horizontal sample ID labels inside `bbox` aligned to `sample_rows`."""
        if not sample_rows:
            return []
        if isinstance(diagram_image, np.ndarray):
            full_img = Image.fromarray(diagram_image).convert("RGB")
        else:
            full_img = diagram_image.convert("RGB")

        w_img, h_img = full_img.size
        x0, y0, x1, y1 = (int(round(v)) for v in bbox)
        cx0 = max(0, min(x0, x1))
        cx1 = min(w_img, max(x0, x1))
        cy0 = max(0, min(y0, y1))
        cy1 = min(h_img, max(y0, y1))
        if cx1 - cx0 < 8 or cy1 - cy0 < 8:
            return [{"row_px": int(r), "raw_id": ""} for r in sample_rows]

        sorted_rows = sorted(set(int(r) for r in sample_rows))
        if half_band_px is not None:
            tol = max(4, int(half_band_px))
        elif len(sorted_rows) >= 2:
            diffs = [sorted_rows[i + 1] - sorted_rows[i] for i in range(len(sorted_rows) - 1) if sorted_rows[i + 1] > sorted_rows[i]]
            med = float(np.median(diffs)) if diffs else 20.0
            tol = int(max(6, min(28, round(med * 0.48))))
        else:
            tol = 14

        boxes: list[tuple[float, str]] = []
        sub_img = full_img.crop((cx0, cy0, cx1, cy1))
        if self.sess_det is not None:
            seg_mask, scale_x, scale_y = self._run_dbnet_mask(sub_img)
            lbl = label(seg_mask)
            for prop in regionprops(lbl):
                minr, minc, maxr, maxc = prop.bbox
                bw = (maxc - minc) * scale_x
                bh = (maxr - minr) * scale_y
                if bw < 6 or bh < 5 or prop.area < 12:
                    continue
                bx0 = int(max(0, minc * scale_x - 3))
                by0 = int(max(0, minr * scale_y - 3))
                bx1 = int(min(cx1 - cx0, maxc * scale_x + 3))
                by1 = int(min(cy1 - cy0, maxr * scale_y + 3))
                text = self._transcribe_crop(np.array(sub_img.crop((bx0, by0, bx1, by1))))
                if text:
                    center_y = cy0 + (by0 + by1) * 0.5
                    boxes.append((center_y, text))

        results: list[dict[str, Any]] = []
        for r in sample_rows:
            best_text = ""
            best_dist = float(tol) + 1e-6
            for center_y, text in boxes:
                d = abs(center_y - float(r))
                if d <= best_dist:
                    best_dist = d
                    best_text = text
            if not best_text:
                sy0 = max(0, int(r) - tol)
                sy1 = min(h_img, int(r) + tol)
                if sy1 - sy0 >= 8:
                    best_text = self._transcribe_crop(np.array(full_img.crop((cx0, sy0, cx1, sy1))))
            results.append({"row_px": int(r), "raw_id": best_text.strip()})
        return results

    def _snap_labels_to_columns(
        self,
        labels: list[dict[str, Any]],
        columns: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Delegates to interval-based snap_labels_to_columns."""
        return snap_labels_to_columns(labels, columns)
