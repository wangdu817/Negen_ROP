(() => {
  "use strict";

  const { renderGraph, renderElementGraph, updateFlowPhase, svgElement, formatNumber, percent } = window.ReactionMap;
  const byId = id => document.getElementById(id);
  const offline = window.RN_PRE_OFFLINE;
  const defaultSelection = {
    start_species: null, end_species: null, focus_species: null,
    max_species: 12, max_edges: 24, threshold: 0, threshold_mode: "relative",
  };
  const settings = {
    "start-species": "start_species", "end-species": "end_species", "focus-species": "focus_species",
    "max-species": "max_species", "max-edges": "max_edges", "threshold-mode": "threshold_mode", threshold: "threshold",
  };
  const axisNames = { time: "时间轴", distance: "位置轴", parameter: "扫描轴", frame: "帧索引" };
  const viewNames = { relay: "物种转化", competition: "路口竞争", trace: "目标追溯", comparison: "工况对照" };
  const edgeDirections = { forward: "正向", reverse: "逆向", net_forward: "净正向", net_reverse: "净逆向" };
  const fileName = "reaction-map-scene.json";
  const CYCLE_DURATION_MS = 2000;
  const motionPreference = window.matchMedia("(prefers-reduced-motion: reduce)");
  let dataset, cases, species, reactions, scene, activeStoryId;
  let sourceChoice = "current";
  let sweepGraphs = [];
  let primary, comparison, currentReaction, layout, timer, statusTimer;
  let selectedElementEdge;
  let selectedElementSpecies;
  let activeBridge;
  let traceDepth = 4;
  let evidenceOpen = false;
  let ropEvidence = false;
  let flowPhase = 0;
  let visualTick;
  let explicitPhase = false;
  let visualPaused = false;
  let nextRender = 0;
  let pending = Promise.resolve();
  let ready;

  function element(tag, content, { className, attrs = {} } = {}) {
    const node = document.createElement(tag);
    if (content !== undefined) node.textContent = content;
    if (className) node.className = className;
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
    return node;
  }

  async function request(url, data) {
    const init = data === undefined ? undefined : {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    };
    const response = await fetch(url, init);
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.error || `本地服务请求失败（${response.status}）`);
    }
    return response;
  }

  function note(message, sticky = false) {
    clearTimeout(statusTimer);
    const status = byId("status");
    status.textContent = message;
    status.hidden = !message;
    if (!sticky) statusTimer = setTimeout(() => { status.hidden = true; }, 3200);
  }

  function appendOptions(select, values, blank) {
    const options = values.map(([value, label]) => element("option", label, { attrs: { value } }));
    if (blank) options.unshift(element("option", blank, { attrs: { value: "" } }));
    select.replaceChildren(...options);
  }

  function currentCase() {
    return cases.get(scene.case_id);
  }

  function frameFor(caseData, speciesId) {
    const index = species.get(speciesId)?.index;
    const series = caseData.state.mole_fractions;
    if (!series || index === undefined) return Math.floor(caseData.axis.values.length / 2);
    let bestFrame = 0;
    for (let i = 1; i < series.length; i += 1) {
      if ((series[i][index] ?? -Infinity) > (series[bestFrame][index] ?? -Infinity)) bestFrame = i;
    }
    return bestFrame;
  }

  function defaultScene() {
    if (dataset.default_scene) return dataset.default_scene;
    const caseData = dataset.cases.find(item => item.converged) ?? dataset.cases[0];
    const choose = (name, fallback) => dataset.mechanism.species.find(item => item.name === name)?.id ?? fallback;
    const ids = dataset.mechanism.species.map(item => item.id);
    const focus = choose("CO", ids[1] ?? ids[0]);
    return {
      schema_version: dataset.schema_version, dataset_fingerprint: dataset.fingerprint,
      case_id: caseData.id, id: "scene", layout: {}, labels: {}, view: "relay", theme: "dark",
      scale: { mode: "log", maximum: null }, interval: null, bookmarks: [], stories: [],
      show_percentages: true, accounting: "net", candidate_mode: "fixed",
      selection: {
        ...defaultSelection, start_species: choose("CH4", null),
        end_species: choose("CO2", null), focus_species: focus,
      },
      comparison_case_id: null, comparison_frame_index: null,
      frame_index: frameFor(caseData, focus),
      analysis_mode: "representative",
      representative_rule: representativeRule("steady"),
      selected_element: null, allocation_method: "strict", show_estimated_edges: true,
      sweep_case_ids: [],
    };
  }

  function representativeRule(kind, frameIndex = null) {
    return { kind, frame_index: frameIndex, interval: null, unit: null };
  }

  function desiredFrames(caseData) {
    const indices = caseData.axis.values.keys();
    const interval = caseData.id === scene.case_id ? scene.interval : null;
    const available = offline && new Set(Object.keys(
      offline.storyFrames?.[activeStoryId]?.[caseData.id] ?? offline.frames?.[caseData.id] ?? {},
    ).map(Number));
    return Array.from(indices).filter(index => {
      const value = caseData.axis.values[index];
      return (!interval || (value >= interval.start && value <= interval.end))
        && (!available || available.has(index));
    });
  }

  function nearest(indices, index) {
    if (!indices.length) return index;
    return indices.reduce((best, current) => Math.abs(current - index) < Math.abs(best - index) ? current : best);
  }

  function nearestCoordinate(values, position) {
    return Array.from(values.keys()).reduce((best, index) =>
      Math.abs(values[index] - position) < Math.abs(values[best] - position) ? index : best, 0);
  }

  function fillSelectors() {
    const choices = [...species.values()].map(item => [item.id, item.name]);
    for (const id of ["start-species", "end-species", "focus-species", "rop-focus"]) {
      appendOptions(byId(id), choices, "未指定");
    }
    const elements = new Set();
    for (const item of species.values()) {
      for (const [symbol, count] of Object.entries(item.composition)) {
        if (count > 0) elements.add(symbol);
      }
    }
    appendOptions(byId("selected-element"), [...elements].sort().map(symbol => [symbol, symbol]), "物种 ROP");
    syncFuelSelector();
  }

  function syncControls() {
    const caseData = currentCase();
    const indices = desiredFrames(caseData);
    scene.frame_index = nearest(indices, scene.frame_index ?? 0);
    const frameInput = byId("frame");
    frameInput.min = indices[0] ?? 0;
    frameInput.max = indices.at(-1) ?? 0;
    frameInput.value = scene.frame_index;
    frameInput.disabled = indices.length < 2;
    byId("play").disabled = indices.length < 2;
    const sweep = scene.analysis_mode === "condition_sweep" ? new Set(scene.sweep_case_ids) : null;
    const options = [...cases.values()].filter(item => !sweep || sweep.has(item.id));
    appendOptions(byId("case"), options.map(item => [item.id, item.label]));
    byId("case").value = scene.case_id;
    byId("case").disabled = !!offline;
    byId("dataset-source").value = sourceChoice;
    byId("analysis-mode").value = scene.analysis_mode;
    byId("analysis-mode").querySelector('[value="condition_sweep"]').disabled = !dataset.sweep_case_ids?.length;
    byId("analysis-mode").querySelector('[value="time_series"]').disabled = !dataset.cases.some(item => item.axis.values.length > 1);
    byId("selected-element").value = scene.selected_element ?? "";
    syncFuelSelector();
    byId("strict-only").checked = scene.show_estimated_edges === false;
    byId("strict-only").disabled = !!offline || !scene.selected_element;
    document.documentElement.dataset.theme = scene.theme;
    for (const [id, key] of Object.entries(settings)) {
      const value = scene.selection[key];
      byId(id).value = key === "threshold" && scene.selection.threshold_mode === "relative" ? value * 100 : value ?? "";
    }
    byId("threshold-label").textContent = scene.selection.threshold_mode === "relative" ? "占比（%）" : "kmol/(m³·s)";
    byId("threshold").max = scene.selection.threshold_mode === "relative" ? 100 : "";
    byId("accounting").value = scene.accounting;
    byId("candidate-mode").value = scene.candidate_mode;
    byId("percentages").checked = scene.show_percentages;
    byId("scale").value = scene.scale.mode;
    byId("scale-maximum").value = scene.scale.maximum ?? "";
    byId("theme").value = scene.theme;
    byId("interval-start").max = byId("interval-end").max = caseData.axis.values.length;
    byId("interval-start").value = (indices[0] ?? 0) + 1;
    byId("interval-end").value = (indices.at(-1) ?? 0) + 1;
    const availableComparison = comparableCases();
    for (const tab of document.querySelectorAll("[data-view]")) {
      tab.setAttribute("aria-pressed", tab.dataset.view === scene.view);
      tab.disabled = !!offline || (tab.dataset.view === "comparison" && !availableComparison.length);
    }
    const isComparison = scene.view === "comparison" && scene.comparison_case_id !== null;
    byId("compare-fields").hidden = !isComparison;
    if (isComparison) {
      const other = cases.get(scene.comparison_case_id);
      appendOptions(byId("comparison-case"), availableComparison.map(item => [item.id, item.label]));
      byId("comparison-case").value = other.id;
      byId("comparison-frame-field").hidden = scene.analysis_mode !== "time_series" && !!scene.selected_element;
      byId("comparison-frame").max = other.axis.values.length;
      byId("comparison-frame").value = (scene.comparison_frame_index ?? 0) + 1;
    }
    if (offline) {
      byId("export-menu").hidden = true;
      const inputs = [...Object.keys(settings), "dataset-source", "analysis-mode", "selected-element", "accounting", "candidate-mode", "interval-start", "interval-end",
        "comparison-case", "comparison-frame", "reset-layout", "open-scene", "export-html", "add-bookmark"];
      for (const id of inputs) byId(id).disabled = true;
      byId("new-story").hidden = true;
    }
  }

  async function analysisFor(caseId, frame) {
    if (offline) {
      const result = offline.storyFrames?.[activeStoryId]?.[caseId]?.[frame] ?? offline.frames?.[caseId]?.[frame];
      if (result) return result;
      throw new Error("此帧不在离线场景的展示区间内。");
    }
    return (await request("api/frame", { scene, case_id: caseId, frame })).json();
  }

  function refresh() {
    syncControls();
    const serial = ++nextRender;
    const { case_id: caseId, frame_index: frame, comparison_case_id: comparisonId,
      comparison_frame_index: comparisonFrame, view } = scene;
    const frames = new Map([[caseId, frame]]);
    const sweep = scene.analysis_mode === "condition_sweep" ? scene.sweep_case_ids : [];
    for (const id of sweep) {
      if (!frames.has(id)) frames.set(id, 0);
    }
    if (view === "comparison" && comparisonId) frames.set(comparisonId, comparisonFrame ?? 0);
    pending = Promise.all(Array.from(frames, async ([id, index]) => [id, await analysisFor(id, index)]))
      .then(entries => {
        if (serial !== nextRender) return;
        const results = new Map(entries);
        const main = results.get(caseId);
        const other = view === "comparison" && comparisonId ? results.get(comparisonId) : undefined;
        primary = { result: main, caseData: { ...currentCase(), frame: main.representative?.selected_frame_index ?? frame } };
        const otherFrame = other?.representative?.selected_frame_index ?? comparisonFrame ?? 0;
        comparison = other ? { result: other, caseData: { ...cases.get(comparisonId), frame: otherFrame } } : null;
        sweepGraphs = sweep.map(id => elementGraph(results.get(id))).filter(Boolean);
        paint();
        byId("workspace").setAttribute("aria-busy", "false");
      }).catch(error => {
        if (serial === nextRender) note(error.message, true);
        throw error;
      });
    pending.catch(() => {});
    return pending;
  }

  function paint() {
    if (!primary) return;
    const graph = byId("reaction-graph");
    const previousNodeId = document.activeElement?.getAttribute("data-node-id");
    const previousEdgeKey = document.activeElement?.matches(":focus-visible")
      ? document.activeElement.getAttribute("data-edge-key") : undefined;
    const result = primary.result;
    const elementFlux = elementGraph(result);
    const compareFlux = elementGraph(comparison?.result);
    const onSpecies = offline && !elementFlux ? null : id => {
      setEvidenceOpen(true);
      selectedElementSpecies = id;
      currentReaction = selectedElementEdge = undefined;
      if (offline) {
        paint();
        return;
      }
      scene.selection.focus_species = id;
      refresh();
    };
    const onMove = offline ? null : (id, position) => {
      scene.layout = { ...scene.layout, [id]: { ...position, locked: true } };
      paint();
    };
    const renderOptions = { scene, caseData: primary.caseData, mechanismName: dataset.mechanism.name, onMove };
    let rendered;
    if (elementFlux) {
      rendered = renderElementGraph(graph, elementFlux, {
        ...renderOptions, phase: flowPhase, representative: result.representative,
        graphs: !compareFlux && sweepGraphs.length ? sweepGraphs : undefined,
        trace: scene.view === "trace" ? traceAtDepth(result.upstream) : undefined,
        selectedEdgeKey: selectedElementEdge, onSpeciesSelect: onSpecies,
        onEdgeSelect: key => {
          selectedElementEdge = selectedElementEdge === key ? undefined : key;
          selectedElementSpecies = undefined;
          ropEvidence = false;
          setEvidenceOpen(true);
          paint();
          graph.dispatchEvent(new CustomEvent("element-edge-select", { bubbles: true, detail: { edgeKey: selectedElementEdge } }));
        },
      }, compareFlux ? { graph: compareFlux, caseData: comparison.caseData, representative: comparison.result.representative } : undefined);
    } else {
      rendered = renderGraph(graph, result, {
        ...renderOptions, layout, reactions, reactionId: currentReaction, onSpecies,
        onReaction: id => {
          currentReaction = currentReaction === id ? undefined : id;
          setEvidenceOpen(true);
          paint();
        },
      }, comparison);
      layout = rendered.layout;
    }
    if (previousNodeId) {
      Array.from(graph.querySelectorAll("[data-node-id]"))
        .find(item => item.getAttribute("data-node-id") === previousNodeId)?.focus({ preventScroll: true });
    }
    if (previousEdgeKey) {
      Array.from(graph.querySelectorAll("[data-edge-key]"))
        .find(item => item.getAttribute("data-edge-key") === previousEdgeKey)?.focus({ preventScroll: true });
    }
    byId("rate-unit").textContent = (elementFlux ?? result).unit;
    byId("coverage").hidden = !elementFlux;
    if (elementFlux) {
      const total = elementFlux.total_element_flux;
      byId("allocation-coverage").textContent = percent(elementFlux.allocation_coverage);
      byId("unallocated-share").textContent = percent(total ? elementFlux.unallocated_flux / total : 0);
    }
    const speciesCount = elementFlux ? rendered.graph.nodes.length : rendered.graph.nodes.filter(item => item.type === "species").length;
    byId("counts").textContent = `${speciesCount} 个物种 · ${rendered.graph.edges.length} 条连线`;
    byId("graph-caption").textContent = elementFlux
      ? "流带显示物种之间的元素通量。百分比分母为筛选前源物种总出通量。"
      : result.accounting === "gross"
        ? "流带按正、逆反应方向拆分物种贡献。百分比分母为筛选前各侧总贡献。"
        : "流带显示物种与反应间的净贡献。百分比分母为筛选前各侧总贡献。";
    const reactionText = byId("selected-reaction");
    const selectedReaction = elementFlux ? null : reactions.get(currentReaction);
    reactionText.hidden = !selectedReaction;
    reactionText.textContent = selectedReaction ? `原反应 #${selectedReaction.original_number} · ${selectedReaction.equation}` : "";
    const notices = [
      ...(result.diagnostics ?? []), ...(elementFlux?.diagnostics ?? []),
      ...(result.representative?.diagnostics ?? []),
      ...(comparison?.result.diagnostics ?? []), ...(compareFlux?.diagnostics ?? []),
    ];
    if (comparison && comparison.result.accounting !== result.accounting) {
      notices.push("两个工况当前使用不同的贡献口径，证据栏省略差值。");
    }
    const diagnostics = byId("diagnostics");
    diagnostics.replaceChildren(...[...new Set(notices)].map(value => element("p", value)));
    diagnostics.hidden = !notices.length;
    paintCompetition(result.competition);
    paintTraceControls(result.upstream, elementFlux);
    paintComparison(result.comparison);
    paintFuelInteraction(result.fuel_interaction, result.fuel_inlet_estimate, elementFlux, graph);
    paintEvidence();
    paintTimeline();
    syncVisualClock();
  }

  function syncFuelSelector() {
    let field = byId("second-fuel");
    if (!field) {
      field = element("select", undefined, { attrs: { id: "second-fuel" } });
      const label = element("label", "第二燃料入口");
      label.append(field);
      byId("start-species").closest("label").after(label);
      field.addEventListener("change", event => {
        scene.selection.source_species = [scene.selection.start_species, event.target.value].filter(Boolean);
        activeBridge = undefined;
        refresh();
      });
    }
    const first = scene.selection.start_species;
    appendOptions(field, [...species.values()].filter(item => item.id !== first).map(item => [item.id, item.name]), "未指定");
    field.value = scene.selection.source_species?.[1] ?? "";
    field.disabled = !!offline || !first;
  }

  function fuelEvidenceSection(title, rows, empty) {
    const section = element("section");
    section.append(element("h3", title));
    if (rows.length) {
      const list = element("ul", undefined, { className: "fuel-evidence-list" });
      list.append(...rows.map(row => {
        const item = element("li");
        item.append(row);
        return item;
      }));
      section.append(list);
    } else section.append(element("p", empty));
    return section;
  }

  function paintFuelInteraction(report, inlet, graph, svg) {
    let panel = byId("fuel-interaction");
    if (!panel && report) {
      panel = element("details", undefined, { className: "fuel-interaction", attrs: { id: "fuel-interaction", open: "" } });
      svg.parentElement.after(panel);
    }
    if (!panel) return;
    panel.hidden = !report;
    if (!report) return;
    const estimateOpen = byId("fuel-inlet-estimate")?.open;
    const name = id => species.get(id)?.name ?? id;
    const entryLabels = report.source_species.map((id, index) => `入口 ${index + 1} · ${name(id)}`);
    panel.replaceChildren(element("summary", `双燃料交互 · ${entryLabels.join(" / ")}`));
    const conditions = Object.entries(report.control_conditions).map(([key, item]) => {
      const label = ({ temperature: "温度", pressure: "压力", volume: "容积", residence_time: "停留时间", equivalence_ratio: "当量比" })[key] ?? key;
      return `${label} ${item.value} ${item.unit === "1" ? "" : item.unit}`.trim();
    });
    const basis = { fuel_mole: "燃料摩尔", fuel_energy: "燃料能量" }[report.blend_basis];
    if (basis) conditions.unshift(`掺混基准 ${basis}${report.blend ? ` · ${report.blend.unit === "1" ? percent(report.blend.value) : `${report.blend.value} ${report.blend.unit}`}` : ""}`);
    if (conditions.length) panel.append(element("p", conditions.join(" · "), { className: "fuel-controls-summary" }));

    if (graph) {
      const title = svgElement("text", { x: 24, y: 56, "font-size": 13, fill: "var(--ink)", "data-fuel-entry-label": "" }, entryLabels.join(" / "));
      svg.append(title);
      for (const node of svg.querySelectorAll("[data-node-id]")) {
        const index = report.source_species.indexOf(node.dataset.nodeId);
        if (index >= 0) node.setAttribute("data-fuel-inlet", String(index + 1));
      }
    }
    const grid = element("div", undefined, { className: "fuel-evidence-grid" });
    const reactionLabel = row => `#${row.original_number} ${row.equation} · ${edgeDirections[row.direction]} ${formatNumber(row.rate)} ${row.unit}`;
    grid.append(fuelEvidenceSection("直接共参与的反应", report.direct_co_reactions.map(reactionLabel), "当前帧未观察到两燃料同侧参与的反应。"));
    const shared = report.shared_intermediates.map(row => {
      const result = element("div", row.species_name, { attrs: { "data-shared-intermediate": row.species_id } });
      for (const [source, sides] of Object.entries(row.by_fuel)) {
        result.append(element("small", `${name(source)} 净生成 ${formatNumber(sides.generation)} · 净消耗 ${formatNumber(sides.consumption)} ${row.unit}`));
      }
      return result;
    });
    grid.append(fuelEvidenceSection("共享中间体与自由基", shared, "当前帧未观察到共同参与的生成或消耗通道。"));
    const deltas = report.sweep_channel_deltas.slice(0, 12).map(row =>
      `${row.element} · ${name(row.src)} → ${name(row.dst)} · ${row.delta >= 0 ? "+" : ""}${formatNumber(row.delta)} ${row.unit}`);
    grid.append(fuelEvidenceSection("掺混扫描通道变化", deltas, "选择有配比基准的扫描工况，查看相对首个配比的变化。"));
    panel.append(grid);

    const bridges = report.cross_element_bridges.map(row => {
      const entry = element("div", reactionLabel(row));
      for (const [atom, nodes] of Object.entries(row.species_by_element)) {
        const button = element("button", `定位 ${atom} 图`, { attrs: { type: "button", "data-bridge-element": atom } });
        button.disabled = !!offline && atom !== scene.selected_element;
        button.addEventListener("click", () => {
          activeBridge = row;
          if (scene.selected_element === atom) { paint(); return; }
          scene.selected_element = atom;
          scene.selection.focus_species = nodes.find(id => Object.values(row.species_by_element).every(ids => ids.includes(id))) ?? nodes[0];
          selectedElementEdge = selectedElementSpecies = undefined;
          refresh();
        });
        entry.append(button);
      }
      return entry;
    });
    if (bridges.length) panel.append(fuelEvidenceSection("跨元素桥接反应", bridges, ""));
    if (activeBridge && graph) {
      const nodes = new Set(activeBridge.species_by_element[graph.element] ?? []);
      const edgeKeys = new Set(graph.edges.filter(edge => edge.reactions.some(row => row.reaction_id === activeBridge.reaction_id))
        .map(edge => `${edge.src}->${edge.dst}`));
      for (const node of svg.querySelectorAll("[data-node-id], [data-edge-key]")) {
        if (nodes.has(node.dataset.nodeId) || edgeKeys.has(node.dataset.edgeKey)) node.setAttribute("data-fuel-bridge", "true");
      }
    }

    if (inlet?.fractions) {
      const details = element("details", undefined, { attrs: { id: "fuel-inlet-estimate" } });
      details.open = !!estimateOpen;
      details.append(element("summary", "显示外部进料来源估算"), element("p", inlet.label, { className: "fuel-estimate-warning" }),
        element("p", `输入通量单位 ${inlet.feed_unit}`));
      const rows = Object.entries(inlet.fractions).map(([id, fractions]) => {
        const result = fractions ? Object.entries(fractions).map(([label, fraction]) =>
          `${label === "unknown" ? "未知入口" : label} ${percent(fraction)}`).join(" · ") : "不可追溯";
        return `${name(id)} · ${result}`;
      });
      details.append(fuelEvidenceSection(`${inlet.element} 来源份额`, rows, "无可追溯物种。"));
      panel.append(details);
    } else if (inlet?.error) panel.append(element("p", inlet.error, { className: "fuel-estimate-warning" }));
  }

  function setEvidenceOpen(open) {
    evidenceOpen = open;
    byId("workspace").classList.toggle("evidence-open", open);
    byId("evidence-content").hidden = !open;
    const button = byId("evidence-toggle");
    button.setAttribute("aria-expanded", open);
    button.setAttribute("aria-label", open ? "收起反应证据" : "展开反应证据");
    byId("collapsed-coverage").hidden = open || !elementGraph(primary?.result);
  }

  function highlightElementBranch(key) {
    for (const group of byId("reaction-graph").querySelectorAll("[data-edge-key]")) {
      group.setAttribute("opacity", key && group.getAttribute("data-edge-key") !== key ? ".42" : "1");
    }
  }

  function openCompetitionBranch(key) {
    scene.view = "relay";
    selectedElementEdge = key;
    selectedElementSpecies = undefined;
    ropEvidence = false;
    setEvidenceOpen(true);
    refresh().then(() => {
      Array.from(byId("reaction-graph").querySelectorAll("[data-edge-key]"))
        .find(item => item.getAttribute("data-edge-key") === key)?.focus({ preventScroll: true });
    }).catch(() => {});
  }

  function competitionColumn(summary, direction) {
    const incoming = direction === "incoming";
    const rows = summary[direction];
    const total = summary[direction + "_total"];
    const hidden = incoming ? summary.hidden_in : summary.hidden_out;
    const label = incoming ? "流入来源（生成）" : "流出去向（消耗）";
    const column = element("section", undefined, {
      className: `competition-column ${incoming ? "produce" : "consume"}`,
      attrs: { id: `competition-${direction}` },
    });
    const amount = value => `${formatNumber(value, 6)} ${summary.unit}`;
    const heading = element("header");
    heading.append(element("h3", label), element("p", `筛前总通量 ${amount(total)}`));
    column.append(heading);
    const list = element("div", undefined, { className: "competition-branches" });
    for (const row of rows) {
      const key = `${row.src}->${row.dst}`;
      const basis = row.basis === "unique" ? "严格" : "含估算";
      const button = element("button", undefined, {
        className: "competition-branch",
        attrs: { type: "button", "data-branch-id": key, title: `${row.src} → ${row.dst} · ${amount(row.value)} · ${percent(row.share)} · ${basis}` },
      });
      const track = element("i", undefined, { className: "branch-track", attrs: { "aria-hidden": "true" } });
      const bar = element("i", undefined, { className: row.basis !== "unique" ? "estimated" : undefined });
      bar.style.width = `${Math.min(100, Math.max(0, row.share * 100))}%`;
      track.append(bar);
      const value = amount(row.value) + (scene.show_percentages && row.share != null ? ` · ${percent(row.share)}` : "");
      button.append(element("strong", row.neighbor), element("span", basis, { className: "branch-basis" }),
        element("span", value, { className: "branch-value" }), track);
      button.addEventListener("click", () => openCompetitionBranch(key));
      for (const [event, active] of [["mouseenter", true], ["focus", true], ["mouseleave", false], ["blur", false]]) {
        button.addEventListener(event, () => highlightElementBranch(active ? key : selectedElementEdge));
      }
      list.append(button);
    }
    if (!rows.length) list.append(element("p", "当前图无可见分支。", { className: "branch-empty" }));
    const hiddenShare = scene.show_percentages && total > 0 ? ` · ${percent(hidden / total)}` : "";
    column.append(list, element("p", `图中未显示 ${amount(hidden)}${hiddenShare}`, { className: "branch-hidden" }));
    return column;
  }

  function paintCompetition(summary) {
    let panel = byId("competition-view");
    if (scene.view !== "competition" || !elementGraph(primary.result)) {
      if (panel) panel.hidden = true;
      return;
    }
    if (!panel) {
      panel = element("section", undefined, { className: "competition-view", attrs: { id: "competition-view", "aria-label": "路口竞争" } });
      document.querySelector(".canvas").before(panel);
    }
    panel.hidden = false;
    if (!summary || summary.incoming_total === null) {
      panel.replaceChildren(element("p", "请选择含追踪元素且位于当前图中的关注物种。"));
      return;
    }
    const columns = element("div", undefined, { className: "competition-columns" });
    columns.append(competitionColumn(summary, "incoming"), competitionColumn(summary, "outgoing"));
    panel.replaceChildren(element("h3", `${summary.species_id} · ${summary.element} 元素分支`), columns);
  }

  function traceAtDepth(trace) {
    if (!trace) return { nodes: [], edges: [] };
    const nodes = trace.nodes.filter(item => item.depth <= traceDepth);
    const depths = new Map(nodes.map(item => [item.id, item.depth]));
    return {
      nodes, edges: trace.edges.filter(item => depths.has(item.src) && depths.get(item.dst) < traceDepth),
    };
  }

  function paintTraceControls(trace, flux) {
    let panel = byId("trace-controls");
    if (scene.view !== "trace" || !flux) {
      if (panel) panel.hidden = true;
      return;
    }
    if (!panel) {
      panel = element("section", undefined, { className: "competition-view fields", attrs: { id: "trace-controls", "aria-label": "目标追溯" } });
      const fields = element("div", undefined, { className: "field-pair" });
      const target = element("select", undefined, { attrs: { id: "trace-target" } });
      const depth = element("select", undefined, { attrs: { id: "trace-depth" } });
      const targetLabel = element("label", "目标物种");
      const depthLabel = element("label", "追溯深度");
      targetLabel.append(target);
      depthLabel.append(depth);
      fields.append(targetLabel, depthLabel);
      panel.append(fields, element("p", undefined, { className: "representative-note", attrs: { id: "trace-note" } }));
      appendOptions(depth, Array.from({ length: 6 }, (_, index) => [index + 1, `${index + 1} 层`]));
      target.addEventListener("change", () => {
        scene.selection.end_species = target.value || null;
        selectedElementEdge = undefined;
        refresh();
      });
      depth.addEventListener("change", () => { traceDepth = Number(depth.value); paint(); });
      document.querySelector(".canvas").before(panel);
    }
    panel.hidden = false;
    const target = byId("trace-target");
    const choices = Array.from(species.values()).filter(item => item.composition[flux.element] > 0)
      .map(item => [item.id, item.name]);
    appendOptions(target, choices, "未指定");
    target.disabled = !!offline;
    target.value = trace?.target ?? "";
    byId("trace-depth").value = traceDepth;
    byId("trace-note").textContent = trace?.nodes.length
      ? "只沿流入方向展开；回指表示已出现的上游物种。"
      : "当前图中没有可追溯的目标，检查追踪元素和节点预算。";
  }

  function paintComparison(result) {
    const board = byId("comparison-result");
    board.hidden = scene.view !== "comparison" || !result;
    if (board.hidden) return;
    const labels = ["有向支路", "基准", "对照", "绝对差", "份额差（百分点）", "方向"];
    const table = element("table", undefined, { attrs: { id: "comparison-table" } });
    const columns = element("tr");
    columns.append(...labels.map(label => element("th", label, { attrs: { scope: "col" } })));
    const header = element("thead");
    header.append(columns);
    const body = element("tbody");
    for (const row of result.edges) {
      const line = element("tr");
      const display = (value, shown) => shown ? formatNumber(value, 6) : "0（未显示）";
      const delta = (row.share_diff_pp > 0 ? "+" : "") + formatNumber(row.share_diff_pp, 4);
      const values = [
        `${row.src} → ${row.dst}`, display(row.value_a, row.shown_a), display(row.value_b, row.shown_b),
        formatNumber(row.abs_diff, 6), delta, row.direction_flipped ? "翻转" : "—",
      ];
      line.append(...values.map(value => element("td", value)));
      body.append(line);
    }
    table.append(header, body);
    const scroll = element("div", undefined, { className: "comparison-table-scroll" });
    scroll.append(table);
    const first = cases.get(result.case_a).label;
    const second = cases.get(result.case_b).label;
    board.replaceChildren(
      element("h3", "显示支路差值"),
      element("p", `基准 ${first} · 对照 ${second} · ${result.unit}`),
      scroll,
    );
  }

  function buildReactionRow(item, detail, className = "") {
    const row = element("li");
    const heading = element("div", undefined, { className: "reaction-name" });
    heading.append(element("strong", `#${item.original_number}`), " " + item.equation);
    row.append(heading, element("div", detail, { className: `reaction-basis ${className}` }));
    return row;
  }

  function paintUnallocated(graph) {
    byId("collapsed-coverage-value").textContent = percent(graph.allocation_coverage);
    byId("unallocated-context").textContent = `严格分配覆盖率 ${percent(graph.allocation_coverage)}`;
    byId("unallocated-reactions").replaceChildren(...graph.top_unallocated.map(item => buildReactionRow(
      item, `${formatNumber(item.flux)} ${graph.unit} · 占总元素通量 ${percent(item.share_of_total)}`, "estimated",
    )));
  }

  function evidenceQuantities(rows) {
    const list = element("dl", undefined, { className: "evidence-quantities" });
    for (const [label, value, id] of rows) {
      const data = element("dd", value);
      if (id) data.id = id;
      list.append(element("dt", label), data);
    }
    return list;
  }

  function paintElementEvidence(inspector, graph) {
    const value = amount => `${formatNumber(amount, 6)} ${graph.unit}`;
    const edge = graph.edges.find(item => `${item.src}->${item.dst}` === selectedElementEdge);
    if (edge) {
      const source = graph.nodes.find(node => node.id === edge.src);
      inspector.append(
        element("h3", `${edge.src} → ${edge.dst}`, { className: "edge-title" }),
        evidenceQuantities([
          ["边总通量", value(edge.value)],
          ["严格分配", value(edge.strict_value)],
          ["估算分配", value(edge.estimated_value)],
          ["筛前总出通量分母", value(source?.total_out), "edge-outflow"],
          ["占筛前总出通量", percent(edge.share_of_src_out)],
        ]),
      );
      const members = element("ol", undefined, { className: "reaction-list", attrs: { id: "edge-reactions" } });
      const ordered = [...edge.reactions].sort((a, b) => b.flux - a.flux || a.original_number - b.original_number);
      for (const item of ordered) {
        const basis = { unique: "严格", group_match: "组成匹配估算", proportional: "比例分配估算" }[item.basis];
        const companion = item.companion_species?.length ? ` · 伴随 ${item.companion_species.join("、")}` : "";
        const detail = `${value(item.flux)} · ${basis} · ${edgeDirections[item.direction]}${companion}`;
        members.append(buildReactionRow(item, detail, item.basis === "unique" ? "" : "estimated"));
      }
      inspector.append(element("h3", "成员反应"), members);
      return;
    }
    if (selectedElementEdge) {
      inspector.append(element("p", "当前筛选设置隐藏了所选流带。", { className: "empty" }));
      return;
    }
    const focusId = selectedElementSpecies ?? scene.selection.focus_species;
    const focus = graph.nodes.find(node => node.id === focusId);
    if (focus) {
      inspector.append(
        element("h3", focus.label, { className: "edge-title" }),
        evidenceQuantities([
          ["筛前总流入", value(focus.total_in)],
          ["筛前总流出", value(focus.total_out)],
          ["严格分配流出", value(focus.strict_out)],
        ]),
      );
    }
    inspector.append(element("p", "点击流带查看成员反应。", { className: "empty" }));
  }

  function evidenceMeta(inspector, caseData, focus) {
    const { state, frame, axis } = caseData;
    const entries = [
      [axis.label || axisNames[axis.kind], `${formatNumber(axis.values[frame], 6)} ${axis.unit}`],
      ["温度", state.temperature?.[frame] == null ? "—" : `${formatNumber(state.temperature[frame], 6)} K`],
      ["压力", state.pressure?.[frame] == null ? "—" : `${formatNumber(state.pressure[frame], 6)} Pa`],
    ];
    if (focus) {
      const index = species.get(focus.species_id).index;
      entries.push(["摩尔分数", formatNumber(state.mole_fractions?.[frame]?.[index], 5)]);
      if (state.net_production_rates) {
        const total = state.net_production_rates[frame][index];
        entries.push(["物种净生成速率", `${formatNumber(total)}`]);
        entries.push(["速率单位", primary.result.unit]);
      }
    }
    const section = element("section", undefined, { className: "metadata" });
    const list = element("dl");
    entries.forEach(([key, value]) => list.append(element("dt", key), element("dd", value)));
    section.append(element("h3", "帧状态"), list);
    inspector.append(section);
  }

  function focusSection(direction, focus, result) {
    const directionText = direction === "produce" ? "生成" : "消耗";
    const total = focus.denominators[direction];
    const hidden = focus.hidden[direction];
    const section = element("section", undefined, { className: "contribution" });
    const heading = element("div", undefined, { className: "contribution-heading" });
    const summary = element("div", undefined, { className: "summary-lines" });
    const line = (label, value) => {
      const fraction = total > 0 ? value / total : null;
      const text = `${label} ${formatNumber(value)}${scene.show_percentages && fraction !== null ? `（${percent(fraction)}）` : ""}`;
      return element("div", text);
    };
    summary.append(line("筛选前贡献", total), line("图中未显示", hidden));
    if (comparison?.result.focus && result.accounting === comparison.result.accounting) {
      const reference = comparison.result.focus.denominators[direction];
      summary.append(element("div", `对照 ${formatNumber(reference)} · 差 ${formatNumber(reference - total)}`));
    }
    heading.append(element("h3", directionText, { className: direction }), summary);
    section.append(heading);
    const list = element("div", undefined, { className: "contribution-list" });
    const entries = focus.entries.filter(entry => entry.direction === direction);
    if (!entries.length) {
      list.append(element("p", "此帧无可用贡献", { className: "empty" }));
    }
    for (const entry of entries.slice(0, 4)) {
      const reaction = reactions.get(entry.reaction_id);
      const button = element("button", undefined, {
        className: `entry ${direction}`,
        attrs: {
          type: "button", "aria-pressed": currentReaction === entry.reaction_id,
          "data-displayed": entry.displayed,
          title: `原反应 #${reaction.original_number} · ${directionText} ${formatNumber(entry.value)} ${result.unit} · ${percent(entry.share)}${entry.displayed ? "" : " · 未显示在图中"}`,
        },
      });
      const equation = element("span", undefined, { className: "entry-equation" });
      equation.append(element("span", `#${reaction.original_number}`, { className: "entry-number" }), reaction.equation);
      const amount = scene.show_percentages ? `${formatNumber(entry.value)} · ${percent(entry.share)}` : formatNumber(entry.value);
      const track = element("span", undefined, { className: "entry-track", attrs: { "aria-hidden": "true" } });
      const bar = element("i");
      bar.style.width = `${Math.max(0, Math.min(100, (entry.share || 0) * 100))}%`;
      track.append(bar);
      button.append(equation, element("span", amount, { className: "entry-value" }), track);
      button.addEventListener("click", () => {
        currentReaction = currentReaction === entry.reaction_id ? undefined : entry.reaction_id;
        paint();
      });
      list.append(button);
    }
    if (entries.length > 4) {
      const remainder = element("details");
      const full = element("ol", undefined, { className: "additional-entries", attrs: { start: 5 } });
      remainder.append(element("summary", `其余 ${entries.length - 4} 条`), full);
      for (const entry of entries.slice(4)) {
        const reaction = reactions.get(entry.reaction_id);
        const amount = `${formatNumber(entry.value)} ${result.unit}${scene.show_percentages ? ` · ${percent(entry.share)}` : ""}`;
        const button = element("button", `#${reaction.original_number} ${reaction.equation} · ${amount}`, { attrs: { type: "button" } });
        button.addEventListener("click", () => { currentReaction = entry.reaction_id; paint(); });
        const item = element("li");
        item.append(button);
        full.append(item);
      }
      list.append(remainder);
    }
    section.append(list);
    return section;
  }

  function reactionDetails(inspector, result) {
    const reaction = reactions.get(currentReaction);
    if (!reaction) return;
    const section = element("section", undefined, { className: "reaction-details" });
    const heading = element("div", undefined, { className: "contribution-heading" });
    const close = element("button", "清除反应选择", { attrs: { type: "button" } });
    close.addEventListener("click", () => { currentReaction = undefined; paint(); });
    heading.append(element("h3", `原反应 #${reaction.original_number}`), close);
    section.append(heading, element("p", reaction.equation));
    const rateSets = [[result, comparison ? "当前工况" : null], [comparison?.result, comparison ? "对照工况" : null]];
    for (const [frameResult, label] of rateSets) {
      const rates = frameResult?.rates_by_reaction?.[currentReaction];
      if (!rates) continue;
      const list = element("dl");
      for (const [key, rateLabel] of [["forward", "原始正向速率"], ["reverse", "原始逆向速率"], ["net", "原始净速率"]]) {
        list.append(element("dt", rateLabel), element("dd", formatNumber(rates[key], 5)));
      }
      list.append(element("dt", "速率单位"), element("dd", result.unit));
      if (label) section.append(element("p", label));
      section.append(list);
    }
    if (!section.querySelector("dl")) {
      section.append(element("p", "当前帧的反应结果未在此处显示。"));
    }
    inspector.append(section);
  }

  function paintEvidence() {
    const inspector = byId("inspector");
    inspector.replaceChildren();
    const result = primary.result;
    const flux = elementGraph(result);
    const showRop = !!flux && ropEvidence;
    byId("evidence-tools").hidden = !flux;
    byId("toggle-rop").setAttribute("aria-pressed", showRop);
    byId("toggle-rop").textContent = showRop ? "返回元素通量证据" : "查看自由基/物种 ROP 详情";
    byId("rop-focus-field").hidden = !showRop || !!offline;
    byId("rop-focus").value = scene.selection.focus_species ?? "";
    setEvidenceOpen(evidenceOpen);
    if (flux) {
      paintUnallocated(flux);
      if (!showRop) {
        paintElementEvidence(inspector, flux);
        return;
      }
    }
    const focus = result.focus;
    if (focus) {
      const item = species.get(focus.species_id);
      const heading = element("div", undefined, { className: "species-heading" });
      const composition = Object.entries(item.composition).map(([atom, count]) => `${atom}₍${count}₎`).join(" ");
      const name = Object.hasOwn(scene.labels, item.id) ? scene.labels[item.id] || item.name : item.name;
      heading.append(element("div", name, { className: "species-name" }),
        element("div", composition || "元素组成未导入", { className: "species-meta" }));
      inspector.append(heading);
    } else {
      inspector.append(element("p", "选择关注物种可查看生成与消耗贡献。", { className: "empty" }));
    }
    reactionDetails(inspector, result);
    if (focus) inspector.append(focusSection("produce", focus, result), focusSection("consume", focus, result));
    evidenceMeta(inspector, primary.caseData, focus);
  }

  function paintTimeline() {
    const caseData = primary.caseData;
    const { axis, state, frame } = caseData;
    const coordinate = index => `${formatNumber(axis.values[index], 6)} ${axis.unit}`;
    const indices = desiredFrames(caseData);
    const sweep = scene.analysis_mode === "condition_sweep";
    const representative = primary.result.representative;
    const raw = !sweep && (scene.analysis_mode === "time_series" || !representative);
    byId("raw-track").hidden = !raw;
    byId("scan-points").hidden = !sweep;
    byId("representative-note").hidden = raw || sweep;
    byId("add-bookmark").hidden = sweep;
    if (sweep) {
      paintSweepTrack(caseData);
      paintBookmarks(caseData);
      return;
    }
    if (!raw) {
      const confirmed = representative.rule_kind === "steady" && caseData.converged;
      const label = confirmed ? "已确认稳态" : representative.is_integral ? "窗口积分" : "指定代表帧";
      const values = representative.is_integral ? representative.interval.map(value => formatNumber(value, 6)).join("–")
        : formatNumber(representative.selected_coordinate, 6);
      byId("axis-name").textContent = "代表态";
      byId("coordinate").textContent = values + " " + representative.coordinate_unit;
      byId("frame-count").textContent = label;
      byId("representative-note").textContent = confirmed ? "固定工况 · 流带亮纹独立循环" : label;
      paintBookmarks(caseData);
      return;
    }
    byId("axis-name").textContent = axisNames[axis.kind];
    byId("coordinate").textContent = coordinate(frame);
    byId("frame-count").textContent = `采样帧 ${frame + 1} / ${axis.values.length}`;
    byId("frame").setAttribute("aria-valuetext", coordinate(frame));
    byId("axis-first").textContent = coordinate(indices[0] ?? 0);
    byId("axis-last").textContent = coordinate(indices.at(-1) ?? axis.values.length - 1);
    const trace = byId("trace");
    trace.replaceChildren();
    const focus = species.get(scene.selection.focus_species);
    const series = state.mole_fractions;
    if (focus && series) {
      const first = indices[0] ?? 0;
      const last = indices.at(-1) ?? axis.values.length - 1;
      const points = indices.map(index => [index, series[index][focus.index]]).filter(([, value]) => value !== null);
      if (points.length) {
        const [min, max] = points.reduce(([low, high], [, value]) =>
          [Math.min(low, value), Math.max(high, value)], [Infinity, -Infinity]);
        const x = index => first === last ? 400 : (index - first) * 800 / (last - first);
        const y = value => min === max ? 23 : 41 - (value - min) * 34 / (max - min);
        const d = points.map(([index, value], i) => `${i === 0 ? "M" : "L"}${x(index)} ${y(value)}`).join("");
        trace.append(svgElement("path", { d, fill: "none", stroke: "var(--produce)", "stroke-width": 1.75 }));
        if (series[frame]?.[focus.index] != null) {
          trace.append(svgElement("circle", { cx: x(frame), cy: y(series[frame][focus.index]), r: 3, fill: "var(--produce)" }));
        }
      }
      byId("trace-label").textContent = `${focus.name} 摩尔分数 · 按采样帧排列`;
    } else {
      byId("trace-label").textContent = axis.values.length > 1 ? "按采样帧排列" : "单帧工况";
    }
    paintBookmarks(caseData);
  }

  function sweepLabel(caseData) {
    const parameter = caseData.conditions?.[dataset.sweep_parameter];
    if (!parameter) return caseData.label;
    if (parameter.basis === "fuel_mole" && parameter.unit === "1") return formatNumber(parameter.value * 100, 6) + "%";
    return formatNumber(parameter.value, 6) + (parameter.unit === "1" ? "" : " " + parameter.unit);
  }

  function paintSweepTrack(caseData) {
    const group = scene.sweep_case_ids;
    const current = group.indexOf(caseData.id);
    byId("axis-name").textContent = "工况扫描（参数切换，非时间演化）";
    byId("coordinate").textContent = sweepLabel(caseData);
    const basis = caseData.conditions?.[dataset.sweep_parameter]?.basis;
    byId("frame-count").textContent = `扫描点 ${current + 1} / ${group.length}${basis === "fuel_mole" ? " · 燃料摩尔基准" : ""}`;
    const track = byId("scan-points");
    const focused = document.activeElement?.dataset.caseId;
    track.replaceChildren(...group.map(id => {
      const item = cases.get(id);
      const value = sweepLabel(item);
      const button = element("button", value, { attrs: {
        type: "button", "data-case-id": id, title: item.label, "aria-pressed": id === caseData.id,
      } });
      button.addEventListener("click", () => setCase(id));
      return button;
    }));
    if (focused) Array.from(track.children).find(button => button.dataset.caseId === focused)?.focus({ preventScroll: true });
  }

  function paintBookmarks(caseData) {
    const { axis } = caseData;
    const bookmarks = byId("bookmarks");
    bookmarks.replaceChildren();
    bookmarks.hidden = scene.analysis_mode === "condition_sweep";
    for (const item of scene.bookmarks.filter(value => (value.case_id ?? scene.case_id) === scene.case_id)) {
      const button = element("button", formatNumber(item.position, 5) + " " + axis.unit, {
        attrs: { type: "button", title: item.title },
      });
      button.addEventListener("click", () => setFrame(nearestCoordinate(axis.values, item.position)));
      bookmarks.append(button);
    }
  }

  function elementGraph(result) {
    return result?.element_flux ?? (result?.element ? result : null);
  }

  function visualOnlyPlayback() {
    return !!elementGraph(primary?.result) && scene.analysis_mode !== "time_series";
  }

  function canAnimateFlow() {
    return byId("reaction-graph").getAttribute("data-graph") === "element"
      && !explicitPhase && !visualPaused && !motionPreference.matches;
  }

  function writeFlowPhase(value) {
    flowPhase = ((value % 1) + 1) % 1;
    updateFlowPhase(byId("reaction-graph"), flowPhase);
  }

  function animateFlow(now) {
    visualTick = undefined;
    if (canAnimateFlow()) {
      writeFlowPhase((now % CYCLE_DURATION_MS) / CYCLE_DURATION_MS);
      visualTick = requestAnimationFrame(animateFlow);
    }
  }

  function syncVisualClock() {
    const animating = canAnimateFlow();
    if (animating && visualTick === undefined) visualTick = requestAnimationFrame(animateFlow);
    if (!animating && visualTick !== undefined) {
      cancelAnimationFrame(visualTick);
      visualTick = undefined;
    }
    if (visualOnlyPlayback()) {
      const hasFlow = !!byId("reaction-graph").querySelector("[data-flow-pulse]");
      byId("play").disabled = motionPreference.matches || !hasFlow;
      updatePlayButton(animating && hasFlow, true);
    }
  }

  async function setPhase(value) {
    if (!Number.isFinite(value)) throw new TypeError("视觉相位必须为有限数值。");
    explicitPhase = true;
    writeFlowPhase(value);
    syncVisualClock();
  }

  function updatePlayButton(active, visual = false) {
    const button = byId("play");
    button.setAttribute("aria-pressed", active);
    button.setAttribute("aria-label", (active ? "暂停" : "播放") + (visual ? "流动" : ""));
    button.querySelector("path").setAttribute("d", active ? "M5 3h3v14H5zm7 0h3v14h-3z" : "M6 3l10 7-10 7Z");
  }

  function stop() {
    if (timer) clearInterval(timer);
    timer = undefined;
    updatePlayButton(false);
  }

  function play() {
    if (visualOnlyPlayback()) {
      visualPaused = canAnimateFlow();
      explicitPhase = false;
      if (visualPaused) writeFlowPhase(0);
      syncVisualClock();
      return;
    }
    if (timer) {
      stop();
      visualPaused = true;
      explicitPhase = false;
      writeFlowPhase(0);
      syncVisualClock();
      return;
    }
    const frames = desiredFrames(currentCase());
    if (frames.length < 2) return;
    if (scene.frame_index >= frames.at(-1)) setFrame(frames[0]);
    explicitPhase = visualPaused = false;
    syncVisualClock();
    updatePlayButton(true);
    timer = setInterval(() => {
      const next = frames.find(index => index > scene.frame_index);
      if (next === undefined) return stop();
      setFrame(next);
    }, 115);
  }

  function setFrame(index) {
    if (!Number.isInteger(index)) return pending;
    scene.frame_index = nearest(desiredFrames(currentCase()), index);
    return refresh();
  }

  function setCase(caseId) {
    if (!cases.has(caseId)) return pending;
    stop();
    if (!offline) activeStoryId = undefined;
    scene.case_id = caseId;
    scene.interval = null;
    const next = currentCase();
    scene.frame_index = scene.analysis_mode === "time_series" ? 0 : next.axis.values.length - 1;
    if (scene.analysis_mode !== "time_series") {
      scene.representative_rule = next.converged
        ? representativeRule("steady") : representativeRule("explicit_frame", scene.frame_index);
    }
    currentReaction = selectedElementEdge = undefined;
    layout = undefined;
    if (scene.view === "comparison") setComparison();
    else if (scene.comparison_case_id === caseId) {
      scene.comparison_case_id = null;
      scene.comparison_frame_index = null;
    }
    return refresh();
  }

  function setAnalysisMode(mode) {
    let next = currentCase();
    if (mode === "condition_sweep") {
      scene.sweep_case_ids = dataset.sweep_case_ids;
      if (!scene.sweep_case_ids.includes(next.id)) next = cases.get(scene.sweep_case_ids[0]);
    } else if (mode === "time_series") {
      next = [...cases.values()].find(item => item.axis.kind === "time" && item.axis.values.length > 1)
        ?? [...cases.values()].find(item => item.axis.values.length > 1) ?? next;
    } else if (!next.converged) {
      next = [...cases.values()].find(item => item.converged) ?? next;
    }
    scene.analysis_mode = mode;
    if (mode === "time_series") scene.representative_rule = representativeRule("explicit_frame", 0);
    return setCase(next.id);
  }

  function comparableCases() {
    const first = currentCase();
    return [...cases.values()].filter(other => {
      if (other.id === first.id) return false;
      if (!scene.selected_element) return true;
      if (scene.analysis_mode === "condition_sweep") return scene.sweep_case_ids.includes(other.id);
      if (scene.analysis_mode !== "time_series" && scene.representative_rule.kind === "steady") {
        return !!other.converged === !!first.converged;
      }
      return other.axis.kind === first.axis.kind && other.axis.unit === first.axis.unit;
    });
  }

  function setComparison() {
    const available = comparableCases();
    if (!available.length) {
      scene.view = "relay";
      scene.comparison_case_id = null;
      scene.comparison_frame_index = null;
      return;
    }
    const chosen = available.find(value => value.id === scene.comparison_case_id) ?? available[0];
    scene.comparison_case_id = chosen.id;
    scene.comparison_frame_index = scene.analysis_mode === "time_series" || !scene.selected_element
      ? frameFor(chosen, scene.selection.focus_species) : chosen.axis.values.length - 1;
  }

  function setStory(id) {
    const card = scene.stories.find(item => item.id === id);
    if (!card) return pending;
    stop();
    activeStoryId = id;
    if (card.snapshot) {
      scene = { ...structuredClone(card.snapshot), stories: scene.stories };
    } else {
      scene.case_id = card.case_id;
      scene.interval = card.interval;
      scene.view = card.view;
      scene.show_percentages = card.show_percentages;
      scene.comparison_case_id = card.comparison_case_id;
      scene.comparison_frame_index = null;
      if (scene.view === "comparison") setComparison();
      scene.frame_index = desiredFrames(currentCase())[0] ?? 0;
    }
    currentReaction = selectedElementEdge = selectedElementSpecies = undefined;
    ropEvidence = false;
    layout = undefined;
    return refresh();
  }

  function stories() {
    const list = byId("stories");
    list.replaceChildren();
    for (const [index, card] of scene.stories.entries()) {
      const row = element("li");
      const button = element("button", card.title, { attrs: { type: "button" } });
      button.addEventListener("click", () => {
        byId("stories-dialog").close();
        setStory(card.id);
      });
      row.append(button);
      if (!offline) {
        for (const [direction, label] of [[-1, "上移"], [1, "下移"]]) {
          const reorder = element("button", label, { attrs: { type: "button" } });
          reorder.disabled = index + direction < 0 || index + direction >= scene.stories.length;
          reorder.addEventListener("click", () => {
            [scene.stories[index], scene.stories[index + direction]] = [scene.stories[index + direction], scene.stories[index]];
            stories();
          });
          row.append(reorder);
        }
        const remove = element("button", "移除", { attrs: { type: "button" } });
        remove.addEventListener("click", () => { scene.stories.splice(index, 1); stories(); });
        row.append(remove);
      }
      row.append(element("p", `${viewNames[card.view]} · ${cases.get(card.case_id).label}`));
      if (card.notes) row.append(element("p", card.notes));
      list.append(row);
    }
    if (!scene.stories.length) list.append(element("li", "尚未保存故事卡。"));
  }

  function updateInterval() {
    const values = currentCase().axis.values;
    const first = byId("interval-start");
    const last = byId("interval-end");
    if (!first.checkValidity() || !last.checkValidity() || !first.value || !last.value) return;
    const i = Number(first.value) - 1;
    const j = Number(last.value) - 1;
    if (i > j) return note("起始帧须位于结束帧之前。");
    scene.interval = i === 0 && j === values.length - 1 ? null : {
      start: Math.min(values[i], values[j]), end: Math.max(values[i], values[j]),
    };
    stop();
    layout = undefined;
    refresh();
  }

  function download(blob, name) {
    const url = URL.createObjectURL(blob);
    const link = element("a", undefined, { attrs: { href: url, download: name } });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function exportScene(button) {
    const format = button.dataset.export;
    button.disabled = true;
    byId("export-menu").open = false;
    note(`正在生成 ${format.toUpperCase()}。`, true);
    try {
      const path = format === "html" ? "api/export/html" : "api/export/media";
      const payload = { scene, format };
      const response = await request(path, payload);
      download(await response.blob(), `reaction-map.${format}`);
      note(`${format.toUpperCase()} 已生成。`);
    } catch (error) {
      note(error.message, true);
    } finally {
      button.disabled = false;
    }
  }

  function uploadFile(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.addEventListener("load", () => resolve({ name: file.name, base64: reader.result.split(",", 2)[1] }));
      reader.addEventListener("error", () => reject(reader.error));
      reader.readAsDataURL(file);
    });
  }

  async function openDataset(route, payload, choice) {
    const select = byId("dataset-source");
    select.disabled = true;
    note("正在读取数据集。", true);
    try {
      const body = await (await request(route, payload)).json();
      stop();
      sourceChoice = choice;
      mountDataset(body.dataset, body.default_scene);
      await refresh();
      note("数据集已打开。");
      return true;
    } catch (error) {
      note(`无法打开数据集：${error.message}`, true);
      return false;
    } finally {
      select.disabled = false;
      select.value = sourceChoice;
    }
  }

  function bindControls() {
    byId("evidence-toggle").addEventListener("click", () => setEvidenceOpen(!evidenceOpen));
    byId("toggle-rop").addEventListener("click", () => {
      ropEvidence = !ropEvidence;
      currentReaction = undefined;
      paintEvidence();
    });
    byId("rop-focus").addEventListener("change", event => {
      scene.selection.focus_species = event.target.value || null;
      currentReaction = undefined;
      refresh();
    });
    byId("dataset-source").addEventListener("change", event => {
      const choice = event.target.value;
      if (choice === "import-json") {
        event.target.value = sourceChoice;
        byId("dataset-file").click();
      } else if (choice === "import-chemkin") {
        event.target.value = sourceChoice;
        byId("import-chemkin-dialog").showModal();
      } else {
        openDataset("api/preset", { preset: choice }, choice);
      }
    });
    byId("dataset-file").addEventListener("change", async event => {
      const [file] = event.target.files;
      if (!file) return;
      try {
        const document = JSON.parse(await file.text());
        await openDataset("api/import/json", { dataset: document }, "current");
      } catch (error) {
        note(`无法读取 JSON：${error.message}`, true);
      } finally {
        event.target.value = "";
      }
    });
    byId("close-chemkin").addEventListener("click", () => byId("import-chemkin-dialog").close());
    byId("import-chemkin").addEventListener("submit", async event => {
      event.preventDefault();
      const submit = event.submitter;
      submit.disabled = true;
      try {
        const [workbook, gasOut] = await Promise.all(["chemkin-workbook", "chemkin-gas-out"]
          .map(id => uploadFile(byId(id).files[0])));
        if (await openDataset("api/import/chemkin", { workbook, gas_out: gasOut }, "current")) {
          event.target.reset();
          byId("import-chemkin-dialog").close();
        }
      } catch (error) {
        note(`无法读取所选文件：${error.message}`, true);
      } finally {
        submit.disabled = false;
      }
    });
    byId("analysis-mode").addEventListener("change", event => setAnalysisMode(event.target.value));
    byId("selected-element").addEventListener("change", event => {
      scene.selected_element = event.target.value || null;
      selectedElementEdge = undefined;
      selectedElementSpecies = undefined;
      ropEvidence = false;
      refresh();
    });
    byId("strict-only").addEventListener("change", event => {
      scene.show_estimated_edges = !event.target.checked;
      selectedElementEdge = undefined;
      refresh();
    });
    byId("case").addEventListener("change", event => setCase(event.target.value));
    byId("frame").addEventListener("input", event => { stop(); setFrame(Number(event.target.value)); });
    byId("play").addEventListener("click", play);
    motionPreference.addEventListener("change", () => {
      if (motionPreference.matches && !explicitPhase) writeFlowPhase(0);
      syncVisualClock();
    });
    for (const [id, key] of Object.entries(settings)) {
      byId(id).addEventListener("change", event => {
        const input = event.target;
        if (!input.checkValidity()) {
          note(input.validationMessage, true);
          syncControls();
          return;
        }
        if (key === "threshold_mode") scene.selection.threshold = 0;
        if (["max_species", "max_edges", "threshold"].includes(key)) {
          const denominator = key === "threshold" && scene.selection.threshold_mode === "relative" ? 100 : 1;
          scene.selection[key] = Number(input.value) / denominator;
        } else {
          scene.selection[key] = input.value || null;
          if (key === "focus_species") {
            selectedElementEdge = undefined;
            selectedElementSpecies = undefined;
          }
          if (key === "start_species") {
            const additional = (scene.selection.source_species ?? []).slice(1)
              .filter(id => id !== scene.selection.start_species);
            scene.selection.source_species = [scene.selection.start_species, ...additional].filter(Boolean);
          }
        }
        currentReaction = undefined;
        layout = undefined;
        refresh();
      });
    }
    for (const [id, key] of [["accounting", "accounting"], ["candidate-mode", "candidate_mode"]]) {
      byId(id).addEventListener("change", event => { scene[key] = event.target.value; layout = undefined; refresh(); });
    }
    byId("percentages").addEventListener("change", event => { scene.show_percentages = event.target.checked; paint(); });
    byId("theme").addEventListener("change", event => { scene.theme = event.target.value; syncControls(); paint(); });
    byId("scale").addEventListener("change", event => { scene.scale.mode = event.target.value; paint(); });
    byId("scale-maximum").addEventListener("change", event => {
      const input = event.target;
      const value = input.value ? Number(input.value) : null;
      if (!input.checkValidity() || (value !== null && value <= 0)) {
        note("尺度上限须大于 0。");
        input.value = scene.scale.maximum ?? "";
        return;
      }
      scene.scale.maximum = value;
      paint();
    });
    byId("reset-layout").addEventListener("click", () => { scene.layout = {}; layout = undefined; paint(); });
    byId("interval-start").addEventListener("change", updateInterval);
    byId("interval-end").addEventListener("change", updateInterval);
    for (const tab of document.querySelectorAll("[data-view]")) {
      tab.addEventListener("click", () => {
        scene.view = tab.dataset.view;
        if (scene.view === "comparison") setComparison();
        layout = undefined;
        refresh();
      });
    }
    byId("comparison-case").addEventListener("change", event => {
      scene.comparison_case_id = event.target.value;
      setComparison();
      refresh();
    });
    byId("comparison-frame").addEventListener("change", event => {
      if (!event.target.checkValidity() || !event.target.value) return;
      scene.comparison_frame_index = Number(event.target.value) - 1;
      refresh();
    });
    byId("open-scene").addEventListener("click", () => byId("scene-file").click());
    byId("scene-file").addEventListener("change", async event => {
      try {
        const [file] = event.target.files;
        if (!file) return;
        const parsed = JSON.parse(await file.text());
        if (parsed.dataset_fingerprint !== dataset.fingerprint) throw new Error("请先打开场景关联的数据集。");
        const restored = await (await request("api/scene", { scene: parsed })).json();
        stop();
        scene = restored;
        activeStoryId = currentReaction = layout = undefined;
        if (scene.view === "comparison" && scene.comparison_case_id === null) setComparison();
        await refresh();
        note("场景已恢复。");
      } catch (error) {
        note(`无法打开场景：${error.message}`, true);
      } finally {
        event.target.value = "";
      }
    });
    byId("save-scene").addEventListener("click", () => {
      download(new Blob([JSON.stringify(scene, null, 2)], { type: "application/json" }), fileName);
    });
    for (const button of document.querySelectorAll("[data-export]")) {
      button.addEventListener("click", () => exportScene(button));
    }
    byId("add-bookmark").addEventListener("click", () => {
      const data = currentCase();
      const axis = data.axis;
      const position = axis.values[scene.frame_index];
      if (!scene.bookmarks.some(item => item.case_id === data.id && item.position === position)) {
        scene.bookmarks.push({
          id: "bookmark-" + Date.now(), title: `采样帧 ${scene.frame_index + 1}`, position, case_id: data.id,
        });
      }
      paintTimeline();
    });
    byId("open-stories").addEventListener("click", () => { stories(); byId("stories-dialog").showModal(); });
    byId("close-stories").addEventListener("click", () => byId("stories-dialog").close());
    byId("new-story").addEventListener("submit", event => {
      event.preventDefault();
      const title = byId("story-title").value.trim();
      if (!title) return;
      scene.stories.push({
        id: "story-" + Date.now(), title, notes: byId("story-notes").value,
        case_id: scene.case_id, view: scene.view, interval: scene.interval,
        comparison_case_id: scene.view === "comparison" ? scene.comparison_case_id : null,
        show_percentages: scene.show_percentages,
        snapshot: structuredClone({ ...scene, stories: [] }),
      });
      event.target.reset();
      stories();
    });
  }

  function mountDataset(data, saved) {
    dataset = data;
    cases = new Map(dataset.cases.map(item => [item.id, item]));
    species = new Map(dataset.mechanism.species.map((item, index) => [item.id, { ...item, index }]));
    reactions = new Map(dataset.mechanism.reactions.map(item => [item.id, item]));
    scene = saved ? { ...defaultScene(), ...saved } : defaultScene();
    primary = comparison = currentReaction = selectedElementEdge = activeStoryId = layout = undefined;
    selectedElementSpecies = undefined;
    activeBridge = undefined;
    ropEvidence = false;
    setEvidenceOpen(false);
    flowPhase = 0;
    explicitPhase = visualPaused = false;
    byId("mechanism").replaceChildren("机理", element("strong", dataset.mechanism.name));
    byId("dataset-source").querySelector('[value="current"]').textContent = dataset.source.name;
    byId("source").textContent = dataset.source.name;
    fillSelectors();
  }

  async function start() {
    mountDataset(offline?.dataset ?? await (await request("api/dataset")).json(), offline?.scene);
    bindControls();
    await refresh();
  }

  window.RN_PRE_WORKBENCH = {
    setFrame, setCase, setStory, setPhase,
    whenReady: () => ready.then(() => pending),
    getScene: () => JSON.parse(JSON.stringify(scene)),
    getSvg: () => byId("reaction-graph"),
  };
  ready = start();
  ready.catch(error => {
    byId("workspace").setAttribute("aria-busy", "false");
    note(`无法载入数据：${error.message}`, true);
  });
})();
