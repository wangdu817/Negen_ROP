(() => {
  "use strict";

  const { renderGraph, renderElementGraph, updateFlowPhase, updateCascadePhase, svgElement, formatNumber, percent } = window.ReactionMap;
  const byId = id => document.getElementById(id);
  const offline = window.RN_PRE_OFFLINE;
  const defaultSelection = {
    start_species: null, end_species: null, focus_species: null,
    max_species: 12, max_edges: 24, threshold: 0, threshold_mode: "relative",
  };
  const settings = {
    "start-species": "start_species", "end-species": "end_species",
    "max-species": "max_species", "max-edges": "max_edges", "threshold-mode": "threshold_mode", threshold: "threshold",
  };
  const axisNames = { time: "时间轴", distance: "位置轴", parameter: "扫描轴", frame: "帧索引" };
  const viewNames = { relay: "物种转化", competition: "路口竞争", trace: "目标追溯", comparison: "工况对照" };
  const edgeDirections = { forward: "正向", reverse: "逆向", net_forward: "净正向", net_reverse: "净逆向" };
  const fileName = "reaction-map-scene.json";
  const CYCLE_DURATION_MS = 2000;
  const CASCADE_DURATION_MS = 6000;
  const motionPreference = window.matchMedia("(prefers-reduced-motion: reduce)");
  let dataset, cases, species, reactions, scene, activeStoryId;
  let sourceChoice = "current";
  let sweepGraphs = [];
  let stageLayers = [], stageAssignment, stageLayout, stageTransition, stageAnimation, stageCamera;
  let stageLayerSelection = 0;
  let primary, comparison, currentReaction, layout, timer, statusTimer;
  let selectedElementEdge;
  let selectedElementSpecies;
  let activeBridge;
  let currentCalculationYaml;
  let traceDepth = 4;
  let evidenceOpen = false;
  let ropEvidence = false;
  let flowPhase = 0;
  let cascadeOrigin;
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
      body: data instanceof File ? data : JSON.stringify(data),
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
      scale: { mode: "linear", maximum: null }, interval: null, bookmarks: [], stories: [],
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
      sweep_case_ids: [], view_mode: "2d", stage: {},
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
    appendOptions(byId("rop-focus"), choices, "未指定");
    const elements = new Set();
    for (const item of species.values()) {
      for (const [symbol, count] of Object.entries(item.composition)) {
        if (count > 0) elements.add(symbol);
      }
    }
    appendOptions(byId("selected-element"), [...elements].sort().map(symbol => [symbol, symbol]), "物种 ROP");
    syncFuelSelector();
  }

  function syncPathSelectors(graph, filtered) {
    const selectedElement = scene.selected_element;
    const eligible = [...species.values()].filter(item => !selectedElement || item.composition[selectedElement] > 0);
    const hasCurrentFilters = filtered?.element === selectedElement && filtered != null;
    const visible = hasCurrentFilters ? filtered.visible_species : [...(graph?.nodes ?? [])]
      .sort((left, right) => (right.total_in + right.total_out) - (left.total_in + left.total_out))
      .map(item => item.id);
    const others = hasCurrentFilters ? filtered.other_element_species : eligible.filter(item => !visible.includes(item.id)).map(item => item.id);
    for (const [id, key] of [["start-species", "start_species"], ["end-species", "end_species"], ["pinned-species", "pinned_species"]]) {
      const field = byId(id);
      const selection = key === "pinned_species" ? scene.selection[key] ?? [] : [scene.selection[key]];
      if (!selectedElement) {
        appendOptions(field, eligible.map(item => [item.id, item.name]), field.multiple ? undefined : "未指定");
      } else {
        const currentGroup = element("optgroup", undefined, { attrs: { label: "当前图中物种（按通量降序）" } });
        const otherGroup = element("optgroup", undefined, { attrs: { label: `机理中其他含 ${selectedElement} 物种` } });
        for (const [group, entries] of [[currentGroup, visible], [otherGroup, others]]) {
          appendOptions(group, entries.flatMap(value => species.has(value) ? [[value, species.get(value).name]] : []));
        }
        field.replaceChildren(...(field.multiple ? [] : [element("option", "未指定", { attrs: { value: "" } })]), currentGroup, otherGroup);
      }
      for (const option of field.options) option.selected = selection.includes(option.value);
      if (!field.multiple && field.selectedIndex === -1) field.value = "";
    }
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
    document.documentElement.dataset.theme = scene.theme;
    for (const [id, key] of Object.entries(settings)) {
      const value = scene.selection[key];
      byId(id).value = key === "threshold" && scene.selection.threshold_mode === "relative" ? value * 100 : value ?? "";
    }
    byId("threshold-label").textContent = scene.selection.threshold_mode === "relative" ? "最小显示占比（%）" : "最小显示通量";
    byId("threshold").max = scene.selection.threshold_mode === "relative" ? 100 : "";
    byId("accounting").value = scene.accounting;
    byId("candidate-mode").value = scene.candidate_mode;
    byId("percentages").checked = scene.show_percentages;
    byId("scale").value = scene.scale.mode;
    byId("scale-maximum").value = scene.scale.maximum ?? "";
    byId("theme").value = scene.theme;
    byId("background").value = scene.background ?? (scene.theme === "light" ? "paper" : "flame");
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
      const inputs = [...Object.keys(settings), "pinned-species", "dataset-source", "analysis-mode", "selected-element", "accounting", "candidate-mode", "interval-start", "interval-end",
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

  function stageSettings() {
    return { depth_mode: "branch", yaw: -22, pitch: 18, sway: false, ...scene.stage };
  }

  function stageElements() {
    return [...new Set([...species.values()].flatMap(node => Object.keys(node.composition ?? {})))]
      .filter(atom => atom !== scene.selected_element).sort();
  }

  function otherStageElement() {
    const atoms = stageElements();
    const saved = stageSettings().second_element;
    if (atoms.includes(saved)) return saved;
    return atoms.includes("N") ? "N" : atoms[0];
  }

  async function stageResults(entries, stage) {
    const layers = entries.map(([id, result]) => ({ graph: elementGraph(result), condition: result.condition_banner, id }))
      .filter(layer => layer.graph);
    if (stage.depth_mode !== "element" || !layers.length) return layers;
    const atom = otherStageElement();
    if (!atom) return layers;
    const id = scene.case_id, frame = scene.frame_index;
    try {
      const result = offline
        ? offline.storyStageElements?.[activeStoryId]?.[atom]?.[id]?.[frame] ?? offline.stageElements?.[atom]?.[id]?.[frame]
        : await (await request("api/frame", { scene: { ...scene, selected_element: atom }, case_id: id, frame })).json();
      const graph = elementGraph(result);
      return graph ? [layers[0], { graph, condition: result.condition_banner, id }] : layers;
    } catch (error) {
      note(error.message, true);
      return layers;
    }
  }

  function syncStageControls() {
    const enabled = !!scene.selected_element;
    const active = enabled && scene.view_mode === "stage3d";
    const settings = stageSettings();
    byId("view-mode").disabled = !enabled;
    byId("view-mode").value = active ? "stage3d" : "2d";
    byId("stage-controls").hidden = !active;
    byId("stage-depth").value = settings.depth_mode;
    byId("stage-sway").checked = settings.sway;
    byId("stage-element-field").hidden = settings.depth_mode !== "element";
    const select = byId("stage-element");
    const atoms = stageElements();
    const values = offline ? atoms.filter(atom => atom === otherStageElement()
      || !!offline.stageElements?.[atom] || !!offline.storyStageElements?.[activeStoryId]?.[atom]) : atoms;
    select.replaceChildren(...values.map(atom => element("option", atom, { attrs: { value: atom } })));
    select.value = otherStageElement() ?? "";
  }

  function setCamera(yaw, pitch, { save = false } = {}) {
    if (!Number.isFinite(yaw) || !Number.isFinite(pitch)) throw new TypeError("机位角度无效。");
    const camera = { yaw: Math.max(-45, Math.min(45, yaw)), pitch: Math.max(0, Math.min(40, pitch)) };
    if (save) {
      scene.stage = { ...stageSettings(), ...camera };
      stageCamera = undefined;
    } else stageCamera = camera;
    paint();
  }

  function expandStage(root) {
    const settings = stageSettings();
    const graph = stageLayers[0]?.graph;
    if (!graph || (settings.expanded_species !== root && graph.edges.filter(edge => edge.src === root).length < 2)) return;
    const previous = settings.expanded_species;
    const expanded = previous === root ? null : root;
    const before = previous ? window.RNStage3D.branchMembers(graph, previous) : null;
    const after = expanded ? window.RNStage3D.branchMembers(graph, expanded) : null;
    scene.stage = { ...settings, expanded_species: expanded };
    cancelAnimationFrame(stageAnimation);
    stageAnimation = undefined;
    if (motionPreference.matches) {
      stageTransition = undefined;
      paint();
      return;
    }
    let start;
    const animate = now => {
      start ??= now;
      const t = Math.min(1, (now - start) / 600);
      stageTransition = { before, after, progress: t * t * (3 - 2 * t) };
      if (t >= 1) stageTransition = undefined;
      paint();
      if (t < 1) stageAnimation = requestAnimationFrame(animate);
    };
    stageAnimation = requestAnimationFrame(animate);
  }

  function renderStageOrPlane(svg, graph, options, comparisonOptions) {
    delete svg.dataset.stage3d;
    delete svg.dataset.stageFlat;
    delete svg.dataset.stageMetrics;
    delete svg.dataset.stageRenderMs;
    const saved = stageSettings();
    const stage = { ...saved, ...stageCamera };
    const active = scene.view_mode === "stage3d" && window.RNStage3D && stageLayers.length;
    const front = stage.depth_mode === "branch" && stage.yaw === 0 && stage.pitch === 0;
    if (!active || front) {
      return renderElementGraph(svg, graph, active ? { ...options, onMove: null } : options, comparisonOptions);
    }
    const layers = stage.depth_mode === "branch" ? stageLayers.slice(0, 1) : stageLayers;
    const { branchMembers, render } = window.RNStage3D;
    let expansion;
    if (stage.depth_mode === "branch") {
      const selected = saved.expanded_species ? branchMembers(graph, saved.expanded_species) : null;
      const weight = (group, id) => group ? Number(group.has(id)) : 0;
      if (stageTransition) {
        const { before, after, progress } = stageTransition;
        expansion = { weight: id => (1 - progress) * weight(before, id) + progress * weight(after, id) };
      } else if (selected) expansion = { weight: id => weight(selected, id) };
    }
    const rendered = render(svg, layers, {
      ...options, stage, expansion, layout: stageLayout, assignment: stageAssignment,
      scaleGraphs: stage.depth_mode === "branch" ? options.graphs : undefined,
      onSpeciesSelect: (id, index) => {
        stageLayerSelection = index;
        options.onSpeciesSelect?.(id);
        if (stage.depth_mode === "branch") expandStage(id);
      },
      onEdgeSelect: (key, index) => {
        stageLayerSelection = index;
        options.onEdgeSelect?.(key);
      },
    });
    stageLayout = rendered.layout;
    stageAssignment = rendered.assignment;
    return rendered;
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
      .then(async entries => {
        if (serial !== nextRender) return;
        const results = new Map(entries);
        const main = results.get(caseId);
        const ordered = [...new Set([caseId, ...sweep, comparisonId].filter(Boolean))]
          .filter(id => results.has(id) && (id === caseId || sweep.includes(id) || view === "comparison"))
          .map(id => [id, results.get(id)]);
        const layers = scene.view_mode === "stage3d" ? await stageResults(ordered, stageSettings()) : [];
        if (serial !== nextRender) return;
        stageLayers = layers;
        stageLayout = stageAssignment = undefined;
        stageLayerSelection = 0;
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
    syncStageControls();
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
      ropEvidence = false;
      if (elementFlux && scene.view !== "competition") {
        paint();
        return;
      }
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
      const elementOptions = {
        ...renderOptions, phase: flowPhase, cascade: cascadeEnabled(), representative: result.representative, conditionBanner: result.condition_banner,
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
      };
      const comparisonOptions = compareFlux ? { graph: compareFlux, caseData: comparison.caseData,
        representative: comparison.result.representative, conditionBanner: comparison.result.condition_banner } : undefined;
      rendered = renderStageOrPlane(graph, elementFlux, elementOptions, comparisonOptions);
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
    syncPathSelectors(elementFlux, result.filtered_species);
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
    const distinctNotices = [...new Set(notices)];
    const methodNotes = distinctNotices.filter(value => value.startsWith("物种对的双向通量相抵"));
    byId("audit-diagnostics").replaceChildren(...methodNotes.map(value => element("p", value)));
    const warnings = distinctNotices.filter(value => !methodNotes.includes(value));
    const diagnostics = byId("diagnostics");
    diagnostics.replaceChildren(...warnings.map(value => element("p", value)));
    diagnostics.hidden = !warnings.length;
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

  function competitionColumn(summary, direction, prefix = "competition") {
    const incoming = direction === "incoming";
    const rows = summary[direction];
    const total = summary[direction + "_total"];
    const hidden = incoming ? summary.hidden_in : summary.hidden_out;
    const label = incoming ? "流入来源（生成）" : "流出去向（消耗）";
    const column = element("section", undefined, {
      className: `competition-column ${incoming ? "produce" : "consume"}`,
      attrs: { id: `${prefix}-${direction}` },
    });
    const amount = value => `${formatNumber(value, 6)} ${summary.unit}`;
    const heading = element("header");
    heading.append(element("h3", label), element("p", `筛前总通量 ${amount(total)}`));
    column.append(heading);
    const list = element("div", undefined, { className: "competition-branches" });
    for (const row of rows) {
      const key = `${row.src}->${row.dst}`;
      const button = element("button", undefined, {
        className: "competition-branch",
        attrs: { type: "button", "data-branch-id": key, title: `${row.src} → ${row.dst} · ${amount(row.value)} · ${percent(row.share)}` },
      });
      const track = element("i", undefined, { className: "branch-track", attrs: { "aria-hidden": "true" } });
      const bar = element("i");
      bar.style.width = `${Math.min(100, Math.max(0, row.share * 100))}%`;
      track.append(bar);
      const value = amount(row.value) + (scene.show_percentages && row.share != null ? ` · ${percent(row.share)}` : "");
      button.append(element("strong", row.neighbor), element("span", value, { className: "branch-value" }), track);
      button.addEventListener("click", () => {
        if (offline) {
          selectedElementEdge = key;
          selectedElementSpecies = undefined;
          paint();
        } else {
          openCompetitionBranch(key);
        }
      });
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
    const flux = elementGraph(primary.result);
    const field = element("select", undefined, { attrs: { id: "competition-node" } });
    appendOptions(field, visibleChoices(flux), "未指定");
    field.value = scene.selection.focus_species ?? "";
    field.disabled = !!offline;
    field.addEventListener("change", () => {
      scene.selection.focus_species = field.value || null;
      selectedElementSpecies = scene.selection.focus_species;
      selectedElementEdge = undefined;
      refresh();
    });
    const label = element("label", "当前分析节点", { className: "analysis-node-label" });
    label.append(field);
    if (!summary || summary.incoming_total === null) {
      panel.replaceChildren(label, element("p", "请选择图中的物种。"));
      return;
    }
    const columns = element("div", undefined, { className: "competition-columns" });
    columns.append(competitionColumn(summary, "incoming"), competitionColumn(summary, "outgoing"));
    panel.replaceChildren(label, columns);
  }

  function visibleChoices(graph) {
    return graph.nodes.filter(item => species.get(item.id)?.composition[graph.element] > 0)
      .map(item => [item.id, item.label]);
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
      const targetLabel = element("label", "追溯目标物种");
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
    appendOptions(target, visibleChoices(flux), "未指定");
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
    heading.append(element("span", item.equation), element("small", `#${item.original_number}`));
    row.append(heading, element("div", detail, { className: `reaction-basis ${className}` }));
    return row;
  }

  function paintUnallocated(graph) {
    const unallocated = graph.total_element_flux ? graph.unallocated_flux / graph.total_element_flux : 0;
    byId("unallocated-context").textContent = `唯一分配覆盖率 ${percent(graph.allocation_coverage)} · 未唯一分配占比 ${percent(unallocated)}`;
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
          ["筛前总出通量分母", value(source?.total_out), "edge-outflow"],
          ["占筛前总出通量", percent(edge.share_of_src_out)],
        ]),
      );
      const members = element("ol", undefined, { className: "reaction-list", attrs: { id: "edge-reactions" } });
      const audits = element("ol", undefined, { className: "reaction-list" });
      const ordered = [...edge.reactions].sort((a, b) => b.flux - a.flux || a.original_number - b.original_number);
      for (const item of ordered) {
        const basis = { unique: "严格", group_match: "组成匹配估算", proportional: "比例分配估算" }[item.basis];
        const companion = item.companion_species?.length ? ` · 伴随 ${item.companion_species.join("、")}` : "";
        const share = edge.value > 0 ? item.flux / edge.value : 0;
        const row = buildReactionRow(item, `${value(item.flux)} · 占该流带 ${(share * 100).toFixed(1)}%${companion}`);
        const track = element("div", undefined, { className: "reaction-flux-track", attrs: { "aria-hidden": "true" } });
        const bar = element("i", undefined, { className: "reaction-flux-bar", attrs: { "data-flux": item.flux, "data-edge-value": edge.value } });
        bar.style.width = `${Math.max(0, Math.min(100, share * 100))}%`;
        track.append(bar);
        row.insertBefore(track, row.lastElementChild);
        members.append(row);
        audits.append(buildReactionRow(item, `${basis} · ${edgeDirections[item.direction]}`, item.basis === "unique" ? "" : "estimated"));
      }
      byId("edge-audit").append(evidenceQuantities([
        ["唯一确定", value(edge.strict_value)], ["估算分配", value(edge.estimated_value)],
      ]), audits);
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
      const branch = (incoming, total) => graph.edges
        .filter(item => (incoming ? item.dst : item.src) === focus.id)
        .map(item => ({ ...item, neighbor: incoming ? item.src : item.dst, share: total > 0 ? item.value / total : null }))
        .sort((left, right) => right.value - left.value || left.neighbor.localeCompare(right.neighbor));
      const incoming = branch(true, focus.total_in);
      const outgoing = branch(false, focus.total_out);
      const hidden = (rows, total) => Math.max(0, total - rows.reduce((sum, item) => sum + item.value, 0));
      const summary = {
        unit: graph.unit, incoming, outgoing, incoming_total: focus.total_in, outgoing_total: focus.total_out,
        hidden_in: hidden(incoming, focus.total_in), hidden_out: hidden(outgoing, focus.total_out),
      };
      const columns = element("div", undefined, { className: "node-evidence-columns" });
      columns.append(competitionColumn(summary, "incoming", "evidence"), competitionColumn(summary, "outgoing", "evidence"));
      inspector.append(element("h3", focus.label, { className: "edge-title" }), columns);
      return;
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
    const flux = scene.view_mode === "stage3d" && stageLayers[stageLayerSelection]?.graph || elementGraph(result);
    const showRop = !!flux && ropEvidence;
    byId("evidence-tools").hidden = !flux && !!offline;
    byId("toggle-rop").hidden = !flux;
    byId("toggle-rop").setAttribute("aria-pressed", showRop);
    byId("toggle-rop").textContent = showRop ? "返回元素通量证据" : "查看自由基/物种 ROP 详情";
    byId("rop-focus-field").hidden = (!!flux && !showRop) || !!offline;
    byId("evidence-unallocated").hidden = !flux;
    byId("edge-audit").replaceChildren();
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
      inspector.append(element("p", "点击物种可查看生成与消耗贡献。", { className: "empty" }));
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
    if (["fuel_mole", "fuel_mass"].includes(parameter.basis) && parameter.unit === "1") return formatNumber(parameter.value * 100, 6) + "%";
    return formatNumber(parameter.value, 6) + (parameter.unit === "1" ? "" : " " + parameter.unit);
  }

  function paintSweepTrack(caseData) {
    const group = scene.sweep_case_ids;
    const current = group.indexOf(caseData.id);
    byId("axis-name").textContent = "工况扫描（参数切换，非时间演化）";
    byId("coordinate").textContent = sweepLabel(caseData);
    const basis = caseData.conditions?.[dataset.sweep_parameter]?.basis;
    const basisLabel = { fuel_mole: " · 燃料摩尔基准", fuel_mass: " · 燃料质量基准" }[basis] ?? "";
    byId("frame-count").textContent = `扫描点 ${current + 1} / ${group.length}${basisLabel}`;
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

  function cascadeAvailable() {
    return !!elementGraph(primary?.result) && scene.analysis_mode === "representative" && scene.view !== "comparison"
      && scene.view_mode !== "stage3d";
  }

  function cascadeEnabled() {
    return cascadeAvailable() && scene.playback_mode === "cascade";
  }

  function cascadeLayers() {
    return Number(byId("reaction-graph").querySelector("[data-cascade-badge]")?.dataset.cascadeLayers) || 1;
  }

  function setPlaybackMode(mode) {
    if (!["flow", "cascade"].includes(mode)) throw new TypeError("未知播放方式。");
    if (mode === "cascade" && !cascadeAvailable()) return;
    scene.playback_mode = mode;
    flowPhase = 0;
    cascadeOrigin = undefined;
    explicitPhase = false;
    visualPaused = mode === "cascade";
    paint();
  }

  function setStepLayer(layerIndex) {
    if (!cascadeEnabled()) return;
    const layers = cascadeLayers();
    const step = .75 / layers;
    const index = Math.max(0, Math.min(layers - 1, layerIndex));
    visualPaused = true;
    return setPhase(layerIndex === null ? .95 : (index + .36) * step);
  }

  function stepCascade(delta) {
    const layer = Math.min(cascadeLayers() - 1, Math.floor(flowPhase / (.75 / cascadeLayers())));
    return setStepLayer(layer + delta);
  }

  function canAnimateFlow() {
    return byId("reaction-graph").getAttribute("data-graph") === "element"
      && !explicitPhase && !visualPaused && (cascadeEnabled() || !motionPreference.matches);
  }

  function writeFlowPhase(value) {
    flowPhase = ((value % 1) + 1) % 1;
    const graph = byId("reaction-graph");
    if (cascadeEnabled()) updateCascadePhase(graph, flowPhase, cascadeLayers());
    updateFlowPhase(graph, cascadeEnabled() ? (flowPhase * 3) % 1 : flowPhase);
  }

  function animateFlow(now) {
    visualTick = undefined;
    if (canAnimateFlow()) {
      if (cascadeEnabled()) {
        cascadeOrigin ??= now - flowPhase * CASCADE_DURATION_MS;
        writeFlowPhase(((now - cascadeOrigin) % CASCADE_DURATION_MS) / CASCADE_DURATION_MS);
      } else writeFlowPhase((now % CYCLE_DURATION_MS) / CYCLE_DURATION_MS);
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
      byId("play").disabled = cascadeEnabled() ? !hasFlow : motionPreference.matches || !hasFlow;
      updatePlayButton(animating && hasFlow, true);
    }
    byId("playback-mode-field").hidden = !cascadeAvailable();
    byId("playback-mode").value = cascadeEnabled() ? "cascade" : "flow";
    byId("cascade-controls").hidden = !cascadeEnabled();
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
    if (cascadeEnabled()) {
      visualPaused = canAnimateFlow();
      explicitPhase = false;
      cascadeOrigin = undefined;
      syncVisualClock();
      return;
    }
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
    flowPhase = 0;
    cascadeOrigin = undefined;
    visualPaused = scene.playback_mode === "cascade";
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

  function compositionInput(id) {
    const composition = Object.create(null);
    for (const part of byId(id).value.split(",")) {
      const separator = part.lastIndexOf(":");
      const name = part.slice(0, separator).trim();
      const amount = part.slice(separator + 1).trim();
      if (separator < 1 || !name || !amount || !Number.isFinite(Number(amount)) || Object.hasOwn(composition, name)) {
        throw new Error("组成请使用互不重复的「物种:数量」，各项用逗号分隔。");
      }
      composition[name] = Number(amount);
    }
    return composition;
  }

  async function calculationPayload() {
    const field = id => byId(id).value;
    const number = id => {
      const entered = field(id).trim();
      if (!entered || !Number.isFinite(Number(entered))) throw new Error("请填写全部必填数值。");
      return Number(entered);
    };
    const mode = field("calc-mixture-mode");
    const mixture = mode === "direct"
      ? { mode, direct_composition: compositionInput("calc-direct") }
      : { mode, fuel: compositionInput("calc-fuel"), oxidizer: compositionInput("calc-oxidizer"),
          equivalence_ratio: number("calc-phi"), fuel_basis: field("calc-basis") };
    const parameter = field("calc-sweep");
    const sweep = { parameter };
    if (parameter !== "none") {
      const values = field("calc-values").trim().split(/[,\s]+/).filter(Boolean).map(Number);
      if (!values.length || !values.every(Number.isFinite)) throw new Error("请输入用逗号分隔的有效扫描点。");
      sweep.values = values;
      if (parameter === "second_fuel_fraction") sweep.second_fuel_species = field("calc-second-fuel").trim();
    }
    const payload = { spec: { mechanism: field("calc-mechanism").trim(), reactor: field("calc-reactor"), mixture, sweep,
      temperature_k: number("calc-temperature"), pressure_pa: number("calc-pressure"),
      residence_time_s: number("calc-residence"), volume_m3: number("calc-volume") } };
    const mechanism = byId("calc-mechanism-file").files[0];
    if (mechanism) {
      payload.uploaded_mechanism = { name: mechanism.name, content: await mechanism.text() };
      const thermo = byId("calc-thermo").files[0];
      if (thermo && !/\.ya?ml$/i.test(mechanism.name)) {
        payload.uploaded_mechanism.thermo = { name: thermo.name, content: await thermo.text() };
      }
    }
    return payload;
  }

  function setCalculationError(message) {
    const warning = byId("calc-error");
    warning.hidden = !message;
    warning.textContent = message;
  }

  function drawCalculationStatus(data) {
    const list = byId("calculation-cases");
    const entries = data.case_statuses ?? [];
    list.hidden = !entries.length;
    list.replaceChildren(...entries.map(entry => element("li", entry.converged
      ? `${entry.label} · 已收敛` : `${entry.label} · 未收敛 · ${entry.error}`,
    { className: entry.converged ? "" : "calculation-failed" })));
  }

  function bindCalculation() {
    const dialog = byId("calculation-dialog");
    const form = byId("calculation-form");
    const open = byId("open-calculation");
    const saveResult = byId("save-calculation-json");
    open.hidden = saveResult.hidden = !!offline;
    if (offline) return;
    let revision = 0;
    let debounce;
    const previewCall = async () => (await request("api/cantera/preview", await calculationPayload())).json();
    function previewSoon() {
      const direct = byId("calc-mixture-mode").value === "direct";
      for (const id of ["calc-fuel", "calc-oxidizer", "calc-basis", "calc-phi"]) byId(`${id}-field`).hidden = direct;
      byId("calc-direct-field").hidden = !direct;
      const sweep = byId("calc-sweep").value;
      byId("calc-values-field").hidden = sweep === "none";
      byId("calc-second-fuel-field").hidden = sweep !== "second_fuel_fraction";
      const uploaded = byId("calc-mechanism-file").files[0];
      byId("calc-thermo-field").hidden = !uploaded || /\.ya?ml$/i.test(uploaded.name);
      clearTimeout(debounce);
      const serial = ++revision;
      debounce = setTimeout(async () => {
        try {
          const result = await previewCall();
          if (serial !== revision || !dialog.open) return;
          byId("calc-preview").replaceChildren(element("p", result.inlet_summary), element("p", Object.entries(result.inlet_mole_fractions)
            .map(([name, value]) => `${name} ${percent(value)}`).join(" · ")));
          setCalculationError("");
        } catch (error) {
          if (serial === revision && dialog.open) {
            byId("calc-preview").replaceChildren();
            setCalculationError(error.message);
          }
        }
      }, 220);
    }
    open.addEventListener("click", () => { dialog.showModal(); previewSoon(); });
    byId("close-calculation").addEventListener("click", () => dialog.close());
    form.addEventListener("input", previewSoon);
    form.addEventListener("change", previewSoon);
    form.addEventListener("submit", async event => {
      event.preventDefault();
      clearTimeout(debounce);
      revision++;
      const submit = event.submitter;
      submit.disabled = true;
      setCalculationError("");
      note("Cantera 正在求解。", true);
      try {
        const result = await (await request("api/cantera/solve", await calculationPayload())).json();
        stop();
        sourceChoice = "current";
        mountDataset({ ...result.dataset, case_statuses: result.case_statuses, calculation_yaml: result.calculation_yaml }, result.default_scene);
        await refresh();
        dialog.close();
        const failures = result.case_statuses.filter(item => !item.converged).length;
        note(failures ? `已载入收敛工况。另有 ${failures} 个工况未收敛。` : "Cantera 工况已载入。");
      } catch (error) {
        note("");
        setCalculationError(error.message);
      } finally { submit.disabled = false; }
    });
    const saveYaml = content => download(new Blob([content], { type: "application/yaml;charset=utf-8" }), "cases.yaml");
    byId("save-calculation-yaml").addEventListener("click", async () => {
      try { saveYaml((await previewCall()).calculation_yaml); }
      catch (error) { setCalculationError(error.message); }
    });
    byId("save-current-calculation-yaml").addEventListener("click", () => {
      if (currentCalculationYaml) saveYaml(currentCalculationYaml);
    });
    saveResult.addEventListener("click", async () => {
      try {
        const response = await request("api/export/dataset", { dataset_fingerprint: dataset.fingerprint });
        download(await response.blob(), "reaction-map-dataset.json");
      } catch (error) { note(error.message, true); }
    });
  }

  async function exportScene(button) {
    const format = button.dataset.export;
    button.disabled = true;
    byId("export-menu").open = false;
    note(`正在生成 ${format.toUpperCase()}。`, true);
    try {
      const path = format === "html" ? "api/export/html" : "api/export/media";
      const payload = { scene, format };
      if (format === "gif" && cascadeEnabled()) payload.duration_s = 6;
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
    byId("view-mode").addEventListener("change", event => {
      scene.view_mode = event.target.value;
      stageCamera = undefined;
      refresh();
    });
    byId("stage-depth").addEventListener("change", event => {
      const mode = event.target.value;
      scene.stage = { ...stageSettings(), depth_mode: mode, yaw: mode === "branch" ? -22 : -40, pitch: mode === "branch" ? 18 : 12 };
      stageCamera = undefined;
      refresh();
    });
    byId("stage-element").addEventListener("change", event => {
      scene.stage = { ...stageSettings(), second_element: event.target.value };
      refresh();
    });
    byId("stage-sway").addEventListener("change", event => {
      scene.stage = { ...stageSettings(), sway: event.target.checked };
    });
    for (const button of document.querySelectorAll("[data-stage-camera]")) {
      const [yaw, pitch] = button.dataset.stageCamera.split(",").map(Number);
      button.addEventListener("click", () => setCamera(yaw, pitch, { save: true }));
    }
    const surface = byId("reaction-graph");
    let drag, suppressClick = false;
    surface.addEventListener("pointerdown", event => {
      if (scene.view_mode !== "stage3d" || !elementGraph(primary?.result) || event.button !== 0) return;
      suppressClick = false;
      drag = { id: event.pointerId, x: event.clientX, y: event.clientY, ...stageSettings() };
    });
    surface.addEventListener("pointermove", event => {
      if (drag?.id !== event.pointerId) return;
      const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
      if (!suppressClick && Math.hypot(dx, dy) < 5) return;
      suppressClick = true;
      surface.setPointerCapture(event.pointerId);
      setCamera(drag.yaw + .20 * dx, drag.pitch + .16 * dy, { save: true });
    });
    const endDrag = () => { drag = undefined; };
    surface.addEventListener("pointerup", endDrag);
    surface.addEventListener("pointercancel", () => { endDrag(); suppressClick = false; });
    surface.addEventListener("click", event => {
      if (!suppressClick) return;
      suppressClick = false;
      event.stopPropagation();
    }, true);
    surface.addEventListener("dblclick", () => {
      if (scene.view_mode !== "stage3d") return;
      const original = stageSettings().depth_mode === "branch";
      setCamera(original ? -22 : -40, original ? 18 : 12, { save: true });
    });
    byId("playback-mode").addEventListener("change", event => setPlaybackMode(event.target.value));
    byId("cascade-first").addEventListener("click", () => setStepLayer(0));
    byId("cascade-prev").addEventListener("click", () => stepCascade(-1));
    byId("cascade-next").addEventListener("click", () => stepCascade(1));
    byId("cascade-all").addEventListener("click", () => setStepLayer(null));
    document.addEventListener("keydown", event => {
      if (!cascadeEnabled() || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey
        || event.target.closest("input, select, textarea, [contenteditable], dialog[open]")) return;
      if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        event.preventDefault();
        stepCascade(event.key === "ArrowLeft" ? -1 : 1);
      } else if (event.code === "Space" && !event.target.closest('#reaction-graph [role="button"]')) {
        event.preventDefault();
        play();
      }
    });
    bindCalculation();
    byId("evidence-toggle").addEventListener("click", () => setEvidenceOpen(!evidenceOpen));
    byId("toggle-rop").addEventListener("click", () => {
      ropEvidence = !ropEvidence;
      currentReaction = undefined;
      if (ropEvidence && selectedElementSpecies && !offline && scene.selection.focus_species !== selectedElementSpecies) {
        scene.selection.focus_species = selectedElementSpecies;
        refresh();
        return;
      }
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
        // Preserve the original JSON numbers used to calculate the dataset fingerprint.
        await openDataset("api/import/json", file, "current");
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
    byId("pinned-species").addEventListener("change", event => {
      scene.selection.pinned_species = [...event.target.selectedOptions].map(option => option.value);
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
    byId("theme").addEventListener("change", event => {
      scene.theme = event.target.value;
      scene.background = scene.theme === "light" ? "paper" : "flame";
      syncControls();
      paint();
    });
    byId("background").addEventListener("change", event => {
      scene.background = event.target.value;
      paint();
    });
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
    stageCamera = stageTransition = undefined;
    cancelAnimationFrame(stageAnimation);
    primary = comparison = currentReaction = selectedElementEdge = activeStoryId = layout = undefined;
    selectedElementSpecies = undefined;
    activeBridge = undefined;
    ropEvidence = false;
    setEvidenceOpen(false);
    flowPhase = 0;
    cascadeOrigin = undefined;
    explicitPhase = false;
    visualPaused = scene.playback_mode === "cascade";
    byId("mechanism").replaceChildren("机理", element("strong", dataset.mechanism.name));
    byId("dataset-source").querySelector('[value="current"]').textContent = dataset.source.name;
    byId("source").textContent = dataset.source.name;
    currentCalculationYaml = data.calculation_yaml;
    byId("save-current-calculation-yaml").hidden = !!offline || !currentCalculationYaml;
    drawCalculationStatus(data);
    fillSelectors();
  }

  async function start() {
    mountDataset(offline?.dataset ?? await (await request("api/dataset")).json(), offline?.scene);
    bindControls();
    await refresh();
  }

  window.RN_PRE_WORKBENCH = {
    setFrame, setCase, setStory, setPhase, setPlaybackMode, setStepLayer, setCamera,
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
