# -*- coding: utf-8 -*-
"""rpc_server 单实例端口互斥回归测试（#149）。"""

from __future__ import annotations

import socket
import pytest

from straditize_core.gateway.lifecycle import is_port_in_use
from straditize_core.rpc_server import StraditizeRpcHttpServer


def test_is_port_in_use_probes_loopback_for_wildcard_host() -> None:
    """0.0.0.0 在 Windows 下不可直接 connect_ex，必须映射到 127.0.0.1 探测。"""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    port = srv.getsockname()[1]
    try:
        assert is_port_in_use(port, "127.0.0.1") is True
        assert is_port_in_use(port, "0.0.0.0") is True
    finally:
        srv.close()


def test_second_rpc_server_on_same_port_is_rejected() -> None:
    """同端口启动第二个 StraditizeRpcHttpServer 必须立即抛 OSError，不得静默双绑。"""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    first = StraditizeRpcHttpServer(host="127.0.0.1", port=port)
    first.start()
    try:
        with pytest.raises(OSError, match=str(port)):
            StraditizeRpcHttpServer(host="127.0.0.1", port=port)
    finally:
        first.stop()
