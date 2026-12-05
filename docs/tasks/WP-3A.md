# Task Card: WP-3A — 自由空间约束的变分 SDF 数学补洞与 Taubin 无收缩去噪（`core/surface_completion.py`）

## Context
- 项目主线：`3 -> 2 -> 1`，现开启 Stage 3 几何质量增强（见对话统筹路线）。
- 问题现状：
  1. `playlatch/core/reconstruct.py` 的 `fuse_depth` 当前要求体素 8 个角点全部满足 `count >= min_observations`，导致反光表面（如暗色电视屏）、掠射角地板和家具遮挡区形成碎片空洞；同时体素等值面带有阶梯高频噪点。
  2. 历史上直接对三角网格做启发式补洞失败（办公室 0 面、大厅 26 面），核心教训是**绝不能脱离自由空间可见性约束盲目糊面**，也不能用会收缩体积的朴素平滑。
- 目标：在严格场景无关的 `playlatch/core/` 内实现基于稀疏线性偏微分方程（PDE）的**自由空间保护窄带变分 SDF 延拓 + Taubin 无收缩平滑 + 调和色彩补全**，并用 `synthesized` 溯源标记确保不污染物理碰撞与 `room_transfer` 证据。

## Owned Files (只能创建或修改以下文件)
- `playlatch/core/surface_completion.py`（新建：场景无关数值几何模块，严格通过 `test_core_scene_agnostic.py` AST 检查）
- `playlatch/core/reconstruct.py`（在 `fuse_depth` 记录自由空间体素并接入可选 `complete_holes=False`、`smooth_iters=0`、`return_provenance=False`，默认行为 100% 保持向后兼容）
- `playlatch/tests/test_surface_completion.py`（新建：解析几何真值补洞精度、自由空间防糊墙、Taubin 体积保持、调和颜色扩散以及真实房间量化对比验证）
- `docs/tasks/WP-3A_handoff.md`（新建）

## Do NOT Touch
- 禁止修改 `playlatch/cli.py`、`playlatch/adapters/*`、`playlatch/core/{capture,glb,room_export,room_package,room_transfer,selection_picker,visibility}.py`、`examples/*`、`playlatch/checks/*`、`playlatch/reference/*`、`playlatch/tests/{test_cli,test_core_scene_agnostic,test_pick_room,test_room_revise,test_tum_adapter,test_wp2c_trial}.py`、`docs/trials/*`、`outputs/`。
- `playlatch/core/surface_completion.py` 与 `playlatch/core/reconstruct.py` 必须严格通过 `test_core_scene_agnostic.py` 的 AST 边界检查（禁止出现任何 ARKit / 数据集 / 场景名或编号字面量）。

## Requirements
1. **数值几何模块（`playlatch/core/surface_completion.py`）**：
   - **`complete_tsdf(field, known, free_space, *, band_voxels=3, data_weight=25.0, biharmonic_weight=1.0, laplacian_weight=0.05)`**：
     - 输入：体素有符号距离场 `field`（float32，范围 `[-1, 1]`）、已观测支持体素掩码 `known`（bool）、已观测自由空间体素掩码 `free_space`（bool，即沿相机射线位于实测表面前方 `> trunc` 的空气体素）。
     - 严格限定待求解未知域 $\mathcal{U}$：
       - 仅选取满足 `~known & ~free_space` 且位于已观测零等值面（`known & (abs(field) < 0.85)`）`band_voxels` 邻域内的窄带体素，并要求其附近存在已观测边界支撑（避免无界外推到体素网格外缘）；
       - 构建 $\mathcal{U}$ 及其 2 层 `known` 夹紧边界环 $\mathcal{B}$ 上的 3D 离散拉普拉斯算子 $L$（`scipy.sparse.csc_matrix`），求解稀疏 SPD **Screened Biharmonic + Harmonic 正则系统**：
         $$\min_{\phi_{\mathcal{U}}} \; w_b \|(L\phi)_{\mathcal{U} \cup \mathcal{B}_1}\|^2 + w_h \|\nabla \phi\|^2 + \lambda_{\text{data}} \|\phi_{\mathcal{B}} - \phi_{\mathcal{B}}^{\text{obs}}\|^2$$
         （以精确边界消去或带数据项的稀疏线性求解 `scipy.sparse.linalg.spsolve` / 大规模时用 `cg` + Jacobi 预处理，确保速度可控且数值稳定）；
       - 自由空间硬保护：强制所有 `free_space` 体素保持正值不被反转；对求解结果截断到 `[-1, 1]`；返回 `(completed_field, known_completed, filled_mask)`。
   - **`taubin_smooth(vertices, faces, *, iterations=6, lam=0.45, mu=-0.48, pinned=None)`**：
     - 构建稀疏顶点邻接拉普拉斯矩阵（按边权/均匀权重归一化），交替执行 $V \leftarrow V + \lambda K V$ 与 $V \leftarrow V + \mu K V$（$\mu < -\lambda < 0$ 补偿低频收缩）；
     - 支持 `pinned` 布尔掩码固定边界或锚点顶点不移动；保持拓扑与索引不变，返回平滑后的 `vertices`（float64/float32，有限值，无 NaN）。
   - **`complete_face_colors(vertices, faces, views, *, base_colors=None, base_counts=None)`**：
     - 首先尝试对尚无颜色的面片执行带深度缓冲遮挡测试（复用 `playlatch.core.visibility.depth_buffer`）的 RGB 视角反投影（解决像 `ObservedScreen` 这种「缺深度但 RGB 完全可见」的空洞，真实纹理直接回贴，不被前景误染）；
     - 随后对仍未获色的遮挡面片（如移开家具后的地面），在三角面-面共边对偶图上求解稀疏 **Harmonic 色彩扩散**（$\Delta_{\text{dual}} c = 0$，以已获色面为 Dirichlet 边界条件），对完全孤立未连通分量回退安全中性色，输出 `uint8` `(F, 3)` 颜色与统计信息（`reprojected_faces`、`diffused_faces`、`fallback_faces`）。

2. **无缝接入 `reconstruct.py`（100% 向后兼容）**：
   - 在 `fuse_depth(views, voxel=0.04, *, min_observations=2, method="tetrahedra", complete_holes=False, smooth_iters=0, return_provenance=False)` 中：
     - 当 `complete_holes=False` 且 `smooth_iters=0` 且 `return_provenance=False`（默认）：输出与现有实现**完全一致**，不改变已有测试行为；
     - 当 `complete_holes=True`：在循环投影 `views` 时同步统计 `free_count`（`observed > 0` 且 `sdf > trunc` 的空气体素次数，`free_space = (~known) & (free_count >= min_observations)`），调用 `surface_completion.complete_tsdf(...)` 后提取等值面，并计算每个输出三角面是否依赖了补全角点（`synthesized` bool 数组）；
     - 当 `smooth_iters > 0`：调用 `surface_completion.taubin_smooth(vertices, faces, iterations=smooth_iters)`；
     - 当 `return_provenance=True`：返回 `(vertices, faces, provenance)`，其中 `provenance` 含 `synthesized`（每面 bool 数组）、`filled_voxels`、`free_space_voxels`、`measured_voxels` 等清晰字段。

3. **严谨的数值真值测试与真实房间量化评测（`playlatch/tests/test_surface_completion.py`）**：
   - **解析几何真值测试（零外部数据依赖）**：
     1. 构造带圆形深度缺失洞的解析平面与缓弯曲面（如抛物面 $z = z_0 + a(x^2 + y^2)$）的多视角合成 RGB-D 观测，验证 `complete_holes=True` 闭合并补全空洞，补全面相对真实解析曲面的 RMS 几何误差 $\le 0.02\text{ m}$，且补全三角面被准确标记为 `synthesized=True`、原始实测面 `synthesized=False`；
     2. 构造带真实门洞/拱洞（相机射线穿透看到后方背景墙）的场景，验证自由空间保护机制在门洞中产生 **0 个误糊三角面**；
     3. 在带高频台阶噪声的合成球面/立方体上验证 `taubin_smooth` 显著降低曲率/法线方差，同时整体包围盒/半径收缩率 `< 2%`（显著优于普通拉普拉斯平滑的收缩）；
     4. 验证 `complete_face_colors` 对“缺深度但有 RGB”区域直接反投影还原真实纹理，对完全遮挡洞通过调和扩散平滑还原线性渐变色（无灰色补丁）。
   - **真实数据量化对比**（在 `outputs/playlatch/` 存在时运行，记录真实数字写入 `WP-3A_handoff.md`）：
     - 在 `41069021`（及 `42445991`）的 fit 视角切片或冻结视角上，对比 `baseline`（`complete_holes=False, smooth_iters=0`）vs `completed`（`complete_holes=True, smooth_iters=6`）：统计实测面数、补全面数（`synthesized`）、耗时、在留出视角（review views）上的 `hit_only` 覆盖率（`accepted_fraction`）与误差率（`bad_fraction_of_accepted`）以及补全色统计，客观报告收益与任何权衡！

## Verification (运行并如实贴入 `docs/tasks/WP-3A_handoff.md`)
1. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_surface_completion playlatch.tests.test_route_quality`
2. 如有真实房间对照脚本/单测，使用 `PYTHONPATH=/private/tmp/playlatch-region-deps` 跑通并贴出真实定量指标表。
3. `git diff --check`
