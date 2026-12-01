# Straditize Pro 发行规范（Release Checklist）

> **铁律**：未经用户明确发令，严禁擅自升级版本号、打 `v*` 标签或创建 GitHub Release。

---

## 1. 发行前复盘（Pre-Release Audit）

1. **文档与代码对齐**：
   - `docs/ARCHITECTURE.md`、`docs/JSON_RPC_SPECIFICATION.md`、`docs/dev-playbook.md` 与当前实现 1:1 一致，无遗留旧参数名、旧文件名或已下线流程。
   - `CHANGELOG.md` 待发版本覆盖自上一 tag 以来的所有重要提交（`git log v<prev>..HEAD --oneline`）。
2. **版本号与文案卫生**：
   - 界面标签页标题（`frontend/index.html`、`zh-CN.ts`、`en.ts`）及导出说明（`exporter_xlsx.py` `readme` sheet）不写死具体版本号。
   - 清理仓库根目录未跟踪临时探测脚本、截图或残留输出（如 `scratch_*.py`、`.recon_*`、`Rplots.pdf`）。

---

## 2. 强制质量门禁（Mandatory Gates）

所有改动落地后、打标签前必须全部通过：

1. `pixi run lint`（含 `ruff`、`consistency_check.py`、`check_rpc_spec_drift.py`、`check_tracked_ignored.py`）
2. `pixi run test`（全量后端 pytest 套件 100% 通过）
3. `npm --prefix frontend run build && npm --prefix frontend test`（含 `tsc`、`test:e2e:typecheck`、`tsconfig.scripts.json`）
4. 涉及接口契约或界面交互变更时：`pixi run test-contract`（必要时 `pixi run test-e2e`）

---

## 3. 版本号同步与 CHANGELOG 体例

1. **四处版本号必须同步修改为 `X.Y.Z`**：
   - `pyproject.toml`（`version`）
   - `straditize_core/__init__.py`（`__version__`）
   - `frontend/package.json`（`version`）
   - `frontend/package-lock.json`（根 `version` 与 `packages[""].version`）
2. **`CHANGELOG.md` 撰写规范**（向 `v2.1.0` / `v2.4.0` 体例看齐，禁止一两句话敷衍）：
   - 按 `🔧 破坏性变更 (Breaking)`、`✨ 新增功能 (Added)`、`⚡ 体验与优化 (Changed)`、`🐛 问题修复 (Fixed)`、`🛡️ 工程门禁与测试 (Engineering & CI/CD)` 分节；
   - 每条写清**改了什么、为什么/根因、影响范围或实测指标**，并标注关联 Issue/PR 编号。
3. 改完版本号与 `CHANGELOG.md` 后，复跑 `pixi run lint && npm --prefix frontend run build && npm --prefix frontend test`。

---

## 4. 提交、打标签与发布（Tag & Release）

1. 提交发布准备：
   ```bash
   git add pyproject.toml straditize_core/__init__.py frontend/package.json frontend/package-lock.json CHANGELOG.md
   git commit -m "chore(release): bump version to vX.Y.Z and update CHANGELOG"
   ```
2. 打附注标签并推送（推送 `v*` 将自动触发 `.github/workflows/build-release.yml` 门禁与跨平台构建）：
   ```bash
   git tag -a vX.Y.Z -m "Straditize Pro vX.Y.Z"
   git push origin HEAD:main vX.Y.Z
   ```
3. 创建 GitHub Release（正文与 `CHANGELOG.md` 本版本一致）：
   ```bash
   gh release create vX.Y.Z --title "Straditize Pro vX.Y.Z" --notes-file <notes.md>
   ```
4. 检查 `gh run list --workflow=build-release.yml` 确认 CI 构建与产物上传成功。

---

## 5. 发行后交接（Post-Release）

- 按 `HANDOFF.md` 规范更新本节微状态卡（全文 ≤ 50 行），记录：发行 tag、commit SHA、已创建的后续 Issue 编号与下一步原子动作。
