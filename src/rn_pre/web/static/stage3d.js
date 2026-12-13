(() => {
  "use strict";

  const WIDTH = 980, HEIGHT = 650, S = 108;
  const key = (a, b) => a + "->" + b;
  const limit = (value, min, max) => Math.max(min, Math.min(max, value));
  const swayYaw = (yaw, phase) => yaw + 10 * Math.sin(2 * Math.PI * phase);

  function project({ x, y, z = 0 }, yaw, pitch) {
    const X = (x - WIDTH / 2) / S, Y = (HEIGHT / 2 - y) / S;
    const a = yaw * Math.PI / 180, p = pitch * Math.PI / 180;
    const xr = X * Math.cos(a) + z * Math.sin(a), zr = -X * Math.sin(a) + z * Math.cos(a);
    return { x: WIDTH / 2 + xr * S, y: HEIGHT / 2 - S * (Y * Math.cos(p) + zr * Math.sin(p)),
      depth: zr * Math.cos(p) - Y * Math.sin(p) };
  }

  function geometry(a, b, camera, clearance = 0) {
    const lift = Math.max(0, b.layer - a.layer - 1);
    const arch = lift ? (0.35 + 0.3 * lift) * S : 0;
    return [
      a, { x: (2 * a.x + b.x) / 3, y: a.y - arch + clearance, z: a.z },
      { x: (a.x + 2 * b.x) / 3, y: b.y - arch + clearance, z: b.z }, b,
    ].map(point => project(point, camera.yaw, camera.pitch));
  }

  function onCurve([a, b, c, d], t) {
    const u = 1 - t;
    const value = axis => u ** 3 * a[axis] + 3 * u ** 2 * t * b[axis] + 3 * u * t ** 2 * c[axis] + t ** 3 * d[axis];
    const slope = axis => u ** 2 * (b[axis] - a[axis]) + 2 * u * t * (c[axis] - b[axis]) + t ** 2 * (d[axis] - c[axis]);
    return { x: value("x"), y: value("y"), angle: Math.atan2(slope("y"), slope("x")) };
  }

  function curveFromLayout(layout, edge, a, b, camera) {
    const points = layout.edgeRoutes?.get(key(edge.src, edge.dst));
    if (!points || points.length < 2) return null;
    const screen = points.map((point, i) => project({
      ...point, z: a.z + (b.z - a.z) * i / (points.length - 1),
    }, camera.yaw, camera.pitch));
    return screen.slice(1).map((end, i) => {
      const start = screen[i];
      return [start, { x: (2 * start.x + end.x) / 3, y: (2 * start.y + end.y) / 3 },
        { x: (start.x + 2 * end.x) / 3, y: (start.y + 2 * end.y) / 3 }, end];
    });
  }

  function along(segments, t) {
    const index = Math.min(segments.length - 1, Math.floor(t * segments.length));
    return onCurve(segments[index], t * segments.length - index);
  }

  function stageRoute(layout, edge, world, screen, camera) {
    const a = world.get(edge.src), b = world.get(edge.dst);
    const obstacles = [...screen].filter(([id]) => id !== edge.src && id !== edge.dst).map(([, point]) => point);
    const direct = [geometry(a, b, camera)];
    const fallback = curveFromLayout(layout, edge, a, b, camera);
    const count = route => obstacles.filter(box => pathHits(route, box)).length;
    let route = direct, collisions = count(direct);
    if (collisions && fallback) {
      const alternative = count(fallback);
      if (alternative < collisions) {
        route = fallback;
        collisions = alternative;
      }
    }
    for (const offset of [30, -30, 55, -55, 80, -80, 110, -110]) {
      if (!collisions) break;
      const alternative = [geometry(a, b, camera, offset)];
      const hits = count(alternative);
      if (hits < collisions) {
        route = alternative;
        collisions = hits;
      }
    }
    return route;
  }

  function pathHits(segments, box) {
    return segments.some(segment => {
      for (const [axis, size] of [["x", "width"], ["y", "height"]]) {
        const bounds = segment.map(point => point[axis]);
        if (Math.max(...bounds) < box[axis] - box[size] / 2 || Math.min(...bounds) > box[axis] + box[size] / 2) return false;
      }
      for (let i = 0; i <= 40; i++) {
        if (overlaps({ ...onCurve(segment, i / 40), width: 0, height: 0 }, box)) return true;
      }
      return false;
    });
  }

  function clipRoute(segments, startRadius, endRadius) {
    for (const [segment, index, toward, radius] of [
      [segments[0], 0, 1, startRadius], [segments.at(-1), 3, 2, endRadius],
    ]) {
      const a = segment[index], b = segment[toward];
      const distance = Math.hypot(b.x - a.x, b.y - a.y);
      const r = Math.min(.8, (radius + 2) / (distance || 1));
      segment[index] = { x: a.x + (b.x - a.x) * r, y: a.y + (b.y - a.y) * r };
    }
    return segments;
  }

  function overlaps(a, b) {
    return Math.abs(a.x - b.x) < (a.width + b.width) / 2 && Math.abs(a.y - b.y) < (a.height + b.height) / 2;
  }

  function clearance(graph, layout, depths, camera) {
    const world = new Map(graph.nodes.filter(node => layout.positions.has(node.id)).map(node => [
      node.id, { ...layout.positions.get(node.id), z: depths.get(node.id) ?? 0 },
    ]));
    const points = new Map([...world].map(([id, point]) => [
      id, { ...project(point, camera.yaw, camera.pitch), width: point.width ?? 44, height: point.height ?? 44 },
    ]));
    const main = new Set(graph.primary_path?.nodes ?? []);
    let blocked = 0, pierced = 0, crowded = 0, crossings = 0;
    const labels = [], paths = [];
    const ids = [...points.keys()];
    for (const [i, id] of ids.entries()) {
      for (const other of ids.slice(i + 1)) {
        if (overlaps(points.get(id), points.get(other)) && (main.has(id) || main.has(other))) blocked++;
      }
    }
    for (const edge of graph.edges) {
      if (!world.has(edge.src) || !world.has(edge.dst)) continue;
      const curve = stageRoute(layout, edge, world, points, camera);
      const samples = Array.from({ length: 13 }, (_, i) => along(curve, i / 12));
      for (const [id, box] of points) {
        if (id !== edge.src && id !== edge.dst && pathHits(curve, box)) pierced++;
      }
      if (edge.share_of_src_out >= .01) {
        const label = { ...along(curve, .5), width: 39, height: 13 };
        crowded += labels.filter(box => overlaps(box, label)).length;
        labels.push(label);
      }
      paths.push({ edge, samples });
    }
    const side = (a, b, point) => (b.x - a.x) * (point.y - a.y) - (b.y - a.y) * (point.x - a.x);
    for (const [i, { edge, samples }] of paths.entries()) {
      for (const other of paths.slice(i + 1)) {
        if ([edge.src, edge.dst].some(id => id === other.edge.src || id === other.edge.dst)) continue;
        const crosses = samples.slice(1).some((b, j) => {
          const a = samples[j];
          return other.samples.slice(1).some((d, k) => {
            const c = other.samples[k];
            return side(a, b, c) * side(a, b, d) < 0 && side(c, d, a) * side(c, d, b) < 0;
          });
        });
        if (crosses) crossings++;
      }
    }
    return [blocked, pierced, crowded, crossings];
  }

  function branchDepths(graph, layout, camera = { yaw: -22, pitch: 18 }) {
    const main = graph.primary_path?.nodes ?? [];
    const spine = new Set(main);
    const depths = new Map(graph.nodes.map(node => [node.id, 0]));
    const links = new Map(graph.nodes.filter(node => !spine.has(node.id)).map(node => [node.id, []]));
    const attached = new Set();
    for (const { src, dst, value } of graph.edges) {
      if (!(value > 0)) continue;
      if (links.has(src)) attached.add(src);
      if (links.has(dst)) attached.add(dst);
      if (links.has(src) && links.has(dst)) {
        links.get(src).push(dst);
        links.get(dst).push(src);
      }
    }
    const groups = [], seen = new Set();
    for (const id of [...attached].sort()) {
      if (seen.has(id)) continue;
      const group = [id];
      seen.add(id);
      for (const member of group) {
        for (const next of links.get(member)) {
          if (seen.has(next)) continue;
          group.push(next);
          seen.add(next);
        }
      }
      groups.push(group);
    }
    const branching = graph.nodes.some(node =>
      new Set(graph.edges.filter(edge => edge.src === node.id && edge.value > 0).map(edge => edge.dst)).size > 1
      || new Set(graph.edges.filter(edge => edge.dst === node.id && edge.value > 0).map(edge => edge.src)).size > 1);
    if (!groups.length || !branching) return { flat: true, depths };

    // Depth varies with the spine and within each connected branch.
    main.forEach((id, i) => depths.set(id, .24 * Math.sin(2 * Math.PI * i / Math.max(1, main.length - 1))));
    const positions = layout.positions;
    const centroidY = group => group.reduce((sum, id) => sum + (positions.get(id)?.y ?? HEIGHT / 2), 0) / group.length;
    groups.sort((a, b) => centroidY(a) - centroidY(b) || a[0].localeCompare(b[0]));
    let best;
    function offer(reverse, amplitude) {
      const candidate = new Map(depths);
      for (const [index, group] of groups.entries()) {
        const layers = group.map(id => positions.get(id)?.layer ?? 0);
        const first = Math.min(...layers), span = Math.max(...layers) - first;
        const band = groups.length === 1 ? 0 : 2 * index / (groups.length - 1) - 1;
        for (const [i, id] of group.entries()) {
          const position = positions.get(id);
          const progress = span ? 2 * (layers[i] - first) / span - 1 : 0;
          const side = limit(((position?.y ?? HEIGHT / 2) - HEIGHT / 2) / 175, -1, 1);
          candidate.set(id, reverse * amplitude * (groups.length === 1 ? .75 * side + .55 * progress : band + .25 * progress));
        }
      }
      const values = [...candidate.values()];
      if (Math.max(...values) - Math.min(...values) < .8) {
        const ordered = groups.flat().sort((a, b) => (positions.get(a)?.y ?? 0) - (positions.get(b)?.y ?? 0)
          || (positions.get(a)?.x ?? 0) - (positions.get(b)?.x ?? 0) || a.localeCompare(b));
        for (const [i, id] of ordered.entries()) {
          candidate.set(id, reverse * amplitude * (ordered.length === 1 ? 1 : 2 * i / (ordered.length - 1) - 1));
        }
      }
      const score = clearance(graph, layout, candidate, camera);
      const difference = best && score.findIndex((value, i) => value !== best.score[i]);
      if (!best || (difference >= 0 && score[difference] < best.score[difference])) best = { candidate, score };
    }
    for (const amplitude of [1.35, 1.06, .87]) {
      offer(1, amplitude);
      offer(-1, amplitude);
    }
    return { flat: false, depths: best.candidate };
  }

  function markerPositions(layers, layout, assignment, stage, expanded) {
    return layers.map((layer, index) => {
      let depth = (index - (layers.length - 1) / 2) * 1.2;
      if (stage.depth_mode === "element") depth = index * 1.4;
      const points = new Map();
      for (const node of layer.graph.nodes) {
        const point = layout.positions.get(node.id);
        if (!point) continue;
        const z = stage.depth_mode === "branch"
          ? (assignment.depths.get(node.id) || 0) * (1 + .32 * (expanded?.weight(node.id) ?? 0))
          : depth;
        points.set(node.id, { node, world: { ...point, z }, screen: project({ ...point, z }, stage.yaw, stage.pitch) });
      }
      return points;
    });
  }

  function branchMembers(graph, root) {
    const main = new Set(graph.primary_path?.nodes ?? []);
    const known = new Set([root]);
    const queue = [root];
    for (const id of queue) for (const edge of graph.edges) {
      if (edge.src !== id || main.has(edge.dst) || known.has(edge.dst)) continue;
      known.add(edge.dst);
      queue.push(edge.dst);
    }
    known.delete(root);
    return known;
  }

  function stageLine(element, parent, a, b, style) {
    const line = element("line", { x1: a.x, y1: a.y, x2: b.x, y2: b.y, ...style });
    parent.append(line);
    return line;
  }

  function linkElements(layers) {
    const reactions = graph => {
      const selected = new Map();
      for (const edge of graph.edges) for (const reaction of edge.reactions ?? []) {
        if (reaction.flux > (selected.get(reaction.reaction_id)?.flux ?? 0)) {
          selected.set(reaction.reaction_id, { key: key(edge.src, edge.dst), flux: reaction.flux });
        }
      }
      return selected;
    };
    if (layers.length < 2) return [];
    const left = reactions(layers[0].graph), right = reactions(layers[1].graph);
    return [...left].filter(([id]) => right.has(id)).map(([id, row]) => ({ id, a: row.key, b: right.get(id).key }));
  }

  const cascadeRevealEnd = .75;
  const cascadeActivationFraction = .25;
  const cascadeActivationDescription = `按各物种最强可达流入的 ${100 * cascadeActivationFraction}% 首次点亮，弱流待两端点亮后补连。`;

  function spreadCascade(outgoing, levels, roots, activatingEdges) {
    const queue = [...roots];
    for (const src of queue) {
      const hop = levels.get(src) + 1;
      for (const { id, dst } of outgoing.get(src)) {
        if (levels.has(dst) || (activatingEdges && !activatingEdges.has(id))) continue;
        levels.set(dst, hop);
        queue.push(dst);
      }
    }
  }

  function cascadeDiscovery(graph, sources, endSpecies) {
    const ids = new Set(graph.nodes.map(({ id }) => id));
    const seeds = new Set(sources.filter(id => ids.has(id)));
    const terminal = ids.has(endSpecies) ? endSpecies : undefined;
    const outgoing = new Map([...ids].map(id => [id, []]));
    const edges = graph.edges.filter(({ src, dst, value }) => value > 0 && src !== dst && ids.has(src) && ids.has(dst))
      .map(({ src, dst, value }) => ({ src, dst, value, id: key(src, dst) }));
    for (const edge of edges) if (edge.src !== terminal && edge.dst !== terminal) outgoing.get(edge.src).push(edge);

    const seedLevels = [...seeds].map(id => [id, 0]);
    const raw = new Map(seedLevels);
    spreadCascade(outgoing, raw, seeds);
    const candidates = edges.filter(({ src }) => src !== terminal && raw.has(src));
    const peakIncoming = new Map();
    for (const { dst, value } of candidates) peakIncoming.set(dst, Math.max(value, peakIncoming.get(dst) ?? 0));
    const strength = edge => edge.value / peakIncoming.get(edge.dst);
    const activatingEdges = new Set(candidates.filter(edge => strength(edge) >= cascadeActivationFraction).map(edge => edge.id));
    const levels = new Map(seedLevels);
    spreadCascade(outgoing, levels, seeds, activatingEdges);

    const recoveredEdges = new Set();
    if (levels.size < raw.size) {
      const entries = candidates.filter(edge => edge.dst !== terminal)
        .sort((a, b) => strength(b) - strength(a) || b.value - a.value || (a.id < b.id ? -1 : Number(a.id > b.id)));
      // Reuse a real entrance into each blocked region without moving already scheduled nodes earlier.
      while (levels.size < raw.size) {
        const entry = entries.find(edge => levels.has(edge.src) && !levels.has(edge.dst));
        activatingEdges.add(entry.id);
        recoveredEdges.add(entry.id);
        levels.set(entry.dst, levels.get(entry.src) + 1);
        spreadCascade(outgoing, levels, [entry.dst], activatingEdges);
      }
    }
    let lastPrecursor = -1;
    for (const { src, dst, id } of candidates) {
      if (dst === terminal && activatingEdges.has(id)) lastPrecursor = Math.max(lastPrecursor, levels.get(src));
    }
    const supplements = [...ids].filter(id => id !== terminal && !levels.has(id));
    return { edges, seeds, terminal, levels, lastHop: Math.max(0, ...levels.values()), lastPrecursor, supplements,
      activatingEdges, recoveredEdges };
  }

  function planCascade(discovery, supplementalStep) {
    const { edges, seeds, terminal, levels, lastHop, lastPrecursor, supplements, activatingEdges, recoveredEdges } = discovery;
    const supplementalRoots = new Set(supplements);
    for (const id of supplements) levels.set(id, supplementalStep);
    if (terminal !== undefined && !seeds.has(terminal)) {
      // Delay the product until its latest reachable precursor is present. Its outflow cannot discover nodes.
      if (lastPrecursor >= 0) levels.set(terminal, Math.max(lastHop, lastPrecursor + 1, supplements.length ? supplementalStep + 1 : 0));
      else {
        levels.set(terminal, supplementalStep);
        supplementalRoots.add(terminal);
      }
    }
    const count = Math.max(0, ...levels.values()) + 1;
    const steps = Array.from({ length: count }, () => ({ edges: [], supplementEdges: [], roots: [], disconnected: false }));
    steps[0].roots.push(...seeds);
    for (const id of supplementalRoots) {
      const wave = steps[levels.get(id)];
      wave.roots.push(id);
      wave.disconnected = true;
    }
    const arrivals = new Map(), edgeLevels = new Map();
    for (const { src, dst, id } of edges) {
      const from = levels.get(src), to = levels.get(dst);
      const forward = activatingEdges.has(id) && (dst === terminal ? to > from : to === from + 1);
      const step = Math.max(from, to);
      edgeLevels.set(id, step);
      if (forward) {
        steps[step].edges.push(id);
        if (!arrivals.has(dst)) arrivals.set(dst, id);
      } else steps[step].supplementEdges.push(id);
    }
    return { levels, arrivals, edgeLevels, steps, recoveredEdges };
  }

  function buildCascade(layers, sourceIds, endSpecies) {
    const discoveries = layers.map(({ graph, sources = sourceIds ?? [graph.primary_path?.start_species] }) =>
      cascadeDiscovery(graph, sources, endSpecies === undefined ? graph.primary_path?.end_species : endSpecies));
    const supplementalStep = Math.max(0, ...discoveries.map(plan => plan.lastHop)) + 1;
    const plans = discoveries.map(discovery => planCascade(discovery, supplementalStep));
    const count = Math.max(1, ...plans.map(plan => plan.steps.length));
    let firstDisconnected = count;
    for (const { steps } of plans) {
      const first = steps.findIndex(step => step.disconnected);
      if (first >= 0) firstDisconnected = Math.min(firstDisconnected, first);
    }
    return { count, levels: plans.map(plan => plan.levels), plans, firstDisconnected };
  }

  function cascadeFrame(value, count, reducedMotion = false) {
    const phase = ((value % 1) + 1) % 1;
    const position = phase / (cascadeRevealEnd / count);
    const step = Math.min(count - 1, Math.floor(position));
    const fraction = reducedMotion ? 1 : limit(position - step, 0, 1);
    const progress = (step + (step === 0 ? 1 : fraction)) / count;
    return { phase, step, fraction, progress, reducedMotion };
  }

  function cascadeStepPhase(index, count) {
    return index === null ? .95 : (limit(index, 0, count - 1) + .96) * cascadeRevealEnd / count;
  }

  const stageFrames = new WeakMap();

  function revealProgress(frame, { step, start = 0, end = 0 }) {
    if (frame.step === step && end > start) return limit((frame.fraction - start) / (end - start), 0, 1);
    return Number(frame.step >= step);
  }

  function updateRibbon(row, frame) {
    const progress = revealProgress(frame, row.schedule);
    const moving = progress > 0 && progress < 1;
    if (row.progress !== progress) {
      const { group, tube, geometry, maskPath, arrow, tip } = row;
      group.dataset.cascadeEdgeProgress = String(progress);
      group.style.display = progress > 0 ? "" : "none";
      group.style.pointerEvents = progress === 1 ? "" : "none";
      group.setAttribute("tabindex", progress === 1 ? 0 : -1);
      arrow.style.display = progress === 1 ? "" : "none";
      tip.style.display = moving ? "" : "none";
      if (moving) {
        row.length ??= geometry.getTotalLength();
        const distance = row.length * progress;
        maskPath.setAttribute("stroke-dasharray", `${distance} ${row.length + 1}`);
        tube.setAttribute("mask", `url(#${group.dataset.cascadeMaskId})`);
        const point = geometry.getPointAtLength(distance);
        const before = geometry.getPointAtLength(Math.max(0, distance - 1));
        const after = geometry.getPointAtLength(Math.min(row.length, distance + 1));
        const angle = Math.atan2(after.y - before.y, after.x - before.x) * 180 / Math.PI;
        tip.setAttribute("transform", `translate(${point.x} ${point.y}) rotate(${angle})`);
        tip.setAttribute("opacity", Math.min(1, distance / 8));
      } else tube.removeAttribute("mask");
      row.progress = progress;
    }
    const afterArrival = progress === 1 && frame.step === row.schedule.step && !frame.reducedMotion;
    const afterglow = Math.min(.16, 1 - row.schedule.end);
    const emphasis = moving ? .34 : afterArrival ? .34 * limit(1 - (frame.fraction - row.schedule.end) / afterglow, 0, 1) : 0;
    if (row.emphasis !== emphasis) {
      row.accent.setAttribute("opacity", emphasis);
      row.emphasis = emphasis;
    }
  }

  function updatePhase(svg, phase, reducedMotion, animateCascade = false) {
    const state = stageFrames.get(svg);
    if (!state) return;
    const { badge, count, backdrop, tracks, ribbons, disconnectedNote, firstDisconnected } = state;
    const frame = badge ? cascadeFrame(phase, count, reducedMotion && !animateCascade) : { phase, progress: 1, reducedMotion };
    const backgroundFrame = badge ? cascadeFrame(phase, count, reducedMotion) : frame;
    window.ReactionMap.stagePresentation.updateBackground?.(backdrop, backgroundFrame);
    if (!badge) return;
    if (state.step !== frame.step) {
      badge.textContent = `第 ${frame.step + 1}/${count} 层 · 叙事顺序，非物理时间`;
      badge.dataset.cascadeCurrentStep = frame.step;
      if (disconnectedNote) disconnectedNote.style.display = frame.step >= firstDisconnected ? "" : "none";
    }
    for (const row of ribbons) updateRibbon(row, frame);
    for (const track of tracks) {
      const visible = track.schedules.every(schedule => revealProgress(frame, schedule) === 1);
      if (track.visible === visible) continue;
      track.visible = visible;
      for (const { element, tabIndex } of track.elements) {
        element.style.display = visible ? "" : "none";
        if (tabIndex !== null) element.setAttribute("tabindex", visible ? tabIndex : -1);
      }
    }
    state.step = frame.step;
  }

  function prepareRibbon(el, defs, group, tube, arrow, accent, d, width, palette, maskId, schedule) {
    const mask = el("mask", { id: maskId, maskUnits: "userSpaceOnUse", x: 0, y: 0, width: WIDTH, height: HEIGHT });
    const maskPath = el("path", {
      d, fill: "none", stroke: "white", "stroke-width": width + 14,
      "stroke-linejoin": "round", "data-stage-cascade-mask": maskId,
    });
    mask.append(maskPath);
    defs.append(mask);
    const tip = el("path", {
      d: "M-9 -4.5 L3.5 0 L-9 4.5 L-6 0Z", fill: palette.light ? palette.primary : "#fff3da",
      stroke: palette.light ? palette.bg : palette.outline, "stroke-width": 1.5, "stroke-linejoin": "round", "paint-order": "stroke",
      "data-stage-cascade-tip": "", "pointer-events": "none",
    });
    group.append(tip);
    group.dataset.cascadeMaskId = maskId;
    group.dataset.cascadeEdgeStep = schedule.step;
    group.dataset.cascadeEdgeKind = schedule.kind;
    return { group, tube, arrow, accent, tip, maskPath, schedule, geometry: tube.querySelector("[data-edge-base]") };
  }

  function render(svg, layers, options) {
    const started = performance.now();
    const r = window.ReactionMap, el = r.svgElement;
    const { scene, stage, phase = 0, expansion, reducedMotion = false, animateCascade = false } = options;
    const visible = graph => scene.show_estimated_edges === false
      ? { ...graph, edges: graph.edges.filter(edge => edge.basis === "unique") } : graph;
    layers = layers.map(layer => ({ ...layer, graph: visible(layer.graph) }));
    const graphs = layers.map(layer => layer.graph);
    const graph = graphs[0];
    const shared = options.scaleGraphs?.map(visible) ?? graphs;
    const layout = options.layout ?? r.computeLayeredLayout(shared, scene);
    const assignment = stage.depth_mode === "branch" ? options.assignment ?? branchDepths(graph, layout) : null;
    const placements = markerPositions(layers, layout, assignment, stage, expansion);
    const selection = scene.selection ?? {};
    const sources = selection.source_species?.length ? selection.source_species
      : selection.start_species ? [selection.start_species] : undefined;
    const cascade = options.cascade ? buildCascade(layers.map((layer, index) => ({
      ...layer, graph: { ...layer.graph, nodes: [...placements[index].values()].map(({ node }) => node) },
    })), sources, selection.end_species) : null;
    const count = cascade?.count ?? 1;
    const tracks = [], ribbons = [];
    const edgeSchedules = cascade?.plans.map(plan => new Map(plan.steps.flatMap(({ edges, supplementEdges }, step) => {
      const forward = { kind: "forward", step, start: 0, end: .58 };
      const supplement = { kind: "supplement", step, start: .60, end: .94 };
      return [...edges.map(id => [id, forward]), ...supplementEdges.map(id => [id, supplement])];
    })));
    const edgeSchedule = (index, id) => edgeSchedules?.[index].get(id);
    const nodeSchedule = (index, id) => edgeSchedule(index, cascade?.plans[index].arrivals.get(id))
      ?? { step: cascade?.levels[index].get(id) ?? 0 };
    const track = (schedules, ...elements) => {
      if (cascade) tracks.push({ schedules, elements: elements.map(element => ({ element, tabIndex: element.getAttribute("tabindex") })) });
    };
    const ribbonPhase = cascade ? (phase * 3) % 1 : phase;
    const scale = r.computeSharedScale(shared, {
      mode: scene.scale?.mode, maximum: scene.scale?.maximum,
      threshold: selection.threshold_mode === "absolute" ? selection.threshold : undefined,
    });
    const theme = scene.background ?? (scene.theme === "light" ? "paper" : "flame");
    const { drawBackground, backgroundThemes, orbRadius, elementLegend } = r.stagePresentation;
    const palette = backgroundThemes[theme], defs = el("defs");
    const throughput = Math.max(0, ...shared.flatMap(item => item.nodes.map(node => Math.max(node.total_in || 0, node.total_out || 0))));
    const filter = el("filter", { id: "stage-shadow", x: "-50%", y: "-80%", width: "200%", height: "260%" });
    filter.append(el("feGaussianBlur", { stdDeviation: 3 }));
    defs.append(filter);
    svg.replaceChildren(defs);
    svg.setAttribute("viewBox", "0 0 980 650");
    svg.setAttribute("data-graph", "element");
    svg.setAttribute("data-stage3d", stage.depth_mode);
    svg.setAttribute("data-stage-flat", String(!!assignment?.flat));
    svg.setAttribute("font-family", "Segoe UI, Microsoft YaHei UI, PingFang SC, sans-serif");
    const description = "流带方向和线宽表示元素转移方向和通量。";
    svg.append(el("title", {}, "三维元素通量舞台"), el("desc", {}, theme === "flame"
      ? description + "背景火焰用于汇报演示，与工况及放热率无关。" : description));
    const backdrop = el("g", { "pointer-events": "none" });
    drawBackground(backdrop, theme, phase, defs, "stage", reducedMotion,
      cascade ? cascadeFrame(phase, count, reducedMotion) : { phase, progress: 1, reducedMotion });
    svg.append(backdrop);

    const floor = el("g", { "pointer-events": "none", "data-stage-floor": "", opacity: theme === "flame" ? .28 : .5 });
    const onFloor = (x, z) => project({ x: WIDTH / 2 + x * S, y: HEIGHT / 2 + 1.35 * S, z }, stage.yaw, stage.pitch);
    const gridColor = palette.light ? "#d3c1b5" : "#1d3557";
    for (let x = -3; x <= 3; x += .5) stageLine(el, floor, onFloor(x, -1.5), onFloor(x, 1.5), { stroke: gridColor, "stroke-width": .8 });
    for (let z = -1.5; z <= 1.5; z += .5) stageLine(el, floor, onFloor(-3, z), onFloor(3, z), {
      stroke: z === 0 && !palette.light ? "#2c5282" : gridColor, "stroke-width": z === 0 ? 1.4 : .8,
    });
    const zText = {
      branch: "前景支路 / 主路 / 后景支路",
      condition: "工况分层 · 虚线连接同一物种",
      element: "元素分层 · 虚线连接同一反应",
    };
    const zLabel = onFloor(-3, 1.5);
    floor.append(el("text", { x: zLabel.x + 4, y: zLabel.y + 18, fill: palette.muted, "font-size": 11 }, zText[stage.depth_mode]));
    svg.append(floor);

    const shadows = el("g", { "pointer-events": "none" });
    const links = el("g", { "data-stage-links": "" });
    const art = el("g"), labels = el("g", { "pointer-events": "none" });
    const objects = [], boxes = [], routes = [], edgeCenters = [];
    const allDepths = placements.flatMap(points => [...points.values()].map(point => point.screen.depth));
    const nearest = Math.min(...allDepths), farthest = Math.max(...allDepths);
    const depthFade = depth => 1 - .25 * (depth - nearest) / (farthest - nearest || 1);

    for (const [index, layer] of layers.entries()) {
      const layerGraph = layer.graph, points = placements[index];
      const worldPoints = new Map([...points].map(([id, entry]) => [id, entry.world]));
      const screenBoxes = new Map([...points].map(([id, entry]) => {
        const size = 2 * orbRadius(entry.node, throughput) + 5;
        return [id, { ...entry.screen, width: size, height: size }];
      }));
      const primary = new Set(layerGraph.primary_path?.nodes ?? []);
      const primaryEdges = new Set(layerGraph.primary_path?.edge_keys ?? []);
      const families = new Map(layerGraph.nodes.map(node => [node.id, r.speciesFamily(node, layerGraph, scene)]));
      const centers = new Map();
      edgeCenters.push(centers);
      for (const [id, { node, world, screen }] of points) {
        const radius = orbRadius(node, throughput);
        const bottom = onFloor((world.x - WIDTH / 2) / S, world.z);
        const shadow = el("ellipse", {
          cx: bottom.x, cy: bottom.y, rx: 1.15 * radius,
          ry: Math.max(2, .9 * radius * Math.sin(stage.pitch * Math.PI / 180) + 1.5),
          fill: "#000", opacity: palette.light ? .18 : .45, filter: "url(#stage-shadow)",
        });
        shadows.append(shadow);
        const pillar = stageLine(el, shadows, bottom, { x: screen.x, y: screen.y + radius }, {
          stroke: "#7dd3fc", "stroke-width": 1, opacity: .22, "stroke-dasharray": "2 3", "data-stage-pillar": "",
        });
        const group = el("g", {
          transform: "translate(" + screen.x + " " + screen.y + ")", "data-node-id": id,
          "data-stage-world-x": world.x, "data-stage-world-y": world.y, "data-stage-z": world.z,
          "data-stage-layer": index, class: "graph-node species element-species stage-node",
          opacity: primary.has(id) ? 1 : depthFade(screen.depth), role: "button", tabindex: 0,
          "aria-label": "物种 " + (node.label ?? id),
        });
        group.append(el("title", {}, (node.label ?? id) + " · " + layerGraph.element));
        r.drawSpeciesOrb(group, {
          family: families.get(id), radius, palette, phase: ribbonPhase, isPrimary: primary.has(id),
          defs, prefix: "stage", isFocus: selection.focus_species === id, label: scene.labels?.[id] ?? node.label ?? id,
        });
        const label = group.querySelector("text");
        label.remove();
        label.setAttribute("transform", group.getAttribute("transform"));
        label.setAttribute("data-stage-node-label", id);
        labels.append(label);
        const schedule = nodeSchedule(index, id);
        if (cascade) group.dataset.cascadeNodeStep = schedule.step;
        track([schedule], group, label, shadow, pillar);
        const action = () => {
          if (group.style.display !== "none") options.onSpeciesSelect?.(id, index);
        };
        group.addEventListener("click", action);
        group.addEventListener("keydown", e => activate(e, action));
        objects.push({ group, depth: screen.depth });
        boxes.push({ ...screen, width: radius * 2 + 7, height: radius * 2 + 7, id, index });
        boxes.push({ x: screen.x, y: screen.y + radius + 12, width: 45, height: 14, id, index });
      }
      for (const [edgeIndex, edge] of layerGraph.edges.entries()) {
        if (!(edge.value > 0) || edge.src === edge.dst) continue;
        const a = points.get(edge.src), b = points.get(edge.dst);
        if (!a || !b) continue;
        const identifier = key(edge.src, edge.dst);
        const primaryEdge = primaryEdges.has(identifier);
        const curve = clipRoute(stageRoute(layout, edge, worldPoints, screenBoxes, stage),
          orbRadius(a.node, throughput), orbRadius(b.node, throughput));
        const width = scale.widthFor(edge.value, layerGraph.fuel_element_consumption);
        const ratio = scale.ratioFor(edge.value, layerGraph.fuel_element_consumption);
        const depth = (a.screen.depth + b.screen.depth) / 2;
        const middle = along(curve, .56);
        const schedule = edgeSchedule(index, identifier);
        centers.set(identifier, { point: middle, schedule });
        const group = el("g", {
          "data-edge-key": identifier, "data-stage-layer": index, class: "element-edge",
          "data-primary-path": primaryEdge ? "true" : null,
          opacity: primaryEdge || options.selectedEdgeKey === identifier ? 1 : (palette.light ? .72 : .56) * depthFade(depth),
          role: "button", tabindex: 0, "aria-label": edge.src + " → " + edge.dst + " · " + r.percent(edge.share_of_src_out),
        });
        group.append(el("title", {}, r.formatNumber(edge.value) + " " + layerGraph.unit));
        const d = curve.map((segment, j) => segment.map((point, i) => (
          i === 0 && j ? "" : (i === 0 ? "M" : i === 1 ? "C" : "") + point.x + " " + point.y
        )).join(" ")).join(" ");
        const tube = schedule ? el("g", { "data-stage-cascade-tube": "" }) : group;
        let accent;
        if (schedule) {
          accent = el("path", { d, fill: "none", stroke: palette.glow, "stroke-width": width + 6, "stroke-linecap": "round",
            "stroke-linejoin": "round", opacity: 0, "pointer-events": "none", "data-stage-cascade-accent": "" });
          tube.append(accent);
          group.append(tube);
        }
        const color = r.drawFlowTube(tube, { d }, {
          width, ratio, sourceFamily: families.get(edge.src), targetFamily: families.get(edge.dst),
          palette, phase: ribbonPhase, isPrimary: primaryEdge, defs, gradientId: "stage-edge-" + index + "-" + edgeIndex, source: a.screen, target: b.screen,
        });
        const arrow = el("path", {
          d: "M-5 -3.5L5 0L-5 3.5Z", fill: color, "data-flow-arrow": "",
          transform: "translate(" + middle.x + " " + middle.y + ") rotate(" + middle.angle * 180 / Math.PI + ")", "pointer-events": "none",
        });
        group.append(arrow);
        if (schedule) ribbons.push(prepareRibbon(el, defs, group, tube, arrow, accent, d, width, palette,
          `stage-cascade-${index}-${edgeIndex}`, schedule));
        const action = () => {
          if (!schedule || group.dataset.cascadeEdgeProgress === "1") options.onEdgeSelect?.(identifier, index);
        };
        group.addEventListener("click", action);
        group.addEventListener("keydown", e => activate(e, action));
        objects.push({ group, depth });
        if (scene.show_percentages && edge.share_of_src_out >= .01) routes.push({ curve, edge, index, width, primaryEdge });
      }
    }

    const linkStyle = { stroke: "#7dd3fc", "stroke-width": 1, opacity: .35, "stroke-dasharray": "3 4", "data-stage-link": "" };
    if (stage.depth_mode === "condition") {
      for (let index = 1; index < placements.length; index++) {
        for (const [id, a] of placements[index - 1]) {
          const b = placements[index].get(id);
          if (b) track([nodeSchedule(index - 1, id), nodeSchedule(index, id)],
            stageLine(el, links, a.screen, b.screen, linkStyle));
        }
      }
    } else if (stage.depth_mode === "element") {
      for (const bridge of linkElements(layers)) {
        const a = edgeCenters[0].get(bridge.a), b = edgeCenters[1].get(bridge.b);
        if (!a || !b) continue;
        const link = el("g", { class: "stage-bridge", role: "button", tabindex: 0, "data-stage-reaction-id": bridge.id, "aria-label": "同一反应" });
        const action = () => {
          if (link.style.display === "none") return;
          options.onEdgeSelect?.(bridge.a, 0);
          for (const group of svg.querySelectorAll("[data-edge-key]")) {
            if ([bridge.a, bridge.b].includes(group.getAttribute("data-edge-key"))) group.setAttribute("opacity", 1);
          }
        };
        link.addEventListener("click", action);
        link.addEventListener("keydown", e => activate(e, action));
        stageLine(el, link, a.point, b.point, linkStyle);
        stageLine(el, link, a.point, b.point, { stroke: "transparent", "stroke-width": 12 });
        link.append(el("title", {}, "同一反应 · " + bridge.id));
        links.append(link);
        track([a.schedule, b.schedule], link);
      }
    }

    for (const { group } of objects.sort((a, b) => b.depth - a.depth)) art.append(group);
    for (const { curve, edge, width, primaryEdge, index } of routes.sort((a, b) => Number(b.primaryEdge) - Number(a.primaryEdge))) {
      const text = r.percent(edge.share_of_src_out);
      let chosen;
      for (const shift of [0, 13, -13, 26, -26, 39, -39, 53, -53]) {
        for (const t of [.43, .5, .32, .65, .2, .78]) {
          const point = along(curve, t);
          const offset = width / 2 + 7 + shift;
        const box = { x: point.x + Math.sin(point.angle) * offset, y: point.y - Math.cos(point.angle) * offset, width: 38, height: 14 };
          if (box.x > 28 && box.x < WIDTH - 28 && box.y > 72 && box.y < HEIGHT - 55 && !boxes.some(row => overlaps(row, box))) {
            chosen = box;
            break;
          }
        }
        if (chosen) break;
      }
      if (!chosen) {
        const anchor = along(curve, .5);
        for (let distance = 16; distance < 160 && !chosen; distance += 16) {
          for (const [dx, dy] of [[0, -distance], [0, distance], [-distance, 0], [distance, 0]]) {
            const box = { x: limit(anchor.x + dx, 28, WIDTH - 28), y: limit(anchor.y + dy, 85, HEIGHT - 55), width: 38, height: 14 };
            if (!boxes.some(row => overlaps(row, box))) {
              chosen = box;
              break;
            }
          }
        }
      }
      if (!chosen) continue;
      boxes.push(chosen);
      const label = el("text", {
        x: chosen.x, y: chosen.y, fill: primaryEdge ? palette.primary : palette.muted, stroke: palette.outline,
        "stroke-width": 3, "paint-order": "stroke", "dominant-baseline": "central", "text-anchor": "middle",
        "font-weight": primaryEdge ? 700 : 500, "font-size": 10.5, "data-edge-percent": "", "data-stage-layer": index,
        "data-edge-label-key": key(edge.src, edge.dst),
      }, text);
      labels.append(label);
      track([edgeSchedule(index, key(edge.src, edge.dst))], label);
    }
    svg.append(shadows, links, art, labels);
    const footer = el("g", { "pointer-events": "none" });
    elementLegend(footer, graph, scale, palette);
    const banner = layers[0].condition?.summary ?? "";
    footer.append(el("text", { x: 20, y: 26, fill: palette.text, "font-size": 13, "font-weight": 650, "data-condition-banner": "" }, banner));
    if (layers.length > 1) {
      const second = stage.depth_mode === "condition"
        ? layers.map(layer => layer.condition?.temperature ?? layer.graph.case_id).join(" / ")
        : layers.map(layer => layer.graph.element).join(" / ") + " · 同一反应";
      footer.append(el("text", { x: 20, y: 48, fill: palette.muted, "font-size": 12 }, second));
    }
    const expandedSpecies = scene.stage?.expanded_species;
    if (stage.depth_mode === "branch" && placements[0].has(expandedSpecies)) {
      const branchNote = el("text", { x: 20, y: 48, fill: palette.muted, "font-size": 12, "data-stage-branch-selection": "" },
        "展开路口 · " + r.formatFormula(expandedSpecies));
      footer.append(branchNote);
      track([nodeSchedule(0, expandedSpecies)], branchNote);
    }
    if (assignment?.flat) footer.append(el("text", {
      x: 950, y: 50, fill: palette.muted, "text-anchor": "end", "font-size": 11, "data-stage-flat-notice": "",
    }, "该图平面布局已最清晰"));
    let badge, disconnectedNote;
    if (cascade) {
      footer.append(el("text", { x: 20, y: 65, fill: palette.muted, "font-size": 12, "data-cascade-description": "" },
        "沿主要通量分层，展示物种消耗与生成路径。" + cascadeActivationDescription));
      badge = el("text", { x: 943, y: 573, fill: palette.text, "font-size": 13, "text-anchor": "end",
        "data-cascade-badge": "", "data-cascade-layers": count });
      footer.append(el("rect", { x: 691, y: 553, width: 264, height: 31, rx: 7, fill: palette.bg, stroke: palette.grid }), badge);
      if (cascade.firstDisconnected < count) {
        disconnectedNote = el("text", { x: 943, y: 543, fill: palette.text, stroke: palette.outline, "stroke-width": 3,
          "paint-order": "stroke", "font-size": 12, "text-anchor": "end", "data-cascade-disconnected": "" }, "补充显示 · 部分物种未由演示起点点亮");
        footer.append(disconnectedNote);
      }
    }
    svg.append(footer);
    stageFrames.set(svg, { badge, count, backdrop, tracks, ribbons, disconnectedNote, firstDisconnected: cascade?.firstDisconnected });
    updatePhase(svg, phase, reducedMotion, animateCascade);
    svg.dataset.stageRenderMs = String(performance.now() - started);
    return { layout, scale, graph, assignment };
  }

  function activate(event, action) {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      action();
    }
  }
  const api = { project, swayYaw, branchDepths, branchMembers, render, clearance, buildCascade, cascadeFrame, cascadeStepPhase, updatePhase,
    cascadeActivationFraction, cascadeActivationDescription };
  if (typeof module !== "undefined") module.exports = api;
  if (typeof window !== "undefined") window.RNStage3D = api;
})();
