"""System, inspection, and frontend state projection RPC methods."""

from __future__ import annotations

import time
from typing import Any

from ..protocol import INVALID_PARAMS, JsonRpcError
from ..session_parts.xscale import resolve_column_scale


def register(dispatcher: Any, session: Any) -> None:
    """Register system and diagram state methods."""

    def rpc_shutdown() -> dict[str, Any]:
        if not getattr(session, "is_desktop_mode", False):
            raise JsonRpcError(403, "Shutdown is only permitted in desktop mode.")

        from ..rpc_server import graceful_shutdown

        app_server = getattr(session, "server", None)
        graceful_shutdown(server=app_server, exit_code=0, delayed_seconds=0.5)
        return {"success": True, "message": "Server shutting down..."}

    dispatcher.register_method("shutdown", rpc_shutdown)
    dispatcher.register_method(
        "system.ping", lambda: {"pong": True, "timestamp": time.time()}
    )

    from ..logging_config import get_log_dir, get_log_file_path, open_log_dir

    def rpc_get_log_info() -> dict[str, Any]:
        log_file = get_log_file_path()
        size = log_file.stat().st_size if log_file.exists() else 0
        return {
            "log_dir": str(get_log_dir()),
            "log_file": str(log_file),
            "file_size_bytes": size,
        }

    def rpc_open_log_dir() -> dict[str, Any]:
        ok = open_log_dir()
        return {"success": ok, "log_dir": str(get_log_dir())}

    def rpc_log_client_error(
        message: str,
        stack: str | None = None,
        url: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        import logging
        clogger = logging.getLogger("straditize_client")
        extra_info = f" | url={url}" if url else ""
        if context:
            extra_info += f" | context={context}"
        clogger.error(f"[FrontendError] {message}{extra_info}\nStack: {stack or 'None'}")
        return {"logged": True}

    dispatcher.register_method("system.getLogInfo", rpc_get_log_info)
    dispatcher.register_method("system.openLogDir", rpc_open_log_dir)
    dispatcher.register_method("system.logClientError", rpc_log_client_error)

    def cleanup_payload() -> dict[str, Any]:
        """Cleanup keys that MUST travel with every diagram payload.

        Both branches (zero-state and loaded) return these, and they used to be
        written out twice — which is exactly how the zero-state branch ended up
        missing five of them: the frontend then read `undefined` where it meant
        "empty", so the Step-4 panel was structurally different before any image
        was loaded. One helper, one shape, no drift.
        """
        return {
            "line_candidates": [
                dict(c) for c in getattr(session, "line_candidates", []) or []
            ],
            "selected_candidate_ids": sorted(
                getattr(session, "selected_candidate_ids", set()) or set()
            ),
            "exclusion_regions": [
                dict(e) for e in getattr(session, "exclusion_regions", []) or []
            ],
            "line_strokes": [
                dict(s) for s in getattr(session, "line_strokes", []) or []
            ],
            "cleanup": {
                "roi_id": getattr(session, "active_roi_id", None),
                "stats": getattr(session, "cleanup_stats", {}) or {},
                "legend": {
                    "candidate": "#f59e0b",
                    "removed": "#ef4444",
                    "exclusion": "#9ca3af",
                    "kept": "#ffffff",
                },
            },
        }

    def get_diagram_data() -> dict[str, Any]:
        """Provides diagram state representation for web frontend.

        Adheres strictly to Blacklist Rule #39: no silent fallback to sample figures
        when session.image is None. Zero-state is returned as-is.
        """
        cleanup = cleanup_payload()
        if session.image is None:
            return _payload_zero_state(session, cleanup)

        formatted_cols = [_payload_column(session, c) for c in session.columns]
        return _payload_loaded(session, formatted_cols, cleanup)

    dispatcher.register_method("straditize.getDiagramData", get_diagram_data)

    def get_status() -> dict[str, Any]:
        return {
            "has_image": session.image is not None,
            "width": session.width,
            "height": session.height,
            "columns_count": len(session.columns),
            "digitized_columns": list(session.column_points.keys()),
            "is_calibrated": session.is_calibrated,
            "taxa": session.taxa_names,
            "has_depth_grid": len(session.depth_grid) > 0,
            "depth_grid_count": len(session.depth_grid),
            "age_depth_model": session.age_depth_model_summary(),
        }

    dispatcher.register_method("core.getStatus", get_status)

    #: reset 之后必须消失的「惰性属性」。
    #:
    #: 它们**不在 `Session.__init__` 里**（只在首次用到时创建），而 `core.reset` 的实现就是
    #: 重跑 `__init__` —— 于是这些属性会作为「额外属性」留到下一张图：
    #: - `samples`：`export_data` 直接拿它当 depth 列，换图后会把上一张图的层位写进新 CSV；
    #: - `manual_points`：按 col_index 存的手点锚点，换图后索引指向别的列；
    #: - `tick_band`：上一张图的刻度带像素范围；
    #: - `_points_invalidated`：被作废的列名集合，换图后无意义。
    #:
    #: 用「删掉」而不是「置空」：新会话本来就没有这些属性，删掉才能与 `Session()` 逐属性一致
    #: （`hasattr` 守卫在两侧都已存在）。
    _LAZY_STATE_ATTRS = ("samples", "manual_points", "tick_band", "_points_invalidated")

    def reset_session() -> dict[str, bool]:
        session.reset() if hasattr(session, "reset") else session.__init__()
        for attr in _LAZY_STATE_ATTRS:
            session.__dict__.pop(attr, None)
        return {"reset": True}

    dispatcher.register_method("core.reset", reset_session)

    def rpc_get_config() -> dict[str, Any]:
        from ..config import load_config

        cfg = load_config()
        server = getattr(session, "server", None)
        port = (
            getattr(server, "actual_port", getattr(server, "port", 8765))
            if server
            else 8765
        )
        host = getattr(server, "host", "127.0.0.1") if server else "127.0.0.1"
        return {
            "remote_access_enabled": cfg.get("remote_access_enabled", False),
            "has_remote_password": bool(cfg.get("remote_password", "")),
            "allowed_hosts": cfg.get("allowed_hosts", ["127.0.0.1", "localhost"]),
            "locale": cfg.get("locale", "zh-CN"),
            "theme": cfg.get("theme", "light"),
            "llm_base_url": cfg.get("llm_base_url", "https://api.openai.com/v1"),
            "llm_api_key": cfg.get("llm_api_key", ""),
            "llm_model": cfg.get("llm_model", "gpt-4o"),
            "llm_prompt_template": cfg.get("llm_prompt_template", ""),
            "rscript_path": cfg.get("rscript_path", ""),
            "rpc_endpoint": f"http://127.0.0.1:{port}/rpc",
            "webmcp_endpoint": "/mcp",
            "server_bound_host": host,
            "server_bound_port": port,
            "is_desktop_mode": getattr(session, "is_desktop_mode", False),
            "connected": True,
        }

    dispatcher.register_method("system.getConfig", rpc_get_config)

    def rpc_update_config(
        remote_access_enabled: bool | None = None,
        remote_password: str | None = None,
        allowed_hosts: list[str] | str | None = None,
        locale: str | None = None,
        theme: str | None = None,
        llm_base_url: str | None = None,
        llm_api_key: str | None = None,
        llm_model: str | None = None,
        llm_prompt_template: str | None = None,
        rscript_path: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        import re
        from pathlib import Path

        from ..config import save_config

        updates: dict[str, Any] = {}
        if remote_access_enabled is not None:
            updates["remote_access_enabled"] = bool(remote_access_enabled)
        if remote_password is not None:
            updates["remote_password"] = str(remote_password).strip()
        if allowed_hosts is not None:
            if isinstance(allowed_hosts, str):
                parsed = [
                    h.strip()
                    for h in re.split(r"[,;\n\r]+", allowed_hosts)
                    if h.strip()
                ]
                updates["allowed_hosts"] = parsed
            elif isinstance(allowed_hosts, list):
                updates["allowed_hosts"] = [
                    str(h).strip() for h in allowed_hosts if str(h).strip()
                ]
        if locale is not None:
            updates["locale"] = str(locale)
        if theme is not None:
            updates["theme"] = str(theme)
        if llm_base_url is not None:
            updates["llm_base_url"] = str(llm_base_url).strip()
        if llm_api_key is not None:
            updates["llm_api_key"] = str(llm_api_key).strip()
        if llm_model is not None:
            updates["llm_model"] = str(llm_model).strip()
        if llm_prompt_template is not None:
            updates["llm_prompt_template"] = str(llm_prompt_template)
        if rscript_path is not None:
            # 填一个不存在的路径必须当场报错，且**不写盘**（旧值保留）：
            # 悄悄存下一个坏路径，用户下次出图才失败，且看不出是哪一步坏了。
            candidate = str(rscript_path).strip()
            if candidate:
                probe = Path(candidate).expanduser()
                if not probe.is_file():
                    raise JsonRpcError(
                        INVALID_PARAMS,
                        f"Rscript 路径不存在：{candidate}。请填写 Rscript 可执行文件的绝对路径，或清空该字段改用自动探测。",
                        {"reason": "rscript_path"},
                    )
                updates["rscript_path"] = str(probe.resolve())
            else:
                updates["rscript_path"] = ""

        saved = save_config(updates)
        server = getattr(session, "server", None)
        if server is not None and hasattr(server, "sync_config"):
            server.sync_config(saved)
        res_cfg = dict(saved)
        pwd = res_cfg.pop("remote_password", "")
        res_cfg["has_remote_password"] = bool(pwd)
        return {
            "success": True,
            "config": res_cfg,
            "message": "配置已成功保存并应用",
        }

    dispatcher.register_method("system.updateConfig", rpc_update_config)

    def rpc_check_update(
        repo: str = "chmzs/straditize-pro",
    ) -> dict[str, Any]:
        """Check latest GitHub release tag via release page 302 Location (avoids API rate limit)."""
        import re
        import socket
        import urllib.error
        import urllib.request

        clean_repo = str(repo or "chmzs/straditize-pro").strip().strip("/")
        releases_url = f"https://github.com/{clean_repo}/releases/latest"

        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
                return None

        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(urllib.request.getproxies()),
            _NoRedirect(),
        )
        req = urllib.request.Request(
            releases_url,
            method="HEAD",
            headers={"User-Agent": "StraditizePro-UpdateChecker"},
        )
        try:
            with opener.open(req, timeout=8) as resp:
                final_url = str(getattr(resp, "url", "") or releases_url)
                m = re.search(r"/releases/tag/v?([^/?#]+)", final_url)
                if m:
                    return {
                        "ok": True,
                        "latest_tag": m.group(1),
                        "html_url": final_url,
                    }
                return {
                    "ok": False,
                    "error_kind": "parse",
                    "message": "无法从 GitHub Releases 页面解析最新版本号。",
                    "html_url": releases_url,
                }
        except urllib.error.HTTPError as exc:
            if exc.code in (301, 302, 303, 307, 308):
                location = str(exc.headers.get("Location") or "")
                m = re.search(r"/releases/tag/v?([^/?#]+)", location)
                if m:
                    return {
                        "ok": True,
                        "latest_tag": m.group(1),
                        "html_url": location or releases_url,
                    }
                return {
                    "ok": False,
                    "error_kind": "parse",
                    "message": "Releases 重定向地址中未包含版本号标签。",
                    "html_url": location or releases_url,
                }
            if exc.code in (403, 429):
                return {
                    "ok": False,
                    "error_kind": "rate_limit",
                    "message": f"GitHub 请求受限 (HTTP {exc.code})，请直接访问 Releases 页面查看。",
                    "html_url": releases_url,
                }
            return {
                "ok": False,
                "error_kind": "http",
                "message": f"GitHub 返回 HTTP {exc.code}，请稍后再试或手动查看 Releases 页面。",
                "html_url": releases_url,
            }
        except (TimeoutError, socket.timeout):
            return {
                "ok": False,
                "error_kind": "timeout",
                "message": "连接 GitHub 超时（>8s），请检查代理设置或手动访问 Releases 页面。",
                "html_url": releases_url,
            }
        except Exception as exc:
            return {
                "ok": False,
                "error_kind": "network",
                "message": f"无法连接 GitHub（{exc}），可手动访问 Releases 页面查看。",
                "html_url": releases_url,
            }

    dispatcher.register_method("system.checkUpdate", rpc_check_update)


_COLUMN_PALETTE: tuple[str, ...] = (
    "#38bdf8",
    "#34d399",
    "#fbbf24",
    "#a78bfa",
    "#f472b6",
    "#fb7185",
    "#2dd4bf",
    "#818cf8",
    "#f97316",
    "#4ade80",
    "#e879f9",
    "#60a5fa",
)


def _payload_zero_state(session: Any, cleanup: dict[str, Any]) -> dict[str, Any]:
    """没载图时的零状态载荷。必须与正常载荷共用 cleanup 的键。

    历史上两条分支各写一份，零状态因此少了五个键，载图前步骤 4 面板的结构与之后不同。
    """
    return {
        "imageSrc": None,
        "imageWidth": 0,
        "imageHeight": 0,
        "columns": [],
        "activeTaxaId": "",
        "selectedEntity": None,
        "session_epoch": int(getattr(session, "session_epoch", 0)),
        "samples_epoch": int(getattr(session, "samples_epoch", 0)),
        "isDesktopMode": getattr(session, "is_desktop_mode", False),
        "roi": None,
        "rois": [],
        # 同一概念曾出现两种拼写（camel 与 snake），外部读者各读一种 → 谁读到不存在的
        # 那个就得到 undefined，把"没变"当成缺陷。这里两种都发、值相等（见
        # docs/JSON_RPC_SPECIFICATION.md §4B）。权威拼写仍是 camel，snake 为兼容别名。
        "primaryRoiId": None,
        "primary_roi_id": None,
        "activeRoiId": None,
        "active_roi_id": None,
        "calibration": {
            "isCalibrated": False,
            "top_px": None,
            "top_cm": None,
            "bottom_px": None,
            "bottom_cm": None,
            "unit": getattr(session, "depth_unit", "cm"),
            "primaryAxis": getattr(session, "primary_axis", "depth"),
            "depthInterval": 2,
            "depthGridEnabled": False,
        },
        "lineRemoval": {
            "strength": None,
            "remove_vertical": True,
            "corrections": [],
        },
        **cleanup,
    }


def _payload_column(session: Any, c: dict[str, Any]) -> dict[str, Any]:
    """单列的前端载荷：标度、标度来历、控制点、丢弃记录与色块证据。

    列内每个键都是契约的一部分：少一个，前端读到 undefined 就静默退化成默认值
    （x_ticks / x_group_id / axis_stroke_px / suspect_block 都这么丢过）。
    """
    c_idx = c["col_index"]
    c_start = int(c["start"])
    c_end = int(c["end"])
    name = c.get("name", f"Col {c_idx}")

    # 种子：这一列一个点都没有时先数字化（新图第一次打开必须有点可画）。
    # 这一步是**生产者**（digitize 产出逐行墨迹）；取点/补点的唯一**解析器**是下面的
    # _ensure_export_column_points —— 两者不是两条取点路径。
    if c_idx not in session.column_points and not session.control_points.get(c_idx):
        try:
            session.digitize(c_idx)
        except Exception:  # noqa: BLE001 - 无图会话由下面的补点解析器兜住
            pass

    # 画布主渲染用与导出同一条曲线（column_points）：按导出的补点规则补齐后原样下发。
    # 不许在这里另造一条曲线：那正是「画布 23.44 / 导出 23.77」的来源。
    curve_error: str | None = None
    try:
        session._ensure_export_column_points()
    except Exception as exc:  # noqa: BLE001 - 取不到就报错，不画替代曲线
        curve_error = str(exc)
    if not session.column_points.get(c_idx) and curve_error is None:
        curve_error = "本列没有任何可渲染的读数（未数字化且没有控制点）"

    ctrls = session.control_points.get(c_idx, {})
    # 「哪些点是用户手工给/改的」是会话自己的事实（`session.manual_points`），
    # 不能在这里统一写 False：用户重开工程包后看到的「锚点: 0 手动 / 46 总计」
    # 就是这么来的，而重分列会把这些点当算法结果重算掉（2026-11-10 用户缺陷）。
    manual_store = getattr(session, "manual_points", None) or {}
    manual = manual_store.get(c_idx, {}) if isinstance(manual_store, dict) else {}
    col_point_sources = {
        int(p["row"]): p.get("source")
        for p in (session.column_points.get(c_idx) or [])
        if p.get("row") is not None and p.get("source")
    }
    restored_sources = c.get("_restored_point_sources")
    if isinstance(restored_sources, dict):
        for r_k, s_v in restored_sources.items():
            col_point_sources.setdefault(int(r_k), s_v)
    pts = []
    for r_val, x_val in ctrls.items():
        rec = manual.get(int(r_val)) or manual.get(r_val) or {}
        pt_payload: dict[str, Any] = {
            "id": f"pt_{c_idx}_{r_val}",
            "x": float(x_val),
            "y": int(r_val),
            "type": str(rec.get("kind") or "peak"),
            "isManual": bool(rec),
            "createdAt": 1700000000000 + int(r_val),
        }
        src_val = rec.get("source") or col_point_sources.get(int(r_val))
        if src_val:
            pt_payload["source"] = str(src_val)
        pts.append(pt_payload)
    pts.sort(key=lambda p: p["y"])

    scale = resolve_column_scale(session, c, c_idx)
    species_val = c.get("species", name)

    return {
        "id": c.get("id") or f"taxa_{c_idx}",
        # 后端自己的权威列序号；前端拿它寻址。不要用数组下标代替：
        # column_add 造的列没有 id，payload 会合成 taxa_N，按 id 反而找不到。
        "col_index": c_idx,
        "name": name,
        "species": species_val,
        "color": _COLUMN_PALETTE[c_idx % len(_COLUMN_PALETTE)],
        "startX": c_start,
        "endX": c_end,
        "scale_type": scale.scale_type,
        "plot_type": scale.plot_type,
        # 放大倍数只发这一个键：布尔与驼峰别名都已删除（前端读 `exaggeration_mult`）。
        "exaggeration_mult": scale.exaggeration_mult,
        # 标度的唯一事实源：两个真实刻度端点。null = 未标定。
        # 删掉它整条链路就断（载荷剥字段 → 前端 hasTicks 恒 false → 标尺画不出来）。
        "x_ticks": c.get("x_ticks"),
        # 该列所属组。此前**整个列载荷没有这个字段**，于是前端读到 undefined，
        # 只能把每一列都当成"默认组"——分组界面永远显示错误的归属，
        # 用户无法判断哪列在哪组（这就是"分组操作不好用"的根因之一）。
        "x_group_id": c.get("x_group_id"),
        # 列级轴粗覆盖（ARCHITECTURE §6.4）：组值是初值，单列可覆盖。
        # 必须下发，否则前端"仅本列"输入框读不到已存的值、画布绿线也只能
        # 按组值画——用户改完刷新就"看不见了"（值在库里，界面却在说谎）。
        # None = 未覆盖，跟随组值；这不是噪音键，见 TaxaColumn 的注释。
        "axis_stroke_px": c.get("axis_stroke_px"),
        # B-02：该列此前的标定因取数区/列边界变动被守卫丢弃时，
        # 这里必须**原样透传**丢的是什么、丢在哪个区间，否则用户看到的
        # 只是"标定没了"，无从判断需不需要重新标定。值为 None 表示
        # 该列没有发生丢弃（正常列不带噪音键值）。
        "x_ticks_dropped": c.get("x_ticks_dropped"),
        # task-21：该列被判定为"填满整列的色块/空框"时，把**完整证据**
        # 透传给前端，让界面能提示用户确认。
        #
        # 必须传整个 dict 而不是压成布尔值：前端要 `reason` 才能给出准确
        # 文案（"该列填满整列，可能是色块而非曲线"），也才能显示
        # cv / fill_ratio 让用户自己判断。只传 true/false 等于让用户
        # 面对一句无法核实的断言。
        #
        # 值只含不可变标量（reason/cv/fill_ratio/mean_ink_width/
        # column_width），故透传层**原样转发、不新建嵌套容器**——撤销栈的
        # 列快照是浅拷贝，任何新建的可变容器都会与历史共享引用（B-02 教训）。
        #
        # 这条键若被删，用户就看不到任何提示：列还在、数值照样污染 CSV。
        # 判别力对照见 `tests/unit/test_column_block_detection.py`
        # 的 `TestPayloadExposesSuspectBlock`。
        "suspect_block": c.get("suspect_block"),
        "startValue": scale.val0,
        "tickValue": scale.val1,
        # ---- 读数的来历（B-01 主线）----
        #
        # `startValue`/`tickValue`/`maxPercent` 都是**算出来的数字**，它们
        # 不携带"这个数是谁给的"。同一个 20 可能来自用户量的刻度，也可能
        # 来自 `detect_columns` 里硬编码的 `tickValue: 20.0`——前者是科研
        # 读数，后者是程序默认值。下发前它们在载荷里长得一模一样。
        #
        # **不要**改成"移除 startValue/tickValue 来表达未标定"：prod-gate
        # 实测过，移除后步骤 6 的显示毫无变化（前端多处
        # `?? 20` / `|| 100` 会补上同样的数字），用户看不出任何区别，
        # 缺陷反而藏得更深。正确做法是保留兼容字段，**另给** provenance。
        #
        # 判据直接复用 `resolve_column_scale` 的返回值（与导出、网格采样、
        # QA 同一个解析入口），不在这里另造一套判定。
        # source 取值：`group_slope`（组级点齿标定，ARCHITECTURE §6.4，
        # 当前主路径）| `x_ticks`（列级两齿）| `x_scales`（旧式两点）|
        # `legacy`（沿用旧字段，如硬编码的 0/20）| `default`（无标度信息）。
        # **判"是否已标定"要看 calibrated，不要看 x_ticks 是否存在** ——
        # group_slope 生效时 x_ticks 会被清空。
        "scale_provenance": {
            "calibrated": scale.calibrated,
            "source": scale.source,
        },
        "scaleCalib": {
            "originX": scale.abs_px0,
            "originVal": scale.val0,
            "calibX": scale.abs_px1,
            "calibVal": scale.val1,
            "unit": scale.unit,
        },
        "tickEndX": scale.abs_px1,
        "maxPercent": max(scale.val0, scale.val1),
        "unit": scale.unit,
        "visible": True,
        "isLocked": bool(c.get("is_locked", False)),
        "controlPoints": pts,
        # 稠密逐行读数（= 导出读的那条曲线）。空数组 ⇔ 这一列没有可渲染的点，
        # 前端据此回退控制点折线并在画布上标「控制点近似」。
        "curvePoints": [
            {"y": int(p["row"]), "x": float(p["x"])}
            for p in (session.column_points.get(c_idx) or [])
        ],
        # 画布只有一条路径：稠密曲线。取不到就带出原因，前端在画布上写明，
        # 绝不画一条"看起来像数据"的折线（仓库不变量：取不到就报错停在原地）。
        "curveError": curve_error,
        "roi_id": c.get("roi_id"),
    }


def _payload_loaded(
    session: Any, formatted_cols: list[dict[str, Any]], cleanup: dict[str, Any]
) -> dict[str, Any]:
    """根载荷：图像、列、ROI、深度标定、线清理状态 + 清理几何。"""
    depth_calib = session.depth_calib or {}
    roi_box = session._roi_box()
    rois = getattr(session, "rois", [])
    return {
        "imageSrc": "/image/current",
        "imageWidth": session.width or 0,
        "imageHeight": session.height or 0,
        "columns": formatted_cols,
        "activeTaxaId": formatted_cols[0]["id"] if formatted_cols else "",
        "selectedEntity": None,
        "session_epoch": int(getattr(session, "session_epoch", 0)),
        "samples_epoch": int(getattr(session, "samples_epoch", 0)),
        "isDesktopMode": getattr(session, "is_desktop_mode", False),
        "roi": (
            {
                "xMin": roi_box[0],
                "yMin": roi_box[1],
                "xMax": roi_box[2],
                "yMax": roi_box[3],
            }
            if roi_box
            else None
        ),
        "rois": rois,
        "primaryRoiId": getattr(session, "primary_roi_id", None),
        "primary_roi_id": getattr(session, "primary_roi_id", None),
        "activeRoiId": getattr(session, "active_roi_id", None),
        "active_roi_id": getattr(session, "active_roi_id", None),
        "calibration": {
            "isCalibrated": bool(session.is_calibrated and session.depth_calib),
            "top_px": depth_calib.get("top_px"),
            "top_cm": depth_calib.get("top_cm"),
            "bottom_px": depth_calib.get("bottom_px"),
            "bottom_cm": depth_calib.get("bottom_cm"),
            "unit": session.depth_unit,
            # 键名跟随同字典的 isCalibrated / depthInterval 用 camelCase。
            "primaryAxis": getattr(session, "primary_axis", "depth"),
            "depthInterval": 2,
            "depthGridEnabled": False,
            "marks": depth_calib.get("marks") or getattr(session, "y_marks", None),
        },
        "lineRemoval": {
            "strength": session.degrid_strength,
            "remove_vertical": session.degrid_remove_vertical,
            "corrections": session.line_corrections,
        },
        # Cleanup geometry is authoritative backend state. It MUST travel
        # with the diagram payload: the frontend used to hold it only in
        # memory, so every refresh silently reset it to [] and the
        # geometry vanished from the canvas.
        **cleanup,
    }
