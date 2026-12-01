# M0 旧项目候选代码审核

范围为旧项目 `NEW_ROP` 的四份候选源码和对应测试。工作区的 CHEMKIN 适配器独立实现，参考旧项目的可验证设计思路。以下文件散列用于重跑时锁定审核对象。

| 源码 | SHA-256 |
| --- | --- |
| `src/optimized/chemkin_workbook_streaming.py` | `d9fd7131daa22607e18e6ce17a0372012ac0910e245091d7618b08d0c22c89ab` |
| `src/optimized/excel_readers.py` | `daa0b34a9e6ff63d8d91c684a21ea51b521c6e7fc9c7099ba339e692162258b8` |
| `src/optimized/gas_solution.py` | `2e6b3f1ed1bc8fea4ac9f195aaf3437b3b5b226d191f2122a0e8bc8fd8d6fb46` |
| `GPS/final_faithful_gps.py` | `ddc82c7e7731eb0a389a91ea760241d8507fd6789b33be0abe979b9be5655c8e` |

| 候选 | 依赖、耦合与审核判断 |
| --- | --- |
| `chemkin_workbook_streaming.py` | 使用 pandas、SciPy 和项目敏感度列解析，无直接 Streamlit 导入。分表预检、Run 分组和显式反应编号映射值得沿用。当前净速率提取依靠首列作索引及 DataFrame 横拼，其中一路径移除同名列，核心 ROP 路径解析不到反应 ID 时可依数量按顺序匹配。移植前应保证按实际轴键验证、区分重复与冲突列，并跟踪正、逆、净列和单位。 |
| `excel_readers.py` | 统一抽象覆盖 pandas/openpyxl、pandas/calamine、Polars/calamine。必需的 pandas 与后端可选依赖对当前只读 XLSM 路径可省。其能力探针和关闭约定可作参考。换后端前须用实际 XLSM 回归空值、重复表头、首列与原数值精度。 |
| `gas_solution.py` | 同时引入 NumPy、pandas、Streamlit、Plotly 和多个本地服务。已抽出纯文本解析函数，模块本身仍耦合 UI。原编号能从反应段保留，但显示反应标签使用枚举编号，分隔符按加号切分，分子量四舍五入。新协议要求源编号稳定、带电物种可辨和保留分子量，故应独立解析与验证。模块下游的归一化也需与新协议的单位、残差和分母定义重新比对。 |
| `GPS/final_faithful_gps.py` | 核心依赖 NumPy、NetworkX，GPSA 用 SciPy 几何平均。无直接 UI 模块依赖，带打印和自演示。路径权重由净速率、元素计数和按原子量比例分配的假设构造，计数在图构建中经整数转换。几何平均连同入口份额用于路径打分。若扩展元素图，需要独立检验非整数计量、原子流分配、跨帧积分和归一化。该算法的局部/全局打分不满足当前 ROP 视图的反应贡献语义。 |

四份文件的文件头及旧项目根目录、候选目录均未找到明确的适用许可。当前保留审核结论和可独立验证的输入输出约定。直接复用候选源码的依据尚待确认。

## 回归运行

只读运行了工作簿流式解析、Excel 适配器和 GasSolution 归一化用例，48 项通过，pandas 发出 4 条兼容性弃用提示。另加载旧项目环境中的 NetworkX 3.4.2，GPS 集成的 7 个用例通过。通过的用例覆盖旧项目自己的 Run 分组、测试夹具反应映射、缓存、引擎探针、部分百分比计算及 GPS 的多路径与目标元素选择。M0 真实 XLSM 与气相反应表的一致性由本项目的专门导入报告给出。

```powershell
$source = 'path/to/NEW_ROP'
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONPATH = $source
python -m pytest -p no:cacheprovider --import-mode=importlib "$source/tests/test_chemkin_workbook_streaming.py" "$source/tests/test_excel_readers.py" "$source/tests/test_gas_solution_normalization.py"
python -m pytest -p no:cacheprovider --import-mode=importlib "$source/tests/test_gps_integration.py"
```

GPS 测试需要在可导入 NetworkX 的环境中运行。
