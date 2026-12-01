(() => {
  "use strict";

  const NS = "http://www.w3.org/2000/svg";
  const WIDTH = 980;
  const HEIGHT = 650;
  const colors = {
    dark: { background: "#0d1a28", grid: "#45596b", panel: "#112030", line: "#72869a", text: "#f0eee6", muted: "#a9bac9", produce: "#61d8c0", consume: "#f2bb72" },
    light: { background: "#f8fafc", grid: "#a0b4c6", panel: "#fff", line: "#637f98", text: "#182937", muted: "#40576b", produce: "#007262", consume: "#995208" },
  };

  function svgElement(tag, attrs = {}, content) {
    const element = document.createElementNS(NS, tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (value !== undefined && value !== null) element.setAttribute(key, value);
    }
    if (content !== undefined) element.textContent = content;
    return element;
  }

  function formatNumber(value, precision = 4) {
    if (value === null || value === undefined || !Number.isFinite(value)) return "—";
    if (value === 0) return "0";
    if (Math.abs(value) < .001 || Math.abs(value) >= 100000) return value.toExponential(precision - 1);
    return Number(value.toPrecision(precision)).toString();
  }

  function percent(share) {
    if (share === null || share === undefined || !Number.isFinite(share)) return "—";
    return (share * 100).toFixed(share > .001 || share === 0 ? 1 : 3) + "%";
  }

  function route(edges, start, end) {
    if (!start || !end || start === end) return [];
    const outgoing = new Map();
    for (const { source, target } of edges) {
      if (!outgoing.has(source)) outgoing.set(source, []);
      outgoing.get(source).push(target);
    }
    const parent = new Map([[start, null]]);
    const queue = [start];
    for (let i = 0; i < queue.length && !parent.has(end); i += 1) {
      for (const next of outgoing.get(queue[i]) || []) {
        if (!parent.has(next)) {
          parent.set(next, queue[i]);
          queue.push(next);
        }
      }
    }
    if (!parent.has(end)) return [];
    const path = [];
    for (let node = end; node !== null; node = parent.get(node)) path.unshift(node);
    return path;
  }

  function visibleGraph(result, scene) {
    const focus = scene.selection.focus_species;
    if (!focus || (scene.view !== "competition" && scene.view !== "trace")) return result;
    const species = new Set([focus]);
    const reactions = new Set();
    const steps = scene.view === "trace" ? 2 : 1;
    for (let step = 0; step < steps; step += 1) {
      for (const edge of result.edges) {
        if (species.has(edge.species_id)) reactions.add(edge.reaction_node);
      }
      for (const edge of result.edges) {
        if (reactions.has(edge.reaction_node)) species.add(edge.species_id);
      }
    }
    return {
      ...result,
      nodes: result.nodes.filter(node => species.has(node.id) || reactions.has(node.id)),
      edges: result.edges.filter(edge => reactions.has(edge.reaction_node)),
    };
  }

  function createNodePositions(results, scene) {
    const nodes = new Map(results.flatMap(result => result.nodes)
      .filter(node => node.type === "species").map(node => [node.id, node]));
    const { start_species: start, end_species: end, focus_species: focus } = scene.selection;
    const result = results[0];
    const path = route(result.edges, start, end).filter(id => nodes.has(id));
    const anchorIds = path.length > 1 ? path : [...new Set([start, focus, end])].filter(id => nodes.has(id));
    const positions = new Map();
    for (const [index, id] of anchorIds.entries()) {
      const x = anchorIds.length === 1 ? WIDTH / 2 : 105 + (WIDTH - 210) * index / (anchorIds.length - 1);
      positions.set(id, { x, y: 313 });
    }
    const extras = [...nodes.values()].filter(node => !positions.has(node.id));
    const rows = extras.length > 12 ? [99, 198, 434, 536] : [159, 464];
    for (const [index, node] of extras.entries()) {
      const row = index % rows.length;
      const count = Math.ceil((extras.length - row) / rows.length);
      const column = Math.floor(index / rows.length);
      positions.set(node.id, {
        x: count === 1 ? WIDTH / 2 + (row % 2 ? 100 : -100) : 105 + (WIDTH - 210) * column / (count - 1),
        y: rows[row] + ((column % 2) ? 14 : -14),
      });
    }
    return { species: positions, reactions: new Map() };
  }

  function addDynamicPositions(layout, result, scene) {
    const extra = result.nodes.filter(node => node.type === "species" && !layout.species.has(node.id));
    if (!extra.length) return;
    const next = createNodePositions([result], scene).species;
    for (const node of extra) layout.species.set(node.id, next.get(node.id));
  }

  function nodeSize(label) {
    return { width: Math.max(60, Math.min(205, 15 * [...label].length + 25)), height: 36 };
  }

  function reactionPosition(node, graph, positions, layout, scene, reserved) {
    const neighbors = graph.edges.filter(edge => edge.reaction_node === node.id && positions.has(edge.species_id));
    if (layout.reactions.has(node.id) && !neighbors.some(edge => scene.layout[edge.species_id]?.locked)) {
      return layout.reactions.get(node.id);
    }
    const points = neighbors.map(edge => positions.get(edge.species_id));
    const total = points.reduce((centroid, point) => [centroid[0] + point.x, centroid[1] + point.y], [0, 0]);
    const sign = node.original_number % 2 ? -1 : 1;
    let x = points.length ? total[0] / points.length : WIDTH / 2;
    let y = points.length ? total[1] / points.length : HEIGHT / 2;
    if (points.length === 1) x += neighbors[0].direction === "consume" ? 62 : -62;
    y += sign * (20 + node.original_number % 4 * 9);
    x = Math.max(32, Math.min(WIDTH - 32, x));
    y = Math.max(58, Math.min(HEIGHT - 72, y));
    for (let step = 0; step < 12 && reserved.some(point => Math.abs(x - point.x) < (point.width || 40) / 2 + 15 && Math.abs(y - point.y) < 29); step += 1) {
      y += sign * 32;
      if (y > HEIGHT - 65 || y < 55) {
        x += 39;
        y = HEIGHT / 2;
      }
    }
    x = Math.max(32, Math.min(WIDTH - 32, x));
    const position = { x, y, width: 27, height: 27 };
    layout.reactions.set(node.id, position);
    return position;
  }

  function boundary(point, to, margin = 0) {
    const dx = to.x - point.x;
    const dy = to.y - point.y;
    if (dx === 0 && dy === 0) return point;
    const factor = Math.min((point.width / 2 + margin) / Math.abs(dx), (point.height / 2 + margin) / Math.abs(dy));
    return { x: point.x + dx * factor, y: point.y + dy * factor };
  }

  function svgText(x, y, text, attrs = {}) {
    return svgElement("text", { x, y, ...attrs }, text);
  }

  function bindActivate(element, handler) {
    if (!handler) return;
    element.setAttribute("tabindex", "0");
    element.setAttribute("role", "button");
    element.addEventListener("click", handler);
    element.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        handler(event);
      }
    });
  }

  function bindDrag(node, position, handlers) {
    let origin;
    let moved = false;
    const convert = event => {
      const p = new DOMPoint(event.clientX, event.clientY);
      return p.matrixTransform(node.parentNode.getScreenCTM().inverse());
    };
    const move = (point, center) => ({
      x: Math.max(60, Math.min(WIDTH - 60, center.x + point.x)),
      y: Math.max(57, Math.min(HEIGHT - 73, center.y + point.y)),
    });
    node.addEventListener("pointerdown", event => {
      if (event.button !== 0) return;
      origin = convert(event);
      moved = false;
      node.setPointerCapture(event.pointerId);
    });
    node.addEventListener("pointermove", event => {
      if (!origin) return;
      const pointer = convert(event);
      const delta = { x: pointer.x - origin.x, y: pointer.y - origin.y };
      if (Math.hypot(delta.x, delta.y) < 4 && !moved) return;
      moved = true;
      const { x, y } = move(delta, position);
      node.setAttribute("transform", `translate(${x} ${y})`);
    });
    node.addEventListener("pointerup", event => {
      if (!origin) return;
      const pointer = convert(event);
      if (moved) handlers.move(move({ x: pointer.x - origin.x, y: pointer.y - origin.y }, position));
      origin = undefined;
    });
    node.addEventListener("pointercancel", () => {
      origin = undefined;
      moved = false;
      node.setAttribute("transform", `translate(${position.x} ${position.y})`);
    });
    node.addEventListener("keydown", event => {
      const offsets = { ArrowLeft: [-12, 0], ArrowRight: [12, 0], ArrowUp: [0, -12], ArrowDown: [0, 12] };
      if (!event.shiftKey || !offsets[event.key]) return;
      event.preventDefault();
      const [x, y] = offsets[event.key];
      handlers.move(move({ x, y }, position));
    });
    bindActivate(node, () => {
      if (!moved) handlers.select();
      moved = false;
    });
  }

  function addDefinitions(svg, palette) {
    const defs = svgElement("defs");
    const pattern = svgElement("pattern", { id: "graph-grid", width: 24, height: 24, patternUnits: "userSpaceOnUse" });
    pattern.append(svgElement("circle", { cx: 3, cy: 3, r: .78, fill: palette.grid, opacity: .83 }));
    defs.append(pattern);
    for (const kind of ["produce", "consume"]) {
      const arrow = svgElement("marker", {
        id: `graph-arrow-${kind}`, viewBox: "0 0 9 10", refX: 8, refY: 5,
        markerWidth: 10, markerHeight: 10, markerUnits: "userSpaceOnUse", orient: "auto",
      });
      arrow.append(svgElement("path", { d: "M0 0.5 9 5 0 9.5Z", fill: palette[kind] }));
      defs.append(arrow);
    }
    svg.append(defs);
  }

  function drawEdge(layer, edge, positions, max, scene, palette, options) {
    const source = positions.get(edge.source);
    const target = positions.get(edge.target);
    if (!source || !target) return;
    const a = boundary(source, target, 1);
    const b = boundary(target, source, 2);
    const dx = b.x - a.x;
    const bend = Math.sign(dx || 1) * Math.min(100, 15 + Math.abs(dx) * .32);
    const curve = `M${a.x} ${a.y} C${a.x + bend} ${a.y},${b.x - bend} ${b.y},${b.x} ${b.y}`;
    const ratio = max > 0 ? Math.min(1, edge.value / max) : 0;
    const width = 1.1 + 10.9 * (scene.scale.mode === "log" ? Math.log1p(99 * ratio) / Math.log(100) : ratio);
    const relevant = !options.reactionId || edge.reaction_id === options.reactionId;
    const group = svgElement("g", { opacity: relevant ? 1 : .27, class: "graph-edge" });
    const reaction = options.reactions.get(edge.reaction_id);
    const shareText = edge.share == null ? "" : ` · ${percent(edge.share)}`;
    const label = `#${reaction?.original_number ?? edge.reaction_id} ${edge.direction === "produce" ? "生成" : "消耗"} ${edge.species_id} · ${formatNumber(edge.value)} ${options.result.unit}${shareText}`;
    group.append(
      svgElement("title", {}, label),
      svgElement("path", { d: curve, fill: "none", stroke: palette[edge.direction], "stroke-width": width,
        "stroke-linecap": "round", opacity: .56 + .43 * Math.sqrt(ratio), "marker-end": `url(#graph-arrow-${edge.direction})` }),
      svgElement("path", { d: curve, fill: "none", stroke: "transparent", "stroke-width": Math.max(width, 13), style: "cursor:pointer" }),
    );
    if (scene.show_percentages && edge.share > 0 && (edge.species_id === scene.selection.focus_species || edge.species_id === scene.selection.start_species)) {
      group.append(svgText((a.x + b.x) / 2, (a.y + b.y) / 2 - 10, percent(edge.share), {
        fill: palette[edge.direction], stroke: palette.background, "stroke-width": 3.5,
        "paint-order": "stroke", "text-anchor": "middle", "font-size": 12,
      }));
    }
    group.setAttribute("aria-label", label);
    bindActivate(group, () => options.onReaction?.(edge.reaction_id));
    layer.append(group);
  }

  function drawPanel(parent, caseData, result, options, maximum, palette, layout) {
    const scene = options.scene;
    const graph = visibleGraph(result, scene);
    addDynamicPositions(layout, result, scene);
    const positions = new Map();
    for (const node of graph.nodes.filter(item => item.type === "species")) {
      const label = Object.hasOwn(scene.labels, node.id) ? scene.labels[node.id] : node.label;
      const pos = Object.hasOwn(scene.layout, node.id) ? scene.layout[node.id] : layout.species.get(node.id);
      positions.set(node.id, { ...pos, ...nodeSize(label || node.label) });
    }
    for (const node of graph.nodes.filter(item => item.type === "reaction")) {
      positions.set(node.id, reactionPosition(node, graph, positions, layout, scene, [...positions.values()]));
    }
    parent.append(
      svgElement("rect", { width: WIDTH, height: HEIGHT, fill: palette.background }),
      svgElement("rect", { width: WIDTH, height: HEIGHT, fill: "url(#graph-grid)" }),
    );
    const coordinate = caseData.axis.values[caseData.frame];
    const title = `${options.mechanismName} · ${caseData.label}`;
    const axis = caseData.axis.label || { time: "时间", distance: "位置", parameter: "参数", frame: "帧" }[caseData.axis.kind];
    const scale = options.isComparison ? "" : ` · ${scene.scale.maximum == null ? "当帧尺度" : "固定尺度"} ${formatNumber(maximum)}`;
    const footer = `${axis} ${formatNumber(coordinate, 6)} ${caseData.axis.unit} · ${result.accounting === "gross" ? "总正逆贡献" : "净贡献"} · ${result.unit}${scale}`;
    parent.append(
      svgText(23, 32, title, { fill: palette.muted, "font-size": 15 }),
      svgText(23, HEIGHT - 22, footer, { fill: palette.muted, "font-size": 13 }),
      svgText(WIDTH - 19, HEIGHT - 22, "生成 / 消耗", { fill: palette.muted, "font-size": 13, "text-anchor": "end" }),
    );
    if (graph.edges.length === 0) {
      const empty = result.complete || result.nodes.length
        ? "此帧在当前设置下没有可显示的连线" : "此帧没有可显示的逐反应数据";
      parent.append(svgText(WIDTH / 2, 84, empty, {
        fill: palette.muted, "font-size": 16, "text-anchor": "middle",
      }));
    }
    if (!result.complete) {
      parent.append(svgText(WIDTH - 19, 32, "相对已导入数据", {
        fill: palette.consume, "font-size": 13, "text-anchor": "end",
      }));
    }
    const edges = svgElement("g");
    for (const edge of graph.edges) {
      drawEdge(edges, edge, positions, maximum, scene, palette, { ...options, result });
    }
    parent.append(edges);
    for (const node of graph.nodes) {
      const position = positions.get(node.id);
      const group = svgElement("g", {
        transform: `translate(${position.x} ${position.y})`,
        "data-node-id": node.id, class: `graph-node ${node.type}`,
      });
      if (node.type === "reaction") {
        group.setAttribute("aria-label", `反应 #${node.original_number} ${node.label}`);
        group.append(
          svgElement("title", {}, `#${node.original_number} ${node.label}`),
          svgElement("path", { d: "M0 -18 23 0 0 18 -23 0Z", stroke: options.reactionId === node.reaction_id ? palette.produce : palette.line, fill: palette.background }),
          svgText(0, 0, `#${node.original_number}`, {
            "text-anchor": "middle", "dominant-baseline": "central", "font-size": 13, "font-weight": "650",
            fill: palette.text, stroke: palette.background, "stroke-width": 3, "paint-order": "stroke",
          }),
        );
        bindActivate(group, () => options.onReaction?.(node.reaction_id));
      } else {
        const isFocus = scene.selection.focus_species === node.id;
        const label = Object.hasOwn(scene.labels, node.id) ? scene.labels[node.id] : node.label;
        group.setAttribute("aria-label", `物种 ${node.label}`);
        if (isFocus) group.setAttribute("aria-pressed", "true");
        group.append(
          svgElement("title", {}, `${node.label} · 选择以查看贡献，拖动或按 Shift+方向键调整位置`),
          svgElement("rect", {
            x: -position.width / 2, y: -position.height / 2, width: position.width, height: position.height, rx: 7,
            stroke: isFocus ? palette.produce : palette.line, "stroke-width": isFocus ? 2 : 1.2, fill: palette.panel,
          }),
          svgText(0, 0, label, { "text-anchor": "middle", "dominant-baseline": "central",
            "font-size": Math.min(22, Math.max(11, position.width / (Math.max(1, label.length) * .6))),
            "font-weight": "600", fill: palette.text }),
        );
        if (options.onSpecies && options.onMove) {
          bindDrag(group, position, { select: () => options.onSpecies(node.id), move: pos => options.onMove(node.id, pos) });
        } else {
          bindActivate(group, options.onSpecies ? () => options.onSpecies(node.id) : null);
        }
      }
      parent.append(group);
    }
    return graph;
  }

  function renderGraph(svg, result, options, comparison) {
    const scene = options.scene;
    const layout = options.layout || createNodePositions(comparison ? [result, comparison.result] : [result], scene);
    const palette = colors[scene.theme] || colors.dark;
    const results = comparison ? [result, comparison.result] : [result];
    const count = results.length;
    const height = count === 2 ? HEIGHT + 20 : HEIGHT;
    svg.replaceChildren();
    svg.setAttribute("viewBox", `0 0 ${WIDTH * count} ${height}`);
    svg.setAttribute("font-family", "Segoe UI, Microsoft YaHei UI, PingFang SC, sans-serif");
    svg.append(
      svgElement("title", {}, "逐反应贡献网络"),
      svgElement("desc", {}, "连线代表物种与反应的局部贡献，生成与消耗由箭头方向及颜色区分。"),
    );
    addDefinitions(svg, palette);
    const max = scene.scale.maximum ?? results.flatMap(item => visibleGraph(item, scene).edges)
      .reduce((value, edge) => Math.max(value, edge.value), 0);
    const left = svgElement("g");
    const renderOptions = { ...options, isComparison: !!comparison };
    const graph = drawPanel(left, options.caseData, result, renderOptions, max, palette, layout);
    svg.append(left);
    if (comparison) {
      const right = svgElement("g", { transform: `translate(${WIDTH} 0)` });
      drawPanel(right, comparison.caseData, comparison.result, renderOptions, max, palette, layout);
      svg.append(
        right,
        svgElement("path", { d: `M${WIDTH} 0V${HEIGHT}`, stroke: palette.line }),
        svgElement("rect", { y: HEIGHT, width: WIDTH * 2, height: 20, fill: palette.background }),
        svgText(WIDTH, height - 4, `同布局 · 同尺度，最大贡献 ${formatNumber(max)} ${result.unit}`, {
          fill: palette.muted, "font-size": 14, "text-anchor": "middle",
        }),
      );
    }
    return { layout, graph };
  }

  window.ReactionMap = { renderGraph, svgElement, formatNumber, percent };
})();
