"""Y 轴语义（``primary_axis``）的**唯一**归一入口。

## 为什么必须只有一处

同一份语义有两条写入/恢复路径：

* 写入端 ``calibrate_axes``（RPC）：接受 ``depth`` / ``age`` / ``code`` / ``custom:<name>``，
  并把 ``custom:<name>`` 归一成裸标识符 ``<name>`` 存进 ``session.primary_axis``；
* 恢复端 ``project._apply_depth_calibration``（工程载入）：**曾自己写了一份只有
  ``depth`` / ``age`` 的白名单**，于是存进去的 ``code`` 与自定义轴在重开工程时
  被静默改写成 ``depth``——用户看到的是「Y 轴属性 code 消失了」。

白名单复制到第二处就一定会漂移。本模块是这份合法域的单一定义点，写入端只做
「拒绝非法」，恢复端只做「非法回落」，两者的合法域**同源**。

## 两个方向的严格度不同（这是刻意的）

* 写入端（``allow_bare_custom=False``）：用户必须写 ``custom:<name>``。裸标识符
  与 ``depth`` 这类关键字混在一列里，只会让"打错字"变成"悄悄多出一个轴语义"。
* 恢复端（``allow_bare_custom=True``）：文件里存的是**已被归一过的**裸标识符
  （``calibrate_axes`` 存的就是 ``<name>``），不认它就是"存得进、读不回来"。
"""

from __future__ import annotations

import re
from typing import Any

#: 内置的 Y 轴语义。自定义轴以裸标识符形式存进会话，不在这个集合里。
PRIMARY_AXIS_CHOICES: tuple[str, ...] = ("depth", "age", "code")

#: 自定义轴标识符：字母开头，其后小写字母/数字/下划线/连字符，最长 32。
CUSTOM_AXIS_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")

CUSTOM_AXIS_PREFIX = "custom:"

ERROR_EMPTY = (
    "primary_axis 不能是空串；应为 'depth'、'age'、'code' 或 'custom:<name>'。"
)
ERROR_CUSTOM = (
    "primary_axis 自定义标识符必须以字母开头且仅含小写字母/数字/下划线（收到 {name!r}）。"
)
ERROR_UNKNOWN = (
    "primary_axis must be 'depth', 'age', 'code', or 'custom:<name>' (got {value!r})."
)


def parse_primary_axis(
    value: Any, *, allow_bare_custom: bool = False
) -> tuple[str | None, str | None]:
    """把用户输入/工程文件里的轴语义归一成内部值。

    返回 ``(归一值, 错误文案)``：合法时错误文案为 ``None``；``None`` / 空白输入
    返回 ``(None, None)`` 表示「未声明」，由调用方决定回落（写入端回落当前值，
    恢复端回落 ``depth``）。
    """
    if value is None:
        return None, None
    candidate = str(value).strip().lower()
    if not candidate:
        return None, ERROR_EMPTY
    if candidate.startswith(CUSTOM_AXIS_PREFIX):
        custom_name = candidate[len(CUSTOM_AXIS_PREFIX) :].strip()
        if not CUSTOM_AXIS_PATTERN.match(custom_name):
            return None, ERROR_CUSTOM.format(name=custom_name)
        return custom_name, None
    if candidate in PRIMARY_AXIS_CHOICES:
        return candidate, None
    if allow_bare_custom and CUSTOM_AXIS_PATTERN.match(candidate):
        # 存盘侧写的就是裸标识符（`calibrate_axes` 已把 `custom:` 前缀去掉），
        # 所以恢复时裸标识符必须认。写入端不认——见模块 docstring。
        return candidate, None
    return None, ERROR_UNKNOWN.format(value=value)


def wire_primary_axis(axis: str) -> str:
    """把会话里的归一值换回**线上格式**（``<name>`` → ``custom:<name>``）。

    为什么需要：会话存的是归一值（``pollen_zone``），而写入端 `calibrate_axes`
    只认 ``depth`` / ``age`` / ``code`` / ``custom:<name>``。工程载入时要把
    归一值再交给写入端复用它的校验，直接回传裸标识符会被当非法值拒掉。
    """
    normalized = str(axis or "").strip().lower()
    if not normalized or normalized in PRIMARY_AXIS_CHOICES:
        return normalized or "depth"
    return f"{CUSTOM_AXIS_PREFIX}{normalized}"


def resolve_primary_axis(value: Any, default: str = "depth") -> str:
    """恢复端（工程载入）的宽容版本：缺失/非法一律回落 ``default``，**绝不抛错**。

    工程文件是外部输入：一个被手改坏的包不该让整个工程打不开，老包（`primary_axis`
    键出现之前的版本）也只有缺键这一种形态。回落语义与「打开软件后直接开这个包」
    一致，即历史行为。
    """
    resolved, _error = parse_primary_axis(value, allow_bare_custom=True)
    return resolved or default
