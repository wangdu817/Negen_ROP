# 数据与场景协议 1.0.0

数据集保存来源、机理与各工况的原始状态和速率。场景通过数据集指纹引用数据，并记录讲解与显示设置。两者均使用 UTF-8 JSON，顶层必须有 `schema_version`。Python 入口位于 `rn_pre.schemas`，提供构造器、`read_dataset`、`write_dataset`、`read_scene`、`write_scene` 与 `validate_scene`。读入时校验协议版本、字段、引用和数组形状。

## 数据集

| 字段 | 含义 |
| --- | --- |
| `source` | 输入类型、名称、可选原文件 SHA-256 及来源元数据。 |
| `mechanism` | 机理名称、来源和机理指纹，及研究顺序固定的物种与反应列表。 |
| `cases` | 工况列表，每个含独立的 ID、坐标、状态、速率、能力与诊断。 |
| `diagnostics` | 来源、解析或校验诊断，含 `code`、`severity`、`message` 和 `context`。 |
| `metadata` | 求解器、适配器或未来扩展记录的 JSON 对象。 |

物种用 `id` 引用，`composition` 记录元素计数，`molecular_weight` 使用 kg/kmol。未知元素组成以空对象表示。反应保留 ID、从 1 开始的原编号、原式、两侧占用的正计量系数和可逆性。重复反应各持一个 ID。第三体单列保存，`efficiencies` 引用物种 ID，未获得默认效率时为 `null`。

每个工况提供自己的一条严格单调坐标轴。时间使用 s，距离使用 m，无量纲帧使用 `1`，参数扫描保留其标识与单位。参数可递增或递减，方向改变须另存为工况。单帧工况有效。气相求解器可把体积、初始状态、温度模式、边界与输运设置保存在工况元数据中。空间坐标用于沿位置观察。

可用 `case.conditions` 保存实际工况的结构化参数。例如 `{"temperature":{"value":1500.0,"unit":"K"},"h2_mole_fraction":{"value":0.3,"unit":"1","basis":"fuel_mole"}}`。每项的 `value` 可为有限数值或文本，`unit` 缺省为 `"1"`，`basis` 可注明摩尔、能量等计量基准。无参数的工况省略 `conditions` 键，旧版 1.0.0 数据集因此保持原 SHA-256。多工况参数扫描通过选择独立工况构成，扫描点保留实际工况参数。

| 数组 | 维度 | 单位 |
| --- | --- | --- |
| `state.temperature` | 帧 | K |
| `state.pressure` | 帧 | Pa |
| `state.density` | 帧 | kg/m³ |
| `state.velocity` | 帧 | m/s |
| `state.mass_fractions`、`state.mole_fractions` | 帧 × 物种 | 1 |
| `state.concentrations` | 帧 × 物种 | kmol/m³ |
| `state.net_production_rates` | 帧 × 物种 | kmol/(m³·s) |
| `rates.forward`、`rates.reverse`、`rates.net` | 帧 × 反应 | kmol/(m³·s) |

数组按 `mechanism.species` 或 `mechanism.reactions` 的固定顺序索引。整个数组或个别单元缺失时用 `null`。数值须有限，导出中保留的有限负值可由导入诊断说明。单位换算在适配器完成。`1 mol/(cm³·s) = 1000 kmol/(m³·s)`。质量或面积基准需要换算依据。 `rates.unit` 固定为 `kmol/(m³·s)`。

`capabilities` 由数据验证。方向存在代表至少有一个位置可取得成对的正、逆值。`reaction_rates_complete` 代表全部帧的全部净反应速率均有值。`has_transport` 可由来源提供，具体输运模型的适用性由求解器单独核验。

按反应净贡献等于物种净计量系数乘净反应速率。只有物种总源率时可浏览总源率。具备合用的正逆数据时，可按计量分别计算总生成与总消耗，并报告方向数据的缺失和异常。独立物种净源率用于闭合检查。反应来源的精度、机理对应关系和科学验证状态写进导入报告。

## 场景

`dataset_fingerprint` 使用 `Dataset.fingerprint`，对规范化数据集 JSON 计算 SHA-256。`mechanism.fingerprint` 则识别输入机理。场景引用的工况、物种和坐标范围可通过 `validate_scene(scene, dataset)` 检查。

- `case_id` 选择当前工况，`comparison_case_id` 可指定另一独立工况。
- `layout` 以物种 ID 为键记录画布坐标 `x`、`y` 及 `locked` 状态，`labels` 记录自定义物种文字。
- `view` 可取 `relay`（全程接力）、`competition`（路口竞争）、`trace`（目标追溯）或 `comparison`（对照）。
- `scale` 控制线性或对数尺度，可指定正数上限。 `theme` 为 `dark` 或 `light`。
- `selection` 记录起点、终点和关注物种，以及物种和连线预算。相对阈值使用 0–1 的分数，绝对阈值使用当前分析量的单位。
- `interval` 和 `bookmarks` 使用相应工况的坐标值。书签可指定自己的 `case_id`。故事卡保留顺序，每张卡记录工况、区间、视图、百分比开关和讲解文字。
- `show_percentages` 控制分支标签显隐，分母来自筛选前的当前分析口径。
- `accounting` 设置净贡献或总正逆贡献，`candidate_mode` 设置固定区间候选或逐帧筛选。`frame_index` 和 `comparison_frame_index` 可保存两个工况各自播放位置。
- `analysis_mode` 可取 `representative`（默认）、`condition_sweep` 或 `time_series`。`sweep_case_ids` 按顺序引用扫描工况。
- `representative_rule` 保存取值规则。默认 `kind` 为 `steady`，也支持 `ignition_max_dtdt`、`ignition_oh_peak`、`explicit_frame`、`time_integral` 和 `distance_integral`。可同时保存从零开始的 `frame_index`、物理 `interval` 和 `unit`。场景设置保留申请的取值规则，稳态确认和代表态量纲由分析环节核验。
- `selected_element` 引用机理物种组成中的元素，`allocation_method` 可取 `strict`（默认）、`group_match` 或 `proportional`，`show_estimated_edges` 默认开启。分配口径与图层可见性分别保存。
- `selection.source_species` 是按顺序保存的一个或多个物种 ID。读取只含 `start_species` 的旧场景时，以该物种作为唯一来源。只提供 `source_species` 时，首项自动补入 `start_species`。
- 故事卡的可选 `snapshot` 保存录制时的完整场景设置，包括所选元素、分析模式、代表态、来源物种、布局与主题。快照的 `stories` 可省略或为空。旧故事卡可继续使用既有的工况、区间、视图和讲解字段。
