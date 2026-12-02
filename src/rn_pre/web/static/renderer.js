(() => {
  "use strict";

  const NS = "http://www.w3.org/2000/svg";
  const WIDTH = 980;
  const HEIGHT = 650;
  const colors = {
    dark: { background: "#0d1a28", grid: "#45596b", panel: "#112030", line: "#72869a", text: "#f0eee6", muted: "#a9bac9", produce: "#61d8c0", consume: "#f2bb72" },
    light: { background: "#f8fafc", grid: "#a0b4c6", panel: "#fff", line: "#637f98", text: "#182937", muted: "#40576b", produce: "#007262", consume: "#995208" },
  };
  const flowColors = {
    dark: {
      bg: "#0b1623", grid: "#273b4f", panel: "#132436", line: "#5b758e", text: "#f2f4f8", muted: "#9db2c6",
      flowBase: "#2dd4bf", flowPulse: "#a7ffeb", estimated: "#fbbf24",
      fuelRing: "#38bdf8", productRing: "#34d399", focusRing: "#f472b6", badgeBg: "#102a42",
    },
    light: {
      bg: "#f8fafc", grid: "#cbd5e1", panel: "#ffffff", line: "#64748b", text: "#0f172a", muted: "#475569",
      flowBase: "#0d9488", flowPulse: "#042f2e", estimated: "#d97706",
      fuelRing: "#0284c7", productRing: "#059669", focusRing: "#db2777", badgeBg: "#e2e8f0",
    },
  };
  const FLOW_PERIOD = 36;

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

  function compareIds(left, right) {
    return left < right ? -1 : left > right ? 1 : 0;
  }

  function computeLayeredLayout(graphs, scene) {
    const nodes = new Map();
    const maximumOut = new Map();
    for (const { nodes: graphNodes } of graphs) {
      for (const node of graphNodes) {
        nodes.set(node.id, node);
        maximumOut.set(node.id, Math.max(maximumOut.get(node.id) ?? 0, node.total_out ?? 0));
      }
    }
    if (!nodes.size) return { positions: new Map(), layers: 0 };

    const outgoing = new Map(Array.from(nodes.keys(), id => [id, new Map()]));
    for (const { edges } of graphs) {
      for (const edge of edges) {
        if (edge.src === edge.dst || !outgoing.has(edge.src) || !outgoing.has(edge.dst) || !(edge.value > 0)) continue;
        const targets = outgoing.get(edge.src);
        targets.set(edge.dst, (targets.get(edge.dst) ?? 0) + edge.value);
      }
    }
    const skeleton = new Map(Array.from(nodes.keys(), id => [id, []]));
    const incoming = new Map(Array.from(nodes.keys(), id => [id, 0]));
    for (const [src, targets] of outgoing) {
      for (const [dst, value] of targets) {
        const reverse = outgoing.get(dst).get(src) ?? 0;
        if (value < reverse || (value === reverse && compareIds(src, dst) > 0)) continue;
        skeleton.get(src).push(dst);
        incoming.set(dst, incoming.get(dst) + 1);
      }
    }

    const selection = scene.selection ?? scene;
    const requested = selection.source_species?.length
      ? selection.source_species : [selection.start_species];
    const queue = [...new Set(requested)].filter(id => nodes.has(id));
    if (!queue.length) {
      let root;
      for (const [id, degree] of incoming) {
        if (root === undefined || degree < incoming.get(root) || (degree === incoming.get(root) && compareIds(id, root) < 0)) root = id;
      }
      queue.push(root);
    }
    const layerOf = new Map(queue.map(id => [id, 0]));
    let lastLayer = 0;
    for (let index = 0; index < queue.length; index += 1) {
      const id = queue[index];
      const nextLayer = layerOf.get(id) + 1;
      for (const target of skeleton.get(id)) {
        if (layerOf.has(target)) continue;
        layerOf.set(target, nextLayer);
        lastLayer = nextLayer;
        queue.push(target);
      }
    }
    if (layerOf.size < nodes.size) {
      lastLayer += 1;
      for (const id of nodes.keys()) {
        if (!layerOf.has(id)) layerOf.set(id, lastLayer);
      }
    }

    const locks = scene.layout ?? {};
    const end = selection.end_species;
    if (layerOf.get(end) > 0 && !locks[end]?.locked) layerOf.set(end, lastLayer);
    const columns = Array.from({ length: lastLayer + 1 }, () => []);
    for (const [id, layer] of layerOf) columns[layer].push(nodes.get(id));
    const positions = new Map();
    for (const [layer, column] of columns.entries()) {
      column.sort((a, b) => (b.composition?.C ?? 0) - (a.composition?.C ?? 0)
        || (b.composition?.H ?? 0) - (a.composition?.H ?? 0)
        || maximumOut.get(b.id) - maximumOut.get(a.id)
        || compareIds(a.id, b.id));
      const x = lastLayer === 0 ? WIDTH / 2 : 105 + (WIDTH - 210) * layer / lastLayer;
      for (const [index, node] of column.entries()) {
        const y = column.length === 1 ? HEIGHT / 2 : 115 + (HEIGHT - 230) * index / (column.length - 1);
        const locked = locks[node.id]?.locked ? locks[node.id] : null;
        positions.set(node.id, {
          x: locked?.x ?? x, y: locked?.y ?? y, layer, ...nodeSize(node.label || node.id),
        });
      }
    }
    return { positions, layers: columns.length };
  }

  function computeSharedScale(graphs, scaleConfig = {}) {
    const wMin = 2;
    const wMax = 16;
    let maximum = 0;
    for (const { edges } of graphs) {
      for (const { value } of edges) {
        if (Number.isFinite(value)) maximum = Math.max(maximum, value);
      }
    }
    const fMax = scaleConfig.maximum ?? maximum;
    const absolute = scaleConfig.threshold;
    const fMin = Math.max(1e-12, Number.isFinite(absolute) ? absolute : fMax * 1e-4);
    const log = scaleConfig.mode !== "linear";
    const lower = log ? Math.log10(fMin) : fMin;
    const range = (log ? Math.log10(fMax) : fMax) - lower;
    function widthFor(value) {
      if (!(value > 0)) return wMin;
      if (fMax <= fMin || range === 0) return (wMin + wMax) / 2;
      const bounded = Math.max(fMin, Math.min(fMax, value));
      const ratio = ((log ? Math.log10(bounded) : bounded) - lower) / range;
      return wMin + (wMax - wMin) * ratio;
    }
    return { fMin, fMax, widthFor };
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
    svg.setAttribute("data-graph", "rop");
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

  function normalizePhase(phase) {
    return ((phase % 1) + 1) % 1;
  }

  function updateFlowPhase(svg, phase) {
    const offset = -normalizePhase(phase) * FLOW_PERIOD;
    for (const pulse of svg.querySelectorAll("[data-flow-pulse]")) {
      pulse.setAttribute("stroke-dashoffset", offset);
    }
  }

  function elementCurve(source, target, paired) {
    const dx = target.x - source.x;
    const dy = target.y - source.y;
    const length = Math.hypot(dx, dy) || 1;
    // The directed normal reverses for the other member of a bidirectional pair.
    const shiftX = paired ? -26 * dy / length : 0;
    const shiftY = paired ? 26 * dx / length : 0;
    const isBackEdge = target.layer <= source.layer;
    const reach = Math.max(44, Math.abs(dx) * .38);
    const horizontal = dx < 0 ? -reach : reach;
    const middleY = (source.y + target.y) / 2;
    const outerY = middleY <= HEIGHT / 2
      ? Math.max(58, Math.min(source.y, target.y) - 90)
      : Math.min(HEIGHT - 58, Math.max(source.y, target.y) + 90);
    const c1 = { x: source.x + horizontal + shiftX, y: (isBackEdge ? outerY : source.y) + shiftY };
    const c2 = { x: target.x - horizontal + shiftX, y: (isBackEdge ? outerY : target.y) + shiftY };
    const start = boundary(source, c1, 3);
    const end = boundary(target, c2, 3);
    return {
      points: [start, c1, c2, end], isBackEdge,
      d: `M${start.x} ${start.y} C${c1.x} ${c1.y} ${c2.x} ${c2.y} ${end.x} ${end.y}`,
    };
  }

  function curvePoint([a, b, c, d], t) {
    const m = 1 - t;
    const coordinate = key => m ** 3 * a[key] + 3 * m ** 2 * t * b[key] + 3 * m * t ** 2 * c[key] + t ** 3 * d[key];
    const tangent = key => m ** 2 * (b[key] - a[key]) + 2 * m * t * (c[key] - b[key]) + t ** 2 * (d[key] - c[key]);
    return { x: coordinate("x"), y: coordinate("y"), angle: Math.atan2(tangent("y"), tangent("x")) * 180 / Math.PI };
  }

  function flowArrow(group, color) {
    const arrow = svgElement("path", {
      d: "M-4 -3 L4 0 -4 3Z", fill: color, "data-flow-arrow": "", "pointer-events": "none",
    });
    group.append(arrow);
    return arrow;
  }

  function flowBadge(group, curve, name, palette) {
    const width = Math.max(32, 8 * [...name].length + 12);
    const point = curvePoint(curve.points, .44);
    const badge = svgElement("g", {
      "data-companion-badge": "", transform: `translate(${point.x} ${point.y})`, "pointer-events": "none",
    });
    badge.append(
      svgElement("rect", { x: -width / 2, y: -9, width, height: 18, rx: 9, fill: palette.badgeBg, stroke: palette.line }),
      svgText(0, 0, `+${name}`, { fill: palette.text, "font-size": 10, "text-anchor": "middle", "dominant-baseline": "central" }),
    );
    group.append(badge);
    return { badge, width, point };
  }

  function drawElementEdge(edge, context) {
    const { graph, positions, pairKeys, primaryKeys, scale, palette, options } = context;
    const source = positions.get(edge.src);
    const target = positions.get(edge.dst);
    if (!source || !target) return null;
    const key = `${edge.src}->${edge.dst}`;
    const selected = options.selectedEdgeKey === key;
    const strict = edge.basis === "unique";
    const width = scale.widthFor(edge.value);
    const curve = elementCurve(source, target, pairKeys.has(`${edge.dst}->${edge.src}`));
    const color = strict ? palette.flowBase : palette.estimated;
    const basisLabel = strict ? "严格" : "含估算";
    const label = `${edge.src} → ${edge.dst} · ${formatNumber(edge.value)} ${graph.unit} · ${basisLabel} · ${percent(edge.share_of_src_out)}${edge.is_cycle_backref ? " · 回指" : ""}`;
    const group = svgElement("g", {
      "data-edge-key": key, "data-back-edge": curve.isBackEdge ? "true" : undefined,
      "data-trace-backref": edge.is_cycle_backref ? "true" : undefined,
      "aria-label": label, class: "element-edge",
      opacity: options.selectedEdgeKey && !selected ? .42 : 1,
    });
    group.append(
      svgElement("title", {}, label),
      svgElement("path", {
        d: curve.d, fill: "none", stroke: color, "stroke-width": width, "stroke-linecap": "round",
        "stroke-dasharray": strict ? undefined : "8 6", opacity: strict ? .34 : .24,
        "data-edge-basis": strict ? "unique" : "estimated", class: "element-flow-base",
      }),
    );
    if (edge.value > 0) {
      group.append(svgElement("path", {
        d: curve.d, fill: "none", stroke: strict ? palette.flowPulse : palette.estimated,
        "stroke-width": Math.max(1.4, width * .42), "stroke-linecap": "round",
        "stroke-dasharray": strict ? "14 22" : "6 30", "stroke-dashoffset": -normalizePhase(options.phase ?? 0) * FLOW_PERIOD,
        opacity: strict ? .95 : .78, "data-flow-pulse": "", "pointer-events": "none",
      }));
    }
    group.append(svgElement("path", {
      d: curve.d, fill: "none", stroke: "transparent", "stroke-width": Math.max(16, width + 6),
    }));
    const arrow = flowArrow(group, color);
    const companion = edge.primary_companion ? flowBadge(group, curve, edge.primary_companion, palette) : null;
    const defaultBadge = selected || primaryKeys.has(key);
    function showCompanion(visible) {
      let position = curvePoint(curve.points, .56);
      if (companion) {
        companion.badge.setAttribute("display", visible ? "inline" : "none");
        if (visible && Math.abs(position.x - companion.point.x) < companion.width / 2 + 4
            && Math.abs(position.y - companion.point.y) < 13) position = curvePoint(curve.points, .74);
      }
      arrow.setAttribute("transform", `translate(${position.x} ${position.y}) rotate(${position.angle})`);
    }
    showCompanion(defaultBadge);
    if (companion && !defaultBadge) {
      group.addEventListener("mouseenter", () => showCompanion(true));
      group.addEventListener("focus", () => showCompanion(true));
      group.addEventListener("mouseleave", () => showCompanion(false));
      group.addEventListener("blur", () => showCompanion(false));
    }
    if (options.scene.show_percentages && edge.src === options.scene.selection?.focus_species && edge.share_of_src_out > 0) {
      const point = curvePoint(curve.points, .29);
      group.append(svgText(point.x, point.y - 9, percent(edge.share_of_src_out), {
        fill: color, stroke: palette.bg, "stroke-width": 3,
        "paint-order": "stroke", "text-anchor": "middle", "font-size": 12, "pointer-events": "none",
      }));
    }
    if (edge.is_cycle_backref) {
      const point = curvePoint(curve.points, .59);
      group.append(svgText(point.x, point.y + 15, "回指", {
        fill: palette.muted, stroke: palette.bg, "stroke-width": 3,
        "paint-order": "stroke", "text-anchor": "middle", "font-size": 11, "pointer-events": "none",
      }));
    }
    if (options.onEdgeSelect) {
      group.setAttribute("aria-pressed", selected);
      bindActivate(group, () => options.onEdgeSelect(key));
    }
    return group;
  }

  function drawElementNode(node, position, palette, options) {
    const { scene } = options;
    const selection = scene.selection ?? scene;
    const sources = selection.source_species?.length ? selection.source_species : [selection.start_species];
    const rings = [
      sources.includes(node.id) && palette.fuelRing,
      selection.end_species === node.id && palette.productRing,
      selection.focus_species === node.id && palette.focusRing,
    ].filter(Boolean);
    const label = scene.labels?.[node.id] ?? node.label ?? node.id;
    const width = Math.max(position.width, nodeSize(label).width);
    const height = position.height;
    const group = svgElement("g", {
      transform: `translate(${position.x} ${position.y})`, "data-node-id": node.id, "data-layer": position.layer,
      "data-trace-depth": position.traceDepth,
      "aria-label": `物种 ${node.label ?? node.id}`, class: "graph-node species element-species",
    });
    group.append(svgElement("title", {}, node.label ?? node.id));
    for (const [index, ring] of rings.entries()) {
      const pad = 3 + index * 4;
      group.append(svgElement("rect", {
        x: -width / 2 - pad, y: -height / 2 - pad, width: width + pad * 2, height: height + pad * 2,
        rx: height / 2 + pad, fill: "none", stroke: ring, "stroke-opacity": .5, "stroke-width": 1.8,
      }));
    }
    group.append(
      svgElement("rect", {
        x: -width / 2, y: -height / 2, width, height, rx: height / 2, fill: palette.panel,
        stroke: rings.at(-1) ?? palette.line, "stroke-width": rings.length ? 1.8 : 1.2,
      }),
      svgText(0, 0, label, {
        fill: palette.text, "font-size": Math.min(21, Math.max(11, width / (Math.max(1, label.length) * .64))),
        "font-weight": 650, "text-anchor": "middle", "dominant-baseline": "central",
      }),
    );
    const select = options.onSpeciesSelect ? () => options.onSpeciesSelect(node.id) : null;
    const move = options.onMove ? next => options.onMove(node.id, next) : null;
    if (select && move) bindDrag(group, position, { select, move });
    else if (select) bindActivate(group, select);
    return group;
  }

  function elementLegend(panel, graph, scale, palette) {
    const estimatedLabel = graph.allocation_method === "proportional" ? "虚线 = 比例分配估算" : "虚线 = 组成匹配估算";
    panel.append(
      svgElement("path", { d: "M615 26h24", fill: "none", stroke: palette.flowBase, "stroke-width": 3 }),
      svgText(647, 30, "实线 = 严格元素通量", { fill: palette.muted, "font-size": 13 }),
      svgElement("path", { d: "M795 26h24", fill: "none", stroke: palette.estimated, "stroke-width": 3, "stroke-dasharray": "8 6" }),
      svgText(827, 30, estimatedLabel, { fill: palette.muted, "font-size": 13 }),
      svgText(20, HEIGHT - 20,
        `线宽对数尺度 · F_min ${formatNumber(scale.fMin)} · F_max ${formatNumber(scale.fMax)} ${graph.unit}`,
        { fill: palette.muted, "font-size": 13 }),
    );
  }

  function drawElementPanel(panel, graph, layout, scale, palette, options) {
    panel.append(
      svgElement("rect", { width: WIDTH, height: HEIGHT, fill: palette.bg }),
      svgElement("rect", { width: WIDTH, height: HEIGHT, fill: "url(#graph-grid)" }),
    );
    const pairKeys = new Set(graph.edges.map(edge => `${edge.src}->${edge.dst}`));
    const ranked = [...graph.edges].sort((a, b) => b.value - a.value || compareIds(a.src, b.src) || compareIds(a.dst, b.dst));
    const primaryKeys = new Set(ranked.slice(0, 6).map(edge => `${edge.src}->${edge.dst}`));
    for (const edge of [...ranked].reverse()) {
      const band = drawElementEdge(edge, { graph, positions: layout.positions, pairKeys, primaryKeys, scale, palette, options });
      if (band) panel.append(band);
    }
    for (const node of graph.nodes) {
      const position = layout.positions.get(node.id);
      if (position) panel.append(drawElementNode(node, position, palette, options));
    }
    const representative = options.representative;
    const axis = options.caseData?.axis;
    const rawCoordinate = axis?.values?.[options.caseData?.frame];
    const coordinates = representative?.is_integral ? representative.interval
      : [representative?.selected_coordinate ?? rawCoordinate];
    const physical = coordinates?.[0] != null
      ? ` · ${coordinates.map(value => formatNumber(value, 6)).join("–")} ${representative?.coordinate_unit ?? axis?.unit ?? ""}`
      : "";
    const title = [options.mechanismName, options.caseData?.label ?? graph.case_id, `${graph.element} 元素通量`].filter(Boolean).join(" · ");
    panel.append(svgText(20, 30, title + physical, { fill: palette.muted, "font-size": 14 }));
    elementLegend(panel, graph, scale, palette);
  }

  function renderElementGraph(svg, graph, options, comparison) {
    const other = comparison?.graph ?? comparison;
    function visible(item) {
      if (options.scene.show_estimated_edges !== false) return item;
      return { ...item, edges: item.edges.filter(edge => edge.basis === "unique") };
    }
    const complete = visible(graph);
    const reference = other ? visible(other) : undefined;
    const graphs = (options.graphs ?? (reference ? [complete, reference] : [complete])).map(visible);
    const traced = options.trace ? traceGraph(complete, options.trace, options.scene) : null;
    const current = traced?.graph ?? complete;
    const layout = traced?.layout ?? (options.layout?.positions ? options.layout : computeLayeredLayout(graphs, options.scene));
    const palette = flowColors[options.scene.theme] ?? flowColors.dark;
    const rule = options.scene.selection ?? options.scene;
    const scale = options.sharedScale ?? computeSharedScale(graphs, {
      mode: "log", maximum: options.scene.scale?.maximum, threshold: rule.threshold_mode === "absolute" ? rule.threshold : undefined,
    });
    svg.replaceChildren();
    svg.setAttribute("data-graph", "element");
    svg.setAttribute("viewBox", reference ? `0 0 ${WIDTH * 2} ${HEIGHT + 20}` : `0 0 ${WIDTH} ${HEIGHT}`);
    svg.setAttribute("font-family", "Segoe UI, Microsoft YaHei UI, PingFang SC, sans-serif");
    svg.append(
      svgElement("title", {}, `${graph.element} 元素通量网络`),
      svgElement("desc", {}, "流带方向和线宽表示元素转移方向和通量。估算边用虚线标注。"),
    );
    const defs = svgElement("defs");
    const grid = svgElement("pattern", { id: "graph-grid", width: 24, height: 24, patternUnits: "userSpaceOnUse" });
    grid.append(svgElement("circle", { cx: 3, cy: 3, r: .9, fill: palette.grid }));
    defs.append(grid);
    svg.append(defs);
    const left = svgElement("g");
    drawElementPanel(left, current, layout, scale, palette, options);
    svg.append(left);
    if (reference) {
      const right = svgElement("g", { transform: `translate(${WIDTH} 0)` });
      drawElementPanel(right, reference, layout, scale, palette, { ...options, caseData: comparison.caseData, representative: comparison.representative });
      svg.append(
        right,
        svgElement("path", { d: `M${WIDTH} 0V${HEIGHT}`, stroke: palette.line }),
        svgElement("rect", { y: HEIGHT, width: WIDTH * 2, height: 20, fill: palette.bg }),
        svgText(WIDTH, HEIGHT + 14, "同布局 · 同尺度", { fill: palette.muted, "font-size": 14, "text-anchor": "middle" }),
      );
    }
    return { layout, scale, graph: current };
  }

  function traceGraph(graph, trace, scene) {
    const depths = new Map(trace.nodes.map(item => [item.id, item.depth]));
    const edges = new Map(trace.edges.map(item => [`${item.src}->${item.dst}`, item.is_cycle_backref]));
    const nodes = graph.nodes.filter(node => depths.has(node.id));
    const deepest = Math.max(0, ...depths.values());
    const levels = Array.from({ length: deepest + 1 }, () => []);
    for (const node of nodes) levels[depths.get(node.id)].push(node);
    const positions = new Map();
    for (const [depth, level] of levels.entries()) {
      level.sort((left, right) => right.total_out - left.total_out || compareIds(left.id, right.id));
      const x = deepest ? WIDTH - 105 - (WIDTH - 210) * depth / deepest : WIDTH / 2;
      for (const [index, node] of level.entries()) {
        const y = level.length === 1 ? HEIGHT / 2 : 115 + (HEIGHT - 230) * index / (level.length - 1);
        const locked = scene.layout?.[node.id]?.locked ? scene.layout[node.id] : null;
        positions.set(node.id, {
          x: locked?.x ?? x, y: locked?.y ?? y, layer: deepest - depth, traceDepth: depth,
          ...nodeSize(node.label || node.id),
        });
      }
    }
    return {
      layout: { positions, layers: levels.length },
      graph: {
        ...graph, nodes,
        edges: graph.edges.flatMap(edge => {
          const key = `${edge.src}->${edge.dst}`;
          return edges.has(key) ? [{ ...edge, is_cycle_backref: edges.get(key) }] : [];
        }),
      },
    };
  }

  const api = {
    renderGraph, renderElementGraph, updateFlowPhase, svgElement, formatNumber, percent, computeLayeredLayout, computeSharedScale,
  };
  if (typeof window !== "undefined") window.ReactionMap = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})();
