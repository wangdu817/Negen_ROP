# 反应地图

本地气相反应动力学工作台。默认展示 Cantera GRI30 甲烷等温 PSR 的稳态碳通量，点击物种间的流带可查看原始反应、贡献值和分配依据。

## 运行

建议使用 Python 3.11–3.13。在仓库根目录创建环境，然后运行工作台。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[test]"
.\.venv\Scripts\python -m rn_pre.web
```

浏览器打开命令输出的回环地址。默认端口为 `8765`，可加 `--port 0` 自动选择空闲端口。测试可执行 `.\.venv\Scripts\python -m pytest`，安装 `.[test,export]` 可运行浏览器与媒体导出测试。

## 试用工作台

- 点击 `CO → CO2` 流带可查看成员反应和筛选前的分支分母。实线表示严格分配，虚线表示估算，可切换「只看严格分配」。
- 在「数据源」选择温度或掺氢扫描。底部按钮选择独立工况，同组共用布局与线宽尺度。切回 GRI30 单稳态的数据源后，选择「时间序列」可播放实际启动过程。
- 「路口竞争」显示关注物种的流入与流出排序，「目标追溯」沿流入方向展开，「工况对照」显示同布局的两图及其支路差值。
- 「保存场景」保留当前分析设置、布局与故事卡。打开同一个数据集后，可用「打开场景」恢复。

## 生成 PSR 数据集

```powershell
New-Item -ItemType Directory -Force output | Out-Null
.\.venv\Scripts\python scripts/psr_demo.py output/psr_demo.json
.\.venv\Scripts\python scripts/psr_demo.py output/custom.json --temperature-k 1500 --pressure-pa 101325 --residence-time-s 0.1 --inlet-composition CH4:1,O2:2,N2:7.52
```

默认演示使用 1500 K、101325 Pa、0.1 s 停留时间和 0.001 m³ 固定容积。入口为甲烷、氧气、氮气，摩尔比 1:2:7.52。输出中 0–0.75 s 的反应器启动与单帧稳态分属两个工况，压力变化、源项闭合和开放系统稳态残差随数据保存。这些参数是可编辑的功能演示预设。

## 验证 CHEMKIN 样例

在工作台的「数据源」中选择「导入本地 JSON」或「导入 CHEMKIN」。CHEMKIN 导入需要 XLSM/XLSX 工作簿和对应的气相机理报告。也可用以下命令生成可重跑的验证报告和数据集。

```powershell
$sampleDir = 'path/to/sample-directory'
New-Item -ItemType Directory -Force output | Out-Null
.\.venv\Scripts\python scripts/chemkin_audit.py --workbook "$sampleDir/test1_results.xlsm" `
  --gas-out "$sampleDir/test1_gas.out" --report output/chemkin-audit.json --dataset output/chemkin.json
.\.venv\Scripts\python -m rn_pre.web --dataset output/chemkin.json
```

可重复使用 `--run` 选取 Run。报告保留每个 Run 的反应映射、坐标、单位、方向与导入诊断。样例文件需自行提供。

## 导出场景

工作台顶栏「导出」菜单提供 HTML、GIF、PNG 和 SVG。HTML 文件可断网打开并浏览故事卡。单稳态 GIF 默认 4 秒循环，流带亮纹随视觉相位移动，物理坐标保持在原稳态。SVG、PNG 和 GIF 需要先安装导出依赖。

```powershell
.\.venv\Scripts\python -m pip install -e ".[export]"
```

如需命令行批量导出，在工作台保存场景后，用 `--scene` 指向保存的文件。自定义数据还需传入对应的 `--dataset`。

```powershell
.\.venv\Scripts\python scripts/export_scene.py output/reaction-map.gif --scene output/reaction-map-scene.json --fps 12 --duration 4
```

GIF 默认 1280×720。图形导出使用可用的 Chromium、Edge 或 Chrome。无兼容浏览器时可运行 `.\.venv\Scripts\python -m playwright install chromium`。

[数据与场景协议](docs/data-and-scene-protocol.md) · [CHEMKIN 样例解析报告](docs/chemkin-sample-audit.md) · [旧项目候选代码审核](docs/legacy-code-audit.md)
