(() => {
  "use strict";

  const NS = "http://www.w3.org/2000/svg";
  const WIDTH = 980;
  const HEIGHT = 650;
  const motionPreference = typeof matchMedia === "function" ? matchMedia("(prefers-reduced-motion: reduce)") : undefined;
  const colors = {
    dark: { background: "#0d1a28", grid: "#45596b", panel: "#112030", line: "#72869a", text: "#f0eee6", muted: "#a9bac9", produce: "#61d8c0", consume: "#f2bb72" },
    light: { background: "#f8fafc", grid: "#a0b4c6", panel: "#fff", line: "#637f98", text: "#182937", muted: "#40576b", produce: "#007262", consume: "#995208" },
  };
  const backgroundThemes = {
    flame: { bg: "#07080d", outline: "#0a0808", grid: "#2c2228", text: "#fff4ea", muted: "#d8c6b8", primary: "#e0f2fe", glow: "#38bdf8" },
    ember: { bg: "#0a0705", outline: "#0a0705", grid: "#2b1c14", text: "#fff3e6", muted: "#d8c2ae", primary: "#e0f2fe", glow: "#38bdf8" },
    night: { bg: "#050b14", outline: "#050b14", grid: "#20334a", text: "#f1f7ff", muted: "#b8c9de", primary: "#e0f2fe", glow: "#38bdf8" },
    paper: { bg: "#fffaf4", outline: "#fffaf4", grid: "#eddccc", text: "#1f140d", muted: "#5b4a3e", primary: "#7c2d12", glow: "#0284c7", light: true },
  };
  const families = {
    fuel: ["#60a5fa", "#bfdbfe", "#1e3a8a", "燃料"],
    end: ["#fbbf24", "#fde68a", "#78350f", "终端产物"],
    oxy: ["#a78bfa", "#ddd6fe", "#4c1d95", "含氧中间体"],
    multi: ["#f472b6", "#fbcfe8", "#831843", "多原子支路"],
    c1: ["#22d3ee", "#a5f3fc", "#155e75", "一般中间体"],
  };

  function formatFormula(label) {
    return label.replace(/\d/g, value => "₀₁₂₃₄₅₆₇₈₉"[Number(value)]);
  }

  function speciesFamily(node, graph, scene) {
    if (!node) return "c1";
    const selection = scene.selection ?? scene;
    const sources = selection.source_species?.length ? selection.source_species : [selection.start_species];
    if (sources.includes(node.id)) return "fuel";
    if (node.id === selection.end_species || node.total_out === 0) return "end";
    if (node.composition?.O > 0 && node.composition?.[graph.element] > 0) return "oxy";
    return node.composition?.[graph.element] >= 2 ? "multi" : "c1";
  }

  function throughput(node) {
    return Math.max(node.total_in || 0, node.total_out || 0);
  }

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

  function nodeSize(label, radius = 20) {
    return { width: Math.max(radius * 2 + 8, [...formatFormula(label)].length * 8 + 8), height: radius * 2 + 22 };
  }

  function compareIds(left, right) {
    return left < right ? -1 : left > right ? 1 : 0;
  }

  function segmentHitsBox(a, b, box, margin = 0) {
    let start = 0;
    let end = 1;
    for (const [axis, size] of [["x", "width"], ["y", "height"]]) {
      const delta = b[axis] - a[axis];
      const bound = box[size] / 2 + margin;
      const near = box[axis] - bound - a[axis];
      const far = box[axis] + bound - a[axis];
      if (!delta) {
        if (near > 0 || far < 0) return false;
        continue;
      }
      start = Math.max(start, Math.min(near / delta, far / delta));
      end = Math.min(end, Math.max(near / delta, far / delta));
      if (end < start) return false;
    }
    return true;
  }

  function avoidNodes(start, end, obstacles) {
    const clear = (a, b) => obstacles.every(box => !segmentHitsBox(a, b, box, 5));
    if (clear(start, end)) return [start, end];
    const corners = obstacles.flatMap(box => [-1, 1].flatMap(x => [-1, 1].map(y => ({
      x: box.x + x * (box.width / 2 + 8), y: box.y + y * (box.height / 2 + 8),
    }))));
    const points = [start, end, ...corners.filter(point => clear(point, point))];
    const costs = points.map((_, index) => index ? Infinity : 0);
    const visited = new Set();
    const previous = new Map();
    while (visited.size < points.length) {
      const best = costs.reduce((choice, cost, index) => !visited.has(index) && cost < (costs[choice] ?? Infinity) ? index : choice, -1);
      if (best < 0 || best === 1) break;
      visited.add(best);
      const from = points[best];
      for (const [index, to] of points.entries()) {
        if (visited.has(index)) continue;
        const cost = costs[best] + Math.hypot(to.x - from.x, to.y - from.y);
        if (cost < costs[index] && clear(from, to)) {
          costs[index] = cost;
          previous.set(index, best);
        }
      }
    }
    if (!previous.has(1)) return [start, end];
    const route = [end];
    for (let index = previous.get(1); index !== undefined; index = previous.get(index)) route.push(points[index]);
    return route.reverse();
  }

  function measureRoutes(positions, routes) {
    const metrics = { nodeOverlaps: 0, edgeNodeCrossings: 0, edgeCrossings: 0 };
    const boxes = [...positions];
    let length = 0;
    const segments = [];
    for (const [i, [, a]] of boxes.entries()) {
      for (const [, b] of boxes.slice(i + 1)) {
        if (Math.abs(a.x - b.x) < (a.width + b.width) / 2 && Math.abs(a.y - b.y) < (a.height + b.height) / 2) metrics.nodeOverlaps++;
      }
    }
    const side = (a, b, point) => (b.x - a.x) * (point.y - a.y) - (b.y - a.y) * (point.x - a.x);
    for (const { src, dst, points } of routes) {
      const hits = new Set();
      for (let i = 1; i < points.length; i++) {
        const a = points[i - 1], b = points[i];
        for (const [id, box] of boxes) {
          if (id !== src && id !== dst && segmentHitsBox(a, b, box)) hits.add(id);
        }
        for (const [c, d, start, end] of segments) {
          if (src === start || src === end || dst === start || dst === end) continue;
          if (side(a, b, c) * side(a, b, d) < 0 && side(c, d, a) * side(c, d, b) < 0) metrics.edgeCrossings++;
        }
        segments.push([a, b, src, dst]);
        length += Math.hypot(b.x - a.x, b.y - a.y);
      }
      metrics.edgeNodeCrossings += hits.size;
    }
    return { metrics, score: [...Object.values(metrics), length] };
  }

  function computeLayeredLayout(graphs, scene) {
    const nodes = new Map();
    const weightedEdges = new Map();
    const key = (src, dst) => src + "->" + dst;
    const byId = (a, b) => compareIds(a.id, b.id);
    for (const graph of graphs) {
      for (const node of graph.nodes) nodes.set(node.id, node);
      for (const { src, dst, value } of graph.edges) {
        if (src === dst || !(value > 0)) continue;
        const id = key(src, dst);
        if (!weightedEdges.has(id)) weightedEdges.set(id, { id, src, dst, values: [] });
        weightedEdges.get(id).values.push(value);
      }
    }
    if (!nodes.size) return { positions: new Map(), edgeRoutes: new Map(), layers: 0, metrics: measureRoutes(new Map(), []).metrics };
    const ids = [...nodes.keys()].sort(compareIds);
    const edges = [...weightedEdges.values()].filter(edge => nodes.has(edge.src) && nodes.has(edge.dst)).map(edge => ({
      ...edge, weight: edge.values.sort((a, b) => a - b).reduce((sum, value) => sum + value, 0),
    })).sort((a, b) => b.weight - a.weight || byId(a, b));
    const selection = scene.selection ?? scene;
    const roots = new Set((selection.source_species?.length ? selection.source_species : [selection.start_species]).filter(id => nodes.has(id)));
    const main = graphs.map(graph => graph.primary_path?.nodes ?? []).filter(path => path.length)
      .sort((a, b) => compareIds(a.join(" "), b.join(" ")))[0] ?? [];
    const primary = new Set(main.slice(1).map((dst, i) => key(main[i], dst)));
    const dag = new Map(ids.map(id => [id, []]));
    const indegree = new Map(ids.map(id => [id, 0]));
    const hasRoute = (start, end) => {
      const pending = [start], visited = new Set(pending);
      for (const id of pending) {
        if (id === end) return true;
        for (const next of dag.get(id)) if (!visited.has(next)) {
          visited.add(next);
          pending.push(next);
        }
      }
      return false;
    };
    const forward = new Set();
    // Prefer primary links, then admit stronger directions only when they preserve a DAG.
    for (const edge of [...edges].sort((a, b) => Number(primary.has(b.id)) - Number(primary.has(a.id)))) {
      if (roots.has(edge.dst) || hasRoute(edge.dst, edge.src)) continue;
      forward.add(edge.id);
      dag.get(edge.src).push(edge.dst);
      indegree.set(edge.dst, indegree.get(edge.dst) + 1);
    }
    const layerOf = new Map(ids.map(id => [id, 0]));
    const topological = ids.filter(id => !indegree.get(id));
    for (const id of topological) {
      for (const dst of dag.get(id)) {
        layerOf.set(dst, Math.max(layerOf.get(dst), layerOf.get(id) + 1));
        indegree.set(dst, indegree.get(dst) - 1);
        if (!indegree.get(dst)) topological.push(dst);
      }
    }
    const lastLayer = Math.max(...layerOf.values());
    if (layerOf.has(selection.end_species) && !dag.get(selection.end_species).length && !roots.has(selection.end_species)) {
      layerOf.set(selection.end_species, lastLayer);
    }
    const columns = Array.from({ length: lastLayer + 1 }, () => []);
    for (const id of ids) columns[layerOf.get(id)].push(id);
    const chains = new Map();
    const neighbors = new Map(ids.map(id => [id, { above: [], below: [] }]));
    for (const { id, src, dst, weight } of edges) {
      if (!forward.has(id)) continue;
      const chain = [src];
      for (let layer = layerOf.get(src) + 1; layer < layerOf.get(dst); layer++) {
        const dummy = "dummy:" + id + ":" + layer;
        columns[layer].push(dummy);
        neighbors.set(dummy, { above: [], below: [] });
        chain.push(dummy);
      }
      chain.push(dst);
      chains.set(id, chain);
      for (let i = 1; i < chain.length; i++) {
        neighbors.get(chain[i]).above.push([chain[i - 1], weight]);
        neighbors.get(chain[i - 1]).below.push([chain[i], weight]);
      }
    }
    const spine = new Set([...main, ...[...primary].flatMap(id => chains.get(id) ?? [])]);
    const center = HEIGHT / 2;
    function candidate(kind) {
      const groups = columns.map(column => kind === 2 ? [...column].reverse() : [...column]);
      const ranks = new Map();
      const rank = column => column.forEach((id, i) => ranks.set(id, (i + .5) / column.length));
      groups.forEach(rank);
      const barycenter = (id, direction) => {
        const items = neighbors.get(id)[direction];
        const weight = items.reduce((sum, [, value]) => sum + value, 0);
        return weight ? items.reduce((sum, [neighbor, value]) => sum + ranks.get(neighbor) * value, 0) / weight : ranks.get(id);
      };
      for (let pass = 0; pass < 4; pass++) {
        for (const direction of ["above", "below"]) {
          const order = direction === "above" ? groups : [...groups].reverse();
          for (const column of order) {
            const anchor = id => kind === 1 && spine.has(id) ? .5 : barycenter(id, direction);
            column.sort((a, b) => anchor(a) - anchor(b) || ranks.get(a) - ranks.get(b));
            rank(column);
          }
        }
        for (const column of groups) {
          const crossingOrder = (a, b) => ["above", "below"].reduce((sum, direction) => sum
            + neighbors.get(a)[direction].reduce((pairs, [left]) => pairs
              + neighbors.get(b)[direction].reduce((count, [right]) => count + Math.sign(ranks.get(left) - ranks.get(right)), 0), 0), 0);
          for (let i = 1; i < column.length; i++) {
            if (crossingOrder(column[i - 1], column[i]) > 0) [column[i - 1], column[i]] = [column[i], column[i - 1]];
          }
          rank(column);
        }
      }
      const positions = new Map();
      const points = new Map();
      for (const [layer, column] of groups.entries()) {
        const x = lastLayer ? 105 + (WIDTH - 210) * layer / lastLayer : WIDTH / 2;
        const anchor = column.findIndex(id => spine.has(id));
        const pivot = anchor >= 0 ? anchor : (column.length - 1) / 2;
        const step = Math.min(70, (center - 96) / Math.max(pivot, column.length - 1 - pivot, 1));
        for (const [i, id] of column.entries()) {
          const y = center + (i - pivot) * step;
          if (!nodes.has(id)) {
            points.set(id, { x, y });
            continue;
          }
          const lock = scene.layout?.[id];
          const point = { x: lock?.locked ? lock.x : x, y: lock?.locked ? lock.y : y, layer, ...nodeSize(nodes.get(id).label || id) };
          points.set(id, point);
          positions.set(id, point);
        }
      }
      const routes = edges.map(({ id, src, dst }) => {
        const start = points.get(src), end = points.get(dst);
        const obstacles = [...positions].filter(([id]) => id !== src && id !== dst).map(([, point]) => point);
        const defaultRoute = (chains.get(id) ?? [src, dst]).map(id => points.get(id));
        if (!forward.has(id)) {
          const outerY = (start.y + end.y) / 2 <= center ? 78 : HEIGHT - 62;
          defaultRoute.splice(1, 0, { x: start.x, y: outerY }, { x: end.x, y: outerY });
        }
        const adjusted = defaultRoute.filter((point, i, route) => !i || i === route.length - 1
          || obstacles.every(box => !segmentHitsBox(point, point, box, 5)));
        const routed = [start];
        for (let i = 1; i < adjusted.length; i++) routed.push(...avoidNodes(adjusted[i - 1], adjusted[i], obstacles).slice(1));
        return { id, src, dst, points: routed };
      });
      const { metrics, score } = measureRoutes(positions, routes);
      return { positions, edgeRoutes: new Map(routes.map(({ id, points }) => [id, points])), layers: columns.length, metrics, score };
    }
    const result = [0, 1, 2].map(candidate).sort((a, b) => {
      for (const [i, score] of a.score.entries()) if (score !== b.score[i]) return score - b.score[i];
      return 0;
    })[0];
    const { score, ...layout } = result;
    return layout;
  }

  function computeSharedScale(graphs, scaleConfig = {}) {
    const log = scaleConfig.mode === "log";
    const normalized = scaleConfig.mode === "fuel_normalized";
    const wMin = log ? 2 : 1.8;
    const wMax = log ? 16 : 20;
    const valueFor = (value, fuel) => normalized ? (fuel > 0 ? value / fuel : 0) : value;
    let maximum = 0;
    for (const graph of graphs) {
      for (const { value } of graph.edges) {
        if (Number.isFinite(value)) maximum = Math.max(maximum, valueFor(value, graph.fuel_element_consumption));
      }
    }
    const fMax = scaleConfig.maximum ?? maximum;
    const absolute = scaleConfig.threshold;
    const fMin = Math.max(1e-12, Number.isFinite(absolute) ? absolute : fMax * 1e-4);
    function ratioFor(value, fuel) {
      const effective = valueFor(value, fuel);
      if (!log) return fMax > 0 ? Math.min(1, Math.max(0, effective / fMax)) : 0;
      if (fMax <= fMin) return .5;
      const bounded = Math.max(fMin, Math.min(fMax, effective));
      return (Math.log10(bounded) - Math.log10(fMin)) / (Math.log10(fMax) - Math.log10(fMin));
    }
    function widthFor(value, fuel) {
      if (!(value > 0)) return log ? wMin : 0;
      return wMin + (wMax - wMin) * ratioFor(value, fuel);
    }
    const sampleWidth = value => normalized ? widthFor(value, 1) : widthFor(value);
    return { fMin, fMax, normalized, widthFor, sampleWidth, ratioFor };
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
    const left = svgElement("g", { "data-evidence-layer": 0 });
    const renderOptions = { ...options, isComparison: !!comparison };
    const graph = drawPanel(left, options.caseData, result, renderOptions, max, palette, layout);
    svg.append(left);
    if (comparison) {
      const right = svgElement("g", { transform: `translate(${WIDTH} 0)`, "data-evidence-layer": 1 });
      drawPanel(right, comparison.caseData, comparison.result, {
        ...renderOptions,
        onSpecies: options.onSpecies ? id => options.onSpecies(id, 1) : null,
        onReaction: options.onReaction ? id => options.onReaction(id, 1) : null,
      }, max, palette, layout);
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
    const progress = normalizePhase(phase);
    for (const pulse of svg.querySelectorAll("[data-flow-pulse]")) {
      pulse.setAttribute("stroke-dashoffset", -progress * Number(pulse.getAttribute("data-flow-period")));
    }
    for (const ring of svg.querySelectorAll("[data-fuel-pulse]")) {
      ring.setAttribute("r", Number(ring.getAttribute("data-fuel-pulse")) * (1 + 1.2 * progress));
      ring.setAttribute("opacity", .8 * (1 - progress));
    }
    for (const ember of svg.querySelectorAll("[data-ember]")) placeEmber(ember, progress);
    if (svg.getAttribute("data-stage3d") === null && !svg.querySelector("[data-cascade-badge]")) {
      updateBackground(svg, { phase: progress });
    }
  }

  function placeEmber(ember, phase) {
    const offset = Number(ember.getAttribute("data-ember-offset"));
    const progress = (phase + offset) % 1;
    ember.setAttribute("cx", Number(ember.getAttribute("data-ember-x")) + 10 * Math.sin(2 * Math.PI * (progress + offset)));
    ember.setAttribute("cy", HEIGHT * (.98 - .5 * progress));
    ember.setAttribute("opacity", Number(ember.getAttribute("data-ember-opacity")) * Math.sin(Math.PI * progress));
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
    const start = orbBoundary(source, c1);
    const end = orbBoundary(target, c2);
    return {
      points: [start, c1, c2, end], isBackEdge,
      d: `M${start.x} ${start.y} C${c1.x} ${c1.y} ${c2.x} ${c2.y} ${end.x} ${end.y}`,
    };
  }

  function orbBoundary(point, target) {
    const distance = Math.hypot(target.x - point.x, target.y - point.y);
    if (!distance) return point;
    const ratio = (point.orbRadius + 2) / distance;
    return { x: point.x + (target.x - point.x) * ratio, y: point.y + (target.y - point.y) * ratio };
  }

  function routedElementCurve(source, target, route, paired) {
    if (!route?.length) return elementCurve(source, target, paired);
    const inner = route.slice(1, -1);
    const points = [orbBoundary(source, inner[0] ?? target), ...inner, orbBoundary(target, inner.at(-1) ?? source)];
    return {
      points,
      polyline: true,
      isBackEdge: target.layer <= source.layer,
      d: points.map(({ x, y }, index) => `${index ? "L" : "M"}${x} ${y}`).join(" "),
    };
  }

  function curvePoint(points, t, polyline = false) {
    if (polyline) {
      const lengths = points.slice(1).map((point, i) => Math.hypot(point.x - points[i].x, point.y - points[i].y));
      let distance = t * lengths.reduce((sum, length) => sum + length, 0);
      let index = 0;
      while (index < lengths.length - 1 && distance > lengths[index]) distance -= lengths[index++];
      const a = points[index], b = points[index + 1];
      const local = distance / (lengths[index] || 1);
      return { x: a.x + local * (b.x - a.x), y: a.y + local * (b.y - a.y), angle: Math.atan2(b.y - a.y, b.x - a.x) * 180 / Math.PI };
    }
    const [a, b, c, d] = points;
    const m = 1 - t;
    const coordinate = key => m ** 3 * a[key] + 3 * m ** 2 * t * b[key] + 3 * m * t ** 2 * c[key] + t ** 3 * d[key];
    const tangent = key => m ** 2 * (b[key] - a[key]) + 2 * m * t * (c[key] - b[key]) + t ** 2 * (d[key] - c[key]);
    return { x: coordinate("x"), y: coordinate("y"), angle: Math.atan2(tangent("y"), tangent("x")) * 180 / Math.PI };
  }

  function flowArrow(group, color, prominent) {
    const arrow = svgElement("path", {
      d: prominent ? "M-5 -3.5 L5 0 -5 3.5Z" : "M-4 -3 L4 0 -4 3Z",
      fill: color, "data-flow-arrow": "", "pointer-events": "none",
    });
    group.append(arrow);
    return arrow;
  }


  function gradient(defs, tag, id, attributes, stops) {
    if (defs.querySelector("#" + id)) return "url(#" + id + ")";
    const element = svgElement(tag, { id, ...attributes });
    for (const [offset, color, opacity] of stops) {
      element.append(svgElement("stop", { offset, "stop-color": color, "stop-opacity": opacity }));
    }
    defs.append(element);
    return "url(#" + id + ")";
  }

  // Each plume defines its x fraction, width, height, lean, reveal threshold,
  // and whether a distinct blue root can be seen.
  const flamePlumes = [
    [.01, 110, 190, -.35, .73, false],
    [.08, 90, 135, .26, .17, false],
    [.14, 118, 125, -.18, 0, true],
    [.19, 105, 63, .44, 0, false],
    [.28, 113, 103, .20, .09, false],
    [.36, 99, 60, -.28, .27, false],
    [.45, 128, 78, .38, .51, false],
    [.52, 72, 61, -.43, .58, false],
    [.69, 132, 75, .24, .65, false],
    [.77, 120, 104, -.48, .73, true],
    [.90, 143, 149, .12, .80, false],
    [.98, 104, 205, -.37, .85, true],
  ];

  function flameTongue(turn, curl, shoulder) {
    const twist = turn * .52 + curl;
    return `M-.58 0
      C-.65 -.17 ${-.46 + shoulder} -.22 ${twist - .34} -.43
      C${twist - .44} -.64 ${turn - .07} -.77 ${turn} -1
      C${turn + .04} -.82 ${twist + .31} -.74 ${twist + .22} -.58
      C${twist + .13} -.43 ${.35 + shoulder} -.34 ${.37 + curl} -.22
      C.50 -.16 .45 -.05 .58 0 Z`;
  }

  function paintFlame(group, { phase = .16, progress = 1, step, reducedMotion } = {}) {
    const still = reducedMotion ?? (group.getAttribute("data-flame-still") === "true");
    const revealed = Math.max(0, Math.min(1, progress));
    const spread = step === 0 ? 0 : revealed;
    const time = still ? .16 : normalizePhase(phase);
    group.setAttribute("data-flame-still", String(still));
    group.setAttribute("data-flame-progress", revealed);
    const angle = 2 * Math.PI * time;
    for (const [index, plume] of Array.from(group.querySelectorAll("[data-flame-plume]")).entries()) {
      const [x, width, height, lean, startsAt, hasRoot] = flamePlumes[index];
      const reveal = startsAt === 0 ? .76 + .24 * spread : Math.min(1, Math.max(0, (spread - startsAt) / .15));
      plume.setAttribute("opacity", reveal * reveal * (3 - 2 * reveal));
      if (!reveal) continue;
      const wave = angle + index * 2.43;
      const turn = lean + .16 * Math.sin(wave) + .06 * Math.sin(2 * wave);
      const curl = .13 * Math.cos(wave + .45);
      const direction = index % 3 === 1 ? -1 : 1;
      const shoulder = .13 * Math.cos(index * 1.75);
      const lift = .80 + .12 * spread + .13 * Math.sin(wave - .6);
      plume.setAttribute("transform", `translate(${WIDTH * x} ${HEIGHT - 5}) scale(${direction * width} ${height * lift})`);
      const [outer, veil, core, root] = plume.children;
      outer.setAttribute("d", flameTongue(turn, curl, shoulder));
      veil.setAttribute("d", flameTongue(turn - .28 * direction, curl - .16, -shoulder));
      core.setAttribute("d", flameTongue(-.52 * turn, .7 * curl, shoulder));
      if (hasRoot) root.setAttribute("d", flameTongue(.43 * turn, .3 * curl, -shoulder));
    }
    for (const [index, ember] of Array.from(group.querySelectorAll("[data-flame-ember]")).entries()) {
      const plumeIndex = [2, 3, 1, 4, 6, 8, 10, 11, 11][index];
      const [x, , height, , startsAt] = flamePlumes[plumeIndex];
      const strength = startsAt === 0 ? 1 : Math.min(1, Math.max(0, (spread - startsAt) / .15));
      const ascent = (time + index * .381966) % 1;
      const drift = 13 * Math.sin(angle + index * 2.12) * ascent;
      ember.setAttribute("cx", WIDTH * x + (index % 3 - 1) * 26 + drift);
      ember.setAttribute("cy", HEIGHT - 27 - ascent * (50 + .65 * height));
      ember.setAttribute("opacity", strength * .46 * Math.sin(Math.PI * ascent) ** 2);
    }
  }

  function updateBackground(panel, motion = {}) {
    for (const group of panel.querySelectorAll("[data-flame-background]")) {
      paintFlame(group, {
        progress: Number(group.getAttribute("data-flame-progress")),
        reducedMotion: motionPreference?.matches,
        ...motion,
      });
    }
  }

  function drawFlame(panel, defs, prefix, motion) {
    const warm = (name, stops) => gradient(defs, "linearGradient", prefix + name, { x2: "0%", y2: "100%" }, stops);
    const plume = warm("-plume", [
      ["0%", "#f15118", 0], ["18%", "#f44417", .13], ["53%", "#ff6b2a", .57],
      ["74%", "#ffab43", .65], ["93%", "#a7351b", .21], ["100%", "#833719", 0],
    ]);
    const veil = warm("-veil", [
      ["0%", "#ff2f17", 0], ["29%", "#ff6529", .22], ["64%", "#ff9d3b", .35], ["100%", "#ff4b22", 0],
    ]);
    const core = warm("-core", [
      ["0%", "#ff9b27", 0], ["35%", "#ff8621", .26], ["61%", "#ffb551", .75],
      ["78%", "#ffd28a", .79], ["100%", "#eb7249", 0],
    ]);
    const root = warm("-root", [
      ["0%", "#345cff", 0], ["52%", "#4165ff", .36], ["79%", "#76a9ff", .78], ["100%", "#3652dc", 0],
    ]);
    const bloom = gradient(defs, "radialGradient", prefix + "-flame-bloom", {}, [
      ["0%", "#ff721e", .25], ["45%", "#ff6a24", .13], ["100%", "#e44a21", 0],
    ]);
    const blurId = prefix + "-flame-soften";
    const blur = svgElement("filter", { id: blurId, x: "-25%", y: "-15%", width: "150%", height: "130%" });
    blur.append(svgElement("feGaussianBlur", { stdDeviation: .023 }));
    defs.append(blur);
    const soften = `url(#${blurId})`;
    const clipId = prefix + "-flame-clip";
    const clip = svgElement("clipPath", { id: clipId });
    clip.append(svgElement("rect", { width: WIDTH, height: HEIGHT }));
    defs.append(clip);
    const flames = svgElement("g", {
      "data-flame-background": "", "clip-path": `url(#${clipId})`, "pointer-events": "none", "aria-hidden": "true",
    });
    for (const [index, [, , , lean, startsAt, hasRoot]] of flamePlumes.entries()) {
      const group = svgElement("g", { "data-flame-plume": "" });
      group.append(
        svgElement("path", { fill: plume, filter: soften }),
        svgElement("path", {
          fill: veil, filter: soften, transform: `translate(${-.48 * lean} -.03) scale(${.56 + index % 4 * .08} ${.81 + index % 3 * .17})`,
        }),
        svgElement("path", {
          fill: core, filter: soften, transform: `translate(${.42 * lean} -.07) scale(${.38 + index % 3 * .09} ${.56 + index % 4 * .045})`,
        }),
      );
      if (hasRoot) group.append(svgElement("path", {
        fill: root, filter: soften,
        transform: startsAt === 0 ? "translate(.02 -.24) scale(.45 .40)" : "translate(.06 -.10) scale(.59 .29)",
      }));
      if (index % 2 === 0) group.append(svgElement("ellipse", {
        cx: 0, cy: -.22, rx: .82, ry: .51, fill: bloom,
      }));
      flames.append(group);
    }
    for (let index = 0; index < 9; index++) {
      flames.append(svgElement("circle", { r: .65 + index % 3 * .27, fill: "#ffb765", "data-flame-ember": "" }));
    }
    paintFlame(flames, motion);
    panel.append(flames);
  }

  function drawBackground(panel, theme, phase, defs, prefix, reducedMotion, motion = {}) {
    const palette = backgroundThemes[theme];
    const backdrop = (fill, attributes = {}) => panel.append(svgElement("rect", { width: WIDTH, height: HEIGHT, fill, ...attributes }));
    backdrop(palette.bg, { "data-stage-background": theme });
    const radial = (name, attrs, stops) => gradient(defs, "radialGradient", prefix + name, attrs, stops);
    if (theme === "flame") {
      backdrop(gradient(defs, "linearGradient", prefix + "-burn", { x2: "0%", y2: "100%" }, [
        ["0%", "#080b16"], ["45%", "#0d101a"], ["71%", "#151015"], ["93%", "#2b1414"], ["100%", "#0d142a"],
      ]));
      backdrop(radial("-smoke", { cx: "50%", cy: "115%", r: "81%" }, [
        ["0%", "#9b2f18", .35], ["53%", "#512b31", .16], ["100%", "#1d213d", 0],
      ]));
    } else if (theme === "paper" || theme === "ember") {
      const warm = palette.light ? [["0%", "#ffc993", .55], ["50%", "#ffe2c4", .25], ["100%", "#ffe2c4", 0]]
        : [["0%", "#ff6a1a", .30], ["45%", "#9a300a", .12], ["100%", "#9a300a", 0]];
      backdrop(radial("-warmth", { cx: palette.light ? "55%" : "50%", cy: palette.light ? "120%" : "118%", r: palette.light ? "85%" : "80%" }, warm));
    }
    if (!palette.light) backdrop(radial("-vignette", {}, [["55%", "#000", 0], ["100%", "#000", .5]]));
    if (theme === "flame") {
      drawFlame(panel, defs, prefix, { phase, reducedMotion, ...motion });
      backdrop(gradient(defs, "linearGradient", prefix + "-flame-legend-shade", { x2: "0%", y2: "100%" }, [
        ["0%", "#090b13", 0], ["89%", "#090b13", 0], ["93%", "#090b13", .34], ["97%", "#090b13", .83], ["100%", "#090b13", .98],
      ]), { "pointer-events": "none" });
    }
    if (theme === "ember" && !reducedMotion) {
      const random = (i, k) => {
        const value = Math.sin(12.9898 * i + 78.233 * k) * 43758.5453;
        return value - Math.floor(value);
      };
      for (let i = 0; i < 18; i++) {
        const ember = svgElement("circle", {
          r: .7 + 1.2 * random(i, 1), fill: "#ffb36b", "data-ember": "",
          "data-ember-x": 18 + (WIDTH - 36) * random(i, 2),
          "data-ember-offset": random(i, 3), "data-ember-opacity": .12 + .18 * random(i, 4),
        });
        placeEmber(ember, phase);
        panel.append(ember);
      }
    }
  }

  function roundedRoute(points) {
    const first = points[0], last = points.at(-1);
    let route = "M" + first.x + " " + first.y;
    for (let i = 1; i < points.length - 1; i++) {
      const at = points[i];
      const near = point => {
        const distance = Math.hypot(at.x - point.x, at.y - point.y);
        const ratio = Math.min(.24, 6 / (distance || 1));
        return { x: at.x + (point.x - at.x) * ratio, y: at.y + (point.y - at.y) * ratio };
      };
      const a = near(points[i - 1]), b = near(points[i + 1]);
      route += " L" + a.x + " " + a.y + " Q" + at.x + " " + at.y + " " + b.x + " " + b.y;
    }
    return route + " L" + last.x + " " + last.y;
  }

  function drawFlowTube(group, curve, style) {
    const { width, ratio, sourceFamily, targetFamily, palette, phase, isPrimary, defs, gradientId, source, target } = style;
    const [sourceColor, , sourceDark] = families[sourceFamily];
    const [targetColor, targetLight, targetDark] = families[targetFamily];
    const pulseColor = palette.light ? targetColor : targetLight;
    const base = { d: curve.d, fill: "none", "stroke-linecap": "round", "stroke-linejoin": "round" };
    if (width > 0) {
      const color = gradient(defs, "linearGradient", gradientId, {
        gradientUnits: "userSpaceOnUse", x1: source.x, y1: source.y, x2: target.x, y2: target.y,
      }, palette.light && !isPrimary
        ? [["0%", sourceDark], ["100%", targetDark]]
        : [["0%", sourceColor], ["100%", targetColor]]);
      if (isPrimary) group.append(svgElement("path", { ...base, stroke: palette.glow, "stroke-width": width + 6, opacity: .16 }));
      group.append(svgElement("path", {
        ...base, stroke: color, "stroke-width": width, opacity: palette.light ? .38 : .28 + .30 * ratio,
        "data-edge-base": "", class: "element-flow-base",
      }));
      if (!palette.light) group.append(svgElement("path", {
        ...base, stroke: "#fff", "stroke-width": Math.max(.8, .28 * width), opacity: .16, "pointer-events": "none",
      }));
      const period = Math.round(52 - 34 * Math.sqrt(ratio));
      const dash = Math.max(4, Math.min(12, width * .75));
      group.append(svgElement("path", {
        ...base, stroke: pulseColor, "stroke-width": Math.max(1.2, .42 * width),
        "stroke-dasharray": dash + " " + (period - dash), "stroke-dashoffset": -phase * period,
        opacity: isPrimary ? .96 : .73, "data-flow-pulse": "", "data-flow-period": period,
        "pointer-events": "none",
      }));
    }
    group.append(svgElement("path", { ...base, stroke: "transparent", "stroke-width": Math.max(16, width + 8) }));
    return palette.light ? families[targetFamily][2] : targetLight;
  }

  function edgePercentLabel(group, curve, label, width, primary, palette, occupied) {
    const size = { width: [...label].length * 6.4 + 8, height: 17 };
    const pointAt = value => curvePoint(curve.points, value, curve.polyline);
    let chosen;
    for (const extra of [0, -16, 16, -32, 32, -48, 48, -70, 70]) {
      for (const t of [.34, .50, .24, .66, .15, .80]) {
        const point = pointAt(t);
        const angle = point.angle * Math.PI / 180;
        const shift = width / 2 + 5 + extra;
        const candidate = { ...size, x: point.x + Math.sin(angle) * shift, y: point.y - Math.cos(angle) * shift };
        if (candidate.x - size.width / 2 < 5 || candidate.x + size.width / 2 > WIDTH - 5
            || candidate.y < 65 || candidate.y > HEIGHT - 45) continue;
        if (occupied.some(box => Math.abs(candidate.x - box.x) < (box.width + size.width) / 2
            && Math.abs(candidate.y - box.y) < (box.height + size.height) / 2)) continue;
        chosen = candidate;
        break;
      }
      if (chosen) break;
    }
    const position = chosen ?? { ...pointAt(.5), ...size };
    occupied.push(position);
    group.append(svgText(position.x, position.y, label, {
      fill: primary ? palette.primary : palette.muted, stroke: palette.outline,
      "stroke-width": 3, "paint-order": "stroke", "text-anchor": "middle", "dominant-baseline": "central",
      "font-size": 10.5, "font-weight": primary ? 700 : 500, "data-edge-percent": "", "pointer-events": "none",
    }));
  }

  function drawElementEdge(edge, context) {
    const { graph, positions, edgeRoutes, pairKeys, primaryKeys, companionKeys, scale, palette, options,
      nodeFamilies, occupied, labels, defs, prefix, edgeIndex } = context;
    const source = positions.get(edge.src), target = positions.get(edge.dst);
    if (!source || !target) return null;
    const key = edge.src + "->" + edge.dst;
    const selected = options.selectedEdgeKey === key;
    const isPrimary = primaryKeys.has(key);
    const width = edge.value > 0 ? scale.widthFor(edge.value, graph.fuel_element_consumption) : 0;
    const ratio = edge.value > 0 ? scale.ratioFor(edge.value, graph.fuel_element_consumption) : 0;
    const curve = routedElementCurve(source, target, edgeRoutes?.get(key), pairKeys.has(edge.dst + "->" + edge.src));
    if (curve.polyline) curve.d = roundedRoute(curve.points);
    const description = edge.src + " → " + edge.dst + " · " + formatNumber(edge.value) + " " + graph.unit
      + " · " + percent(edge.share_of_src_out) + (edge.is_cycle_backref ? " · 回指" : "");
    const group = svgElement("g", {
      "data-edge-key": key, "data-back-edge": curve.isBackEdge ? "true" : undefined,
      "data-trace-backref": edge.is_cycle_backref ? "true" : undefined,
      "data-primary-path": isPrimary ? "true" : undefined, "data-nonprimary": primaryKeys.size && !isPrimary ? "" : undefined,
      "aria-label": description, class: "element-edge",
      opacity: selected || isPrimary ? 1 : primaryKeys.size || options.selectedEdgeKey ? (palette.light ? .72 : .56) : curve.isBackEdge ? .55 : .82,
    });
    group.append(svgElement("title", {}, description));
    const arrowColor = drawFlowTube(group, curve, {
      width, ratio, sourceFamily: nodeFamilies.get(edge.src) ?? "c1", targetFamily: nodeFamilies.get(edge.dst) ?? "c1",
      palette, phase: normalizePhase(options.phase ?? 0), isPrimary, defs, gradientId: prefix + "-edge-" + edgeIndex, source, target,
    });
    const arrow = flowArrow(group, arrowColor, palette.light);
    const position = curvePoint(curve.points, .56, curve.polyline);
    arrow.setAttribute("transform", "translate(" + position.x + " " + position.y + ") rotate(" + position.angle + ")");
    const percentage = options.scene.show_percentages && edge.share_of_src_out >= .01;
    const companion = edge.primary_companion;
    if (percentage) {
      const text = percent(edge.share_of_src_out);
      const combined = companion && (isPrimary || selected || companionKeys.has(key)) ? text + " · +" + formatFormula(companion) : text;
      const label = svgElement("g", { "data-edge-label-key": key, "aria-hidden": "true" });
      edgePercentLabel(label, curve, combined, width, isPrimary, palette, occupied);
      if (companion && combined === text) {
        const item = label.firstElementChild;
        group.addEventListener("mouseenter", () => { item.textContent = text + " · +" + formatFormula(companion); });
        group.addEventListener("mouseleave", () => { item.textContent = text; });
      }
      labels.append(label);
    }
    if (edge.is_cycle_backref) {
      group.append(svgText(position.x, position.y + 15, "回指", {
        fill: palette.muted, stroke: palette.outline, "stroke-width": 3,
        "paint-order": "stroke", "text-anchor": "middle", "font-size": 11, "pointer-events": "none",
      }));
    }
    if (options.onEdgeSelect) {
      group.setAttribute("aria-pressed", selected);
      bindActivate(group, () => options.onEdgeSelect(key));
    }
    if (options.cascade && edge.value > 0) {
      group.dataset.cascadeFrom = source.layer;
      group.dataset.cascadeTo = target.layer;
      group.dataset.cascadeOpacity = group.getAttribute("opacity");
      if (!curve.isBackEdge && source.layer < target.layer) {
        const id = prefix + "-reveal-" + edgeIndex;
        const mask = svgElement("mask", { id, maskUnits: "userSpaceOnUse", x: 0, y: 0, width: WIDTH, height: HEIGHT });
        mask.append(svgElement("path", { d: curve.d, pathLength: 100, fill: "none", stroke: "white",
          "stroke-width": width + 14, "stroke-dasharray": "100 100", "data-cascade-mask": id }));
        defs.append(mask);
        group.dataset.cascadeMaskId = id;
      }
    }
    return group;
  }

  function updateCascadePhase(svg, phase, totalLayers) {
    const layerCount = Math.max(1, totalLayers);
    const revealEnd = .75;
    const step = revealEnd / layerCount;
    const fade = step * .35;
    const clamp = value => Math.max(0, Math.min(1, value));
    const position = normalizePhase(phase);
    const active = Math.min(layerCount, Math.floor(position / step) + 1);
    updateBackground(svg, { phase: position, progress: layerCount === 1 ? 0 : (active - 1) / (layerCount - 1) });
    const badge = svg.querySelector("[data-cascade-badge]");
    if (badge) badge.textContent = `第 ${active}/${layerCount} 层 · 叙事顺序，非物理时间`;
    for (const node of svg.querySelectorAll("[data-layer]")) {
      const layer = Number(node.dataset.layer);
      const alpha = layer === 0 ? 1 : clamp((position - layer * step) / fade);
      node.setAttribute("opacity", alpha);
      node.setAttribute("visibility", alpha > 0 ? "visible" : "hidden");
    }
    const labels = new Map(Array.from(svg.querySelectorAll("[data-edge-label-key]"), node => [node.dataset.edgeLabelKey, node]));
    for (const edge of svg.querySelectorAll("[data-cascade-from]")) {
      const from = Number(edge.dataset.cascadeFrom), to = Number(edge.dataset.cascadeTo);
      const maskId = edge.dataset.cascadeMaskId;
      const progress = maskId ? clamp((position - from * step) / ((to - from) * step)) : clamp((position - revealEnd) / fade);
      edge.setAttribute("opacity", progress > 0 ? Number(edge.dataset.cascadeOpacity) * (maskId ? 1 : progress) : 0);
      edge.setAttribute("visibility", progress > 0 ? "visible" : "hidden");
      if (maskId) {
        const maskPath = svg.querySelector(`[data-cascade-mask="${maskId}"]`);
        maskPath.setAttribute("stroke-dashoffset", (1 - progress) * 100);
        if (progress < 1) edge.setAttribute("mask", `url(#${maskId})`);
        else edge.removeAttribute("mask");
      }
      const label = labels.get(edge.dataset.edgeKey);
      if (label) label.setAttribute("visibility", (maskId ? progress === 1 : progress > 0) ? "visible" : "hidden");
    }
  }

  function drawSpeciesOrb(group, style) {
    const { family, radius, palette, phase, isPrimary, defs, prefix, isFocus, label } = style;
    const [color, light, dark] = families[family];
    const glow = gradient(defs, "radialGradient", prefix + "-glow-" + family, {}, [["0%", color, .55], ["100%", color, 0]]);
    const orb = gradient(defs, "radialGradient", prefix + "-orb-" + family, { cx: "36%", cy: "30%", r: "72%" }, [
      ["0%", "#fff", .95], ["22%", light], ["62%", color], ["100%", dark],
    ]);
    const ring = (r, stroke, width, opacity, attributes = {}) => svgElement("circle", {
      r, fill: "none", stroke, "stroke-width": width, opacity, ...attributes,
    });
    group.append(
      svgElement("circle", { r: radius * 2.1, fill: glow, opacity: palette.light ? .33 : isPrimary ? .62 : .32, "pointer-events": "none" }),
      svgElement("circle", { r: radius, fill: orb, "data-species-orb": "", "data-species-family": family }),
      ring(radius - .5, light, .8, .55, { "pointer-events": "none" }),
    );
    if (family === "fuel") group.append(ring(radius * (1 + 1.2 * phase), color, 1.2, .8 * (1 - phase), {
      "data-fuel-pulse": radius, "pointer-events": "none",
    }));
    if (family === "end") group.append(ring(radius + 5, color, 1.4, .85), ring(radius + 9, color, 1, .35));
    if (isPrimary) group.append(ring(radius + 4, palette.glow, 1.4, .85, { "pointer-events": "none" }));
    if (isFocus) group.append(ring(radius + 7, palette.muted, .8, .54, { "pointer-events": "none" }));
    group.append(svgText(0, radius + 15, formatFormula(label), {
      fill: isPrimary ? palette.text : palette.muted, stroke: palette.outline, "stroke-width": 4,
      "paint-order": "stroke", "font-size": isPrimary ? 14 : 12.5, "font-weight": isPrimary ? 700 : 600,
      "text-anchor": "middle",
    }));
  }

  function drawElementNode(node, position, palette, options) {
    const { scene, graph, throughMax, primaryNodes, nodeFamilies, defs, prefix } = options;
    const selection = scene.selection ?? scene;
    const label = scene.labels?.[node.id] ?? node.label ?? node.id;
    const radius = orbRadius(node, throughMax);
    const group = svgElement("g", {
      transform: "translate(" + position.x + " " + position.y + ")", "data-node-id": node.id, "data-layer": position.layer,
      "data-trace-depth": position.traceDepth,
      "aria-label": "物种 " + (node.label ?? node.id), class: "graph-node species element-species",
    });
    group.append(svgElement("title", {}, (node.label ?? node.id) + " · " + formatNumber(throughput(node)) + " " + graph.unit));
    drawSpeciesOrb(group, {
      family: nodeFamilies.get(node.id), radius, palette, phase: normalizePhase(options.phase ?? 0),
      isPrimary: primaryNodes.has(node.id), isFocus: selection.focus_species === node.id, defs, prefix, label,
    });
    const select = options.onSpeciesSelect ? () => options.onSpeciesSelect(node.id) : null;
    const move = options.onMove ? next => options.onMove(node.id, next) : null;
    if (select && move) bindDrag(group, position, { select, move });
    else if (select) bindActivate(group, select);
    return group;
  }

  function orbRadius(node, maximum) {
    const ratio = maximum > 0 ? Math.min(1, throughput(node) / maximum) : 0;
    return 7 + 13 * Math.sqrt(ratio);
  }

  function elementLegend(panel, graph, scale, palette) {
    for (const [index, fraction] of [1, .5, .1].entries()) {
      const x = 24 + index * 171;
      const amount = scale.fMax * fraction;
      const label = scale.normalized ? percent(amount) : formatNumber(amount) + " " + graph.unit;
      panel.append(
        svgElement("path", { d: "M" + x + " 626h28", fill: "none", stroke: palette.glow,
          "stroke-width": scale.sampleWidth(amount), "stroke-linecap": "round", "data-scale-sample": amount }),
        svgText(x + 40, 630, label, { fill: palette.muted, "font-size": 11, "data-scale-label": "" }),
      );
    }
    panel.append(svgText(570, 630, "球越大，经过该物种的 " + graph.element + " 通量越大", { fill: palette.muted, "font-size": 10.5 }));
    for (const [index, [color, , , label]] of Object.values(families).entries()) {
      const x = 450 + index * 100;
      panel.append(svgElement("circle", { cx: x, cy: 607, r: 4, fill: color }),
        svgText(x + 8, 611, label, { fill: palette.muted, "font-size": 10.5 }));
    }
  }

  function drawElementPanel(panel, graph, layout, scale, palette, options) {
    const { theme, defs, prefix, throughMax } = options;
    drawBackground(panel, theme, normalizePhase(options.phase ?? 0), defs, prefix, motionPreference?.matches);
    const pairKeys = new Set(graph.edges.map(edge => edge.src + "->" + edge.dst));
    const ranked = [...graph.edges].sort((a, b) => b.value - a.value || compareIds(a.src, b.src) || compareIds(a.dst, b.dst));
    const primaryKeys = new Set(graph.primary_path?.found ? graph.primary_path.edge_keys : []);
    const primaryNodes = new Set(graph.primary_path?.found ? graph.primary_path.nodes : []);
    const companionKeys = new Set(ranked.slice(0, 8).map(edge => edge.src + "->" + edge.dst));
    const nodeFamilies = new Map(graph.nodes.map(node => [node.id, speciesFamily(node, graph, options.scene)]));
    const tubePositions = new Map(graph.nodes.flatMap(node => {
      const point = layout.positions.get(node.id);
      return point ? [[node.id, { ...point, orbRadius: orbRadius(node, throughMax) }]] : [];
    }));
    const occupied = graph.nodes.flatMap(node => {
      const point = layout.positions.get(node.id);
      if (!point) return [];
      const radius = orbRadius(node, throughMax);
      return [{ ...point, width: 2 * radius + 8, height: 2 * radius + 8 },
        { x: point.x, y: point.y + radius + 12, width: nodeSize(node.label || node.id, radius).width, height: 16 }];
    });
    const labels = svgElement("g", { "data-edge-labels": "", "pointer-events": "none" });
    const edgeGroups = ranked.map((edge, edgeIndex) => drawElementEdge(edge, {
      graph, positions: tubePositions, edgeRoutes: layout.edgeRoutes, pairKeys, primaryKeys, companionKeys, scale, palette,
      options, nodeFamilies, occupied, labels, defs, prefix, edgeIndex,
    })).filter(Boolean);
    panel.append(...edgeGroups.reverse());
    for (const node of graph.nodes) {
      const position = layout.positions.get(node.id);
      if (position) panel.append(drawElementNode(node, position, palette, { ...options, graph, primaryNodes, nodeFamilies }));
    }
    panel.append(labels);
    const banner = options.conditionBanner?.summary ?? [options.mechanismName, options.caseData?.label ?? graph.case_id].filter(Boolean).join(" · ");
    panel.append(svgText(20, 28, banner, {
      fill: palette.text, "font-size": 13, "font-weight": 650, "data-condition-banner": "",
      textLength: banner.length > 112 ? 940 : undefined, lengthAdjust: banner.length > 112 ? "spacingAndGlyphs" : undefined,
    }));
    const primary = graph.primary_path;
    const chain = primary?.found ? "主路径：" + primary.nodes.map(formatFormula).join(" → ") : primary?.diagnostic;
    if (chain) panel.append(svgText(20, 49, chain, { fill: palette.muted, "font-size": 11.5, "data-primary-chain": "" }));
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
    const theme = options.scene.background ?? (options.scene.theme === "light" ? "paper" : "flame");
    const palette = backgroundThemes[theme] ?? backgroundThemes.flame;
    const rule = options.scene.selection ?? options.scene;
    const scale = options.sharedScale ?? computeSharedScale(graphs, {
      mode: options.scene.scale?.mode ?? "linear", maximum: options.scene.scale?.maximum,
      threshold: rule.threshold_mode === "absolute" ? rule.threshold : undefined,
    });
    const throughMax = Math.max(0, ...graphs.flatMap(item => item.nodes.map(throughput)));
    svg.replaceChildren();
    svg.setAttribute("data-graph", "element");
    svg.setAttribute("viewBox", reference ? "0 0 " + (WIDTH * 2) + " " + (HEIGHT + 20) : "0 0 " + WIDTH + " " + HEIGHT);
    svg.setAttribute("font-family", "Segoe UI, Microsoft YaHei UI, PingFang SC, sans-serif");
    const defs = svgElement("defs");
    svg.append(
      svgElement("title", {}, graph.element + " 元素通量网络"),
      svgElement("desc", {}, "流带方向和线宽表示元素转移方向和通量。"
        + (theme === "flame" ? "背景火焰为舞台效果，与工况及放热率无关。" : "")),
      defs,
    );
    const left = svgElement("g", { "data-evidence-layer": 0 });
    drawElementPanel(left, current, layout, scale, palette, { ...options, theme, defs, prefix: "left", throughMax });
    svg.append(left);
    if (options.cascade && !reference) {
      const layerCount = Math.max(1, ...Array.from(layout.positions.values(), position => position.layer + 1));
      svg.append(svgElement("rect", { x: 691, y: 553, width: 264, height: 31, rx: 7, fill: palette.bg, stroke: palette.grid }));
      svg.append(svgText(943, 573, "", {
        fill: palette.text, "font-size": 13, "text-anchor": "end", "data-cascade-badge": "", "data-cascade-layers": layerCount,
      }));
      updateCascadePhase(svg, options.phase ?? 0, layerCount);
    }
    if (reference) {
      const right = svgElement("g", { transform: "translate(" + WIDTH + " 0)", "data-evidence-layer": 1 });
      drawElementPanel(right, reference, layout, scale, palette, {
        ...options, theme, defs, prefix: "right", throughMax, caseData: comparison.caseData,
        representative: comparison.representative, conditionBanner: comparison.conditionBanner,
        onSpeciesSelect: options.onSpeciesSelect ? id => options.onSpeciesSelect(id, 1) : null,
        onEdgeSelect: options.onEdgeSelect ? key => options.onEdgeSelect(key, 1) : null,
      });
      const bannerA = options.conditionBanner, bannerB = comparison.conditionBanner;
      const differences = [["temperature", "温度"], ["pressure", "压力"], ["residence_time", "停留时间"],
        ["equivalence_ratio", "当量比"], ["mixture", "混合气"]].flatMap(([key, label]) => (
        bannerA?.[key] && bannerB?.[key] && bannerA[key] !== bannerB[key] ? [label + " " + bannerA[key] + " vs " + bannerB[key]] : []
      ));
      svg.append(
        right,
        svgElement("path", { d: "M" + WIDTH + " 0V" + HEIGHT, stroke: palette.grid }),
        svgElement("rect", { y: HEIGHT, width: WIDTH * 2, height: 20, fill: palette.bg }),
        svgText(WIDTH, HEIGHT + 14, differences.length ? "对照参数：" + differences.join(" · ") + " · 同布局 · 同尺度" : "同布局 · 同尺度",
          { fill: palette.muted, "font-size": 13, "text-anchor": "middle", "data-comparison-conditions": "" }),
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
    renderGraph, renderElementGraph, updateFlowPhase, updateCascadePhase, svgElement, formatNumber, percent, computeLayeredLayout, computeSharedScale,
    formatFormula, speciesFamily, drawSpeciesOrb, drawFlowTube,
    stagePresentation: { drawBackground, updateBackground, backgroundThemes, orbRadius, elementLegend },
  };
  if (typeof window !== "undefined") window.ReactionMap = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})();
