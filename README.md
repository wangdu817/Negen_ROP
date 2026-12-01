# 反应地图

本地气相反应动力学工作台。用 Cantera 的 GRI30 甲烷等温 PSR 演示反应通道，支持保存独立于动力学数据的场景。另提供已给 CHEMKIN XLSM 与 `gas.out` 的导入验证。

## 运行

建议使用 Python 3.11–3.13。在仓库根目录创建环境，然后运行工作台。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[test]"
.\.venv\Scripts\python -m rn_pre.web
```

浏览器打开命令输出的本地地址。测试可执行 `.\.venv\Scripts\python -m pytest`。

## 生成 PSR 数据集

```powershell
New-Item -ItemType Directory -Force output | Out-Null
.\.venv\Scripts\python scripts/psr_demo.py output/psr_demo.json
.\.venv\Scripts\python scripts/psr_demo.py output/custom.json --temperature-k 1500 --pressure-pa 101325 --residence-time-s 0.1 --inlet-composition CH4:1,O2:2,N2:7.52
```

默认演示使用 1500 K、101325 Pa、0.1 s 停留时间和 0.001 m³ 固定容积。入口为甲烷、氧气、氮气，摩尔比 1:2:7.52。输出中 0–0.75 s 的反应器启动与单帧稳态分属两个工况，压力变化、源项闭合和开放系统稳态残差随数据保存。这些参数是可编辑的功能演示预设。

## 验证 CHEMKIN 样例

将 `$sampleDir` 改为样例所在目录，生成验证报告和可在工作台浏览的数据集。

```powershell
$sampleDir = 'path/to/sample-directory'
New-Item -ItemType Directory -Force output | Out-Null
.\.venv\Scripts\python scripts/chemkin_audit.py --workbook "$sampleDir/test1_results.xlsm" `
  --gas-out "$sampleDir/test1_gas.out" --report output/chemkin-audit.json --dataset output/chemkin.json
.\.venv\Scripts\python -m rn_pre.web --dataset output/chemkin.json
```

可重复使用 `--run` 选取 Run。报告保留每个 Run 的反应映射、坐标、单位、方向与导入诊断。原始样例和实施计划原稿由本地工作区保存。

## 导出场景

在工作台点击「导出 HTML」可得到自包含的离线播放器。SVG、PNG 和 GIF 导出使用同一场景和渲染器。安装导出依赖后，在仓库根目录运行以下示例。

```powershell
.\.venv\Scripts\python -m pip install -e ".[export]"
.\.venv\Scripts\python scripts/export_scene.py output/reaction-map.svg --frame 20
.\.venv\Scripts\python scripts/export_scene.py output/reaction-map.png --frame 20
.\.venv\Scripts\python scripts/export_scene.py output/reaction-map.gif --fps 12 --duration 4
```

这些命令使用默认 PSR 数据。可用 `--dataset` 指向版本化数据集，并用 `--scene` 载入为该数据集保存的场景。静态导出的 `--frame` 从零开始。导出使用可用的 Chromium、Edge 或 Chrome，GIF 默认 1280×720。无兼容浏览器时可运行 `.\.venv\Scripts\python -m playwright install chromium`。

[数据与场景协议](docs/data-and-scene-protocol.md) · [CHEMKIN 样例解析报告](docs/chemkin-sample-audit.md) · [旧项目候选代码审核](docs/legacy-code-audit.md)
