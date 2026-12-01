(() => {
  "use strict";

  const { renderGraph, svgElement, formatNumber, percent } = window.ReactionMap;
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
  const viewNames = { relay: "全程接力", competition: "路口竞争", trace: "目标追溯", comparison: "工况对照" };
  const fileName = "reaction-map-scene.json";
  let dataset, cases, species, reactions, scene, activeStoryId;
  let primary, comparison, currentReaction, layout, timer, statusTimer;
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
    const caseData = dataset.cases[0];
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
    };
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
    appendOptions(byId("case"), [...cases.values()].map(item => [item.id, item.label]));
    const choices = [...species.values()].map(item => [item.id, item.name]);
    for (const id of ["start-species", "end-species", "focus-species"]) {
      appendOptions(byId(id), choices, "未指定");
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
    byId("case").value = scene.case_id;
    byId("case").disabled = !!offline;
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
    for (const tab of document.querySelectorAll("[data-view]")) {
      tab.setAttribute("aria-pressed", tab.dataset.view === scene.view);
      tab.disabled = !!offline || (tab.dataset.view === "comparison" && cases.size < 2);
    }
    const isComparison = scene.view === "comparison" && scene.comparison_case_id !== null;
    byId("compare-fields").hidden = !isComparison;
    if (isComparison) {
      const other = cases.get(scene.comparison_case_id);
      appendOptions(byId("comparison-case"), [...cases.values()].filter(item => item.id !== scene.case_id)
        .map(item => [item.id, item.label]));
      byId("comparison-case").value = other.id;
      byId("comparison-frame").max = other.axis.values.length;
      byId("comparison-frame").value = (scene.comparison_frame_index ?? 0) + 1;
    }
    if (offline) {
      const inputs = [...Object.keys(settings), "accounting", "candidate-mode", "interval-start", "interval-end",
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
    pending = Promise.all([
      analysisFor(caseId, frame),
      view === "comparison" && comparisonId ? analysisFor(comparisonId, comparisonFrame ?? 0) : null,
    ]).then(([main, other]) => {
      if (serial !== nextRender) return;
      primary = { result: main, caseData: { ...currentCase(), frame } };
      comparison = other ? { result: other, caseData: { ...cases.get(comparisonId), frame: comparisonFrame ?? 0 } } : null;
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
    const result = primary.result;
    const rendered = renderGraph(graph, result, {
      scene, layout, reactions, reactionId: currentReaction, caseData: primary.caseData,
      mechanismName: dataset.mechanism.name,
      onSpecies: offline ? null : id => {
        scene.selection.focus_species = id;
        currentReaction = undefined;
        refresh();
      },
      onReaction: id => {
        currentReaction = currentReaction === id ? undefined : id;
        paint();
      },
      onMove: offline ? null : (id, position) => {
        scene.layout = { ...scene.layout, [id]: { ...position, locked: true } };
        paint();
      },
    }, comparison);
    layout = rendered.layout;
    if (previousNodeId) {
      Array.from(graph.querySelectorAll("[data-node-id]"))
        .find(item => item.getAttribute("data-node-id") === previousNodeId)?.focus({ preventScroll: true });
    }
    byId("rate-unit").textContent = result.unit;
    byId("counts").textContent = `${rendered.graph.nodes.filter(item => item.type === "species").length} 个物种 · ${rendered.graph.edges.length} 条连线`;
    byId("graph-caption").textContent = result.accounting === "gross"
      ? "流带按正、逆反应方向拆分物种贡献。百分比分母为筛选前各侧总贡献。"
      : "流带显示物种与反应间的净贡献。百分比分母为筛选前各侧总贡献。";
    const reactionText = byId("selected-reaction");
    const selectedReaction = reactions.get(currentReaction);
    reactionText.hidden = !selectedReaction;
    reactionText.textContent = selectedReaction ? `原反应 #${selectedReaction.original_number} · ${selectedReaction.equation}` : "";
    const notices = [...result.diagnostics, ...(comparison?.result.diagnostics ?? [])];
    if (comparison && comparison.result.accounting !== result.accounting) {
      notices.push("两个工况当前使用不同的贡献口径，证据栏省略差值。");
    }
    const diagnostics = byId("diagnostics");
    diagnostics.replaceChildren(...[...new Set(notices)].map(value => element("p", value)));
    diagnostics.hidden = !notices.length;
    paintEvidence();
    paintTimeline();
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
    const bookmarks = byId("bookmarks");
    bookmarks.replaceChildren();
    for (const item of scene.bookmarks.filter(value => (value.case_id ?? scene.case_id) === scene.case_id)) {
      const button = element("button", formatNumber(item.position, 5) + " " + axis.unit, {
        attrs: { type: "button", title: item.title },
      });
      button.addEventListener("click", () => setFrame(nearestCoordinate(axis.values, item.position)));
      bookmarks.append(button);
    }
  }

  function stop() {
    if (timer) clearInterval(timer);
    timer = undefined;
    byId("play").setAttribute("aria-pressed", "false");
    byId("play").setAttribute("aria-label", "播放");
    byId("play").querySelector("path").setAttribute("d", "M6 3l10 7-10 7Z");
  }

  function play() {
    if (timer) return stop();
    const frames = desiredFrames(currentCase());
    if (frames.length < 2) return;
    if (scene.frame_index >= frames.at(-1)) setFrame(frames[0]);
    byId("play").setAttribute("aria-pressed", "true");
    byId("play").setAttribute("aria-label", "暂停");
    byId("play").querySelector("path").setAttribute("d", "M5 3h3v14H5zm7 0h3v14h-3z");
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
    activeStoryId = undefined;
    scene.case_id = caseId;
    scene.interval = null;
    scene.frame_index = frameFor(currentCase(), scene.selection.focus_species);
    currentReaction = undefined;
    layout = undefined;
    if (scene.view === "comparison") setComparison();
    else if (scene.comparison_case_id === caseId) {
      scene.comparison_case_id = null;
      scene.comparison_frame_index = null;
    }
    return refresh();
  }

  function setComparison() {
    const available = [...cases.values()].filter(value => value.id !== scene.case_id);
    if (!available.length) {
      scene.view = "relay";
      scene.comparison_case_id = null;
      scene.comparison_frame_index = null;
      return;
    }
    const chosen = available.find(value => value.id === scene.comparison_case_id) ?? available[0];
    scene.comparison_case_id = chosen.id;
    scene.comparison_frame_index = frameFor(chosen, scene.selection.focus_species);
  }

  function setStory(id) {
    const card = scene.stories.find(item => item.id === id);
    if (!card) return pending;
    stop();
    activeStoryId = id;
    scene.case_id = card.case_id;
    scene.interval = card.interval;
    scene.view = card.view;
    scene.show_percentages = card.show_percentages;
    scene.comparison_case_id = card.comparison_case_id;
    scene.comparison_frame_index = null;
    scene.frame_index = 0;
    if (scene.view === "comparison") setComparison();
    const indices = desiredFrames(currentCase());
    scene.frame_index = indices[0] ?? 0;
    currentReaction = undefined;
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

  function bindControls() {
    byId("case").addEventListener("change", event => setCase(event.target.value));
    byId("frame").addEventListener("input", event => { stop(); setFrame(Number(event.target.value)); });
    byId("play").addEventListener("click", play);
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
    byId("export-html").addEventListener("click", async event => {
      event.target.disabled = true;
      try {
        note("正在准备离线 HTML。", true);
        const response = await request("api/export/html", { scene });
        download(await response.blob(), "reaction-map.html");
        note("离线 HTML 已生成。");
      } catch (error) {
        note(error.message, true);
      } finally {
        event.target.disabled = false;
      }
    });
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
      });
      event.target.reset();
      stories();
    });
  }

  async function start() {
    dataset = offline?.dataset ?? await (await request("api/dataset")).json();
    cases = new Map(dataset.cases.map(item => [item.id, item]));
    species = new Map(dataset.mechanism.species.map((item, index) => [item.id, { ...item, index }]));
    reactions = new Map(dataset.mechanism.reactions.map(item => [item.id, item]));
    scene = offline?.scene ? { ...defaultScene(), ...offline.scene } : defaultScene();
    byId("mechanism").replaceChildren("机理", element("strong", dataset.mechanism.name));
    byId("source").textContent = dataset.source.name;
    fillSelectors();
    bindControls();
    await refresh();
  }

  window.RN_PRE_WORKBENCH = {
    setFrame, setCase, setStory,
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
