/* Render the same offline workbench used for file:// playback. */
const { readFile, writeFile } = require("node:fs/promises");
const { dirname, join } = require("node:path");
const { pathToFileURL } = require("node:url");

const SVG_NS = "http://www.w3.org/2000/svg";

function serializeSvg({ width, height, title }) {
  const source = window.RN_PRE_WORKBENCH.getSvg();
  const namespace = "http://www.w3.org/2000/svg";
  if (!source || source.namespaceURI !== namespace) {
    throw new Error("The workbench did not provide its SVG");
  }
  const clone = source.cloneNode(true);
  const properties = [
    "color", "display", "fill", "fill-opacity", "fill-rule", "font-family",
    "font-size", "font-style", "font-weight", "letter-spacing", "marker-start",
    "marker-mid", "marker-end", "opacity", "paint-order", "stroke",
    "stroke-dasharray", "stroke-dashoffset", "stroke-linecap", "stroke-linejoin",
    "stroke-opacity", "stroke-width", "text-anchor", "visibility",
    "mask-image",
  ];
  const originals = [source, ...source.querySelectorAll("*")];
  const copies = [clone, ...clone.querySelectorAll("*")];
  for (let index = 0; index < originals.length; index++) {
    const copy = copies[index];
    if (!copy.style) continue;
    const computed = getComputedStyle(originals[index]);
    for (const name of properties) {
      const value = computed.getPropertyValue(name);
      if (value) {
        const local = value.replace(/url\(["']?[^)"']*#([^"')]+)["']?\)/g, "url(#$1)");
        copy.style.setProperty(name, local);
      }
    }
  }
  clone.setAttribute("width", "100%");
  const captionHeight = title && height >= 120 ? 38 : 0;
  clone.setAttribute("height", String(height - captionHeight));
  clone.setAttribute("x", "0");
  clone.setAttribute("y", String(captionHeight));
  clone.setAttribute("preserveAspectRatio", "xMidYMid meet");

  const svg = document.createElementNS(namespace, "svg");
  svg.setAttribute("width", String(width));
  svg.setAttribute("height", String(height));
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  const backdrop = document.createElementNS(namespace, "rect");
  const color = getComputedStyle(source).backgroundColor;
  const lightTheme = document.documentElement.dataset.theme === "light";
  const elementGraph = source.querySelector("[data-edge-basis]");
  const fallback = lightTheme ? "#f8fafc" : elementGraph ? "#0b1623" : "#0d1a28";
  backdrop.setAttribute("width", "100%");
  backdrop.setAttribute("height", "100%");
  backdrop.setAttribute("fill", !color || color === "rgba(0, 0, 0, 0)" ? fallback : color);
  svg.append(backdrop, clone);
  if (captionHeight) {
    const label = document.createElementNS(namespace, "text");
    label.setAttribute("x", "24");
    label.setAttribute("y", "27");
    label.setAttribute("fill", lightTheme ? "#182937" : "#f0eee6");
    label.setAttribute("font-family", "Segoe UI, Microsoft YaHei UI, PingFang SC, sans-serif");
    label.setAttribute("font-size", "20");
    label.setAttribute("font-weight", "600");
    label.textContent = title;
    svg.append(label);
  }
  return new XMLSerializer().serializeToString(svg);
}

async function launchBrowser(playwright, requested) {
  const channels = requested ? [requested] : ["chrome", null, "msedge"];
  const attempts = [];
  for (const channel of channels) {
    try {
      return await playwright.chromium.launch({ channel: channel ?? undefined, headless: true, timeout: 15000 });
    } catch (error) {
      attempts.push(`${channel ?? "Chromium"}: ${error.message.split("\n")[0]}`);
    }
  }
  throw new Error(`Install Chromium with 'python -m playwright install chromium'. ${attempts.join("; ")}`);
}

async function stageCascadeFrames(workbench, opening, fps) {
  const duration = await workbench.evaluate(() => window.RN_PRE_WORKBENCH.getStageCascadeDurationMs());
  const count = Math.max(1, Math.round((duration ?? 6000) * fps / 1000));
  const directory = dirname(opening.path);
  return Array.from({ length: count }, (_, index) => {
    const phase = index / count;
    const camera = opening.camera && [opening.camera[0] + 10 * Math.sin(2 * Math.PI * phase), opening.camera[1]];
    return {
      ...opening,
      phase,
      camera,
      path: join(directory, `frame-${String(index).padStart(5, "0")}.png`),
    };
  });
}

async function render(playwright, settings) {
  const browser = await launchBrowser(playwright, settings.browser_channel);
  try {
    const context = await browser.newContext({
      viewport: { width: settings.width, height: settings.height },
      deviceScaleFactor: 1,
      offline: true,
      reducedMotion: settings.format === "gif" ? "no-preference" : "reduce",
    });
    const workbench = await context.newPage();
    const failures = [];
    const external = [];
    const documents = new Set(settings.chapters.map(chapter => pathToFileURL(chapter.offline ?? settings.offline).href));
    workbench.on("pageerror", error => failures.push(error.message));
    workbench.on("request", request => {
      const url = request.url();
      if (/^(?:https?|file):/i.test(url) && !documents.has(url)) external.push(url);
    });
    const canvas = settings.format === "svg" ? null : await context.newPage();
    let loaded;
    for (const chapter of settings.chapters) {
      const offline = chapter.offline ?? settings.offline;
      if (offline !== loaded) {
        await workbench.goto(pathToFileURL(offline).href, { waitUntil: "load", timeout: 15000 });
        await workbench.waitForFunction("Boolean(window.RN_PRE_WORKBENCH)", undefined, { timeout: 15000 });
        await workbench.evaluate(() => window.RN_PRE_WORKBENCH.whenReady());
        loaded = offline;
      }
      if (chapter.story_id !== null) {
        await workbench.evaluate(id => window.RN_PRE_WORKBENCH.setStory(id), chapter.story_id);
      }
      const frames = settings.stage_cascade_fps ? await stageCascadeFrames(workbench, chapter.frames[0], settings.stage_cascade_fps)
        : chapter.frames;
      let currentFrame = null;
      for (const frame of frames) {
        if (frame.index !== null && frame.index !== currentFrame) {
          await workbench.evaluate(index => window.RN_PRE_WORKBENCH.setFrame(index), frame.index);
          currentFrame = frame.index;
        }
        await workbench.evaluate(p => window.RN_PRE_WORKBENCH.setPhase(p), frame.phase ?? 0);
        if (frame.camera) {
          await workbench.evaluate(([yaw, pitch]) => window.RN_PRE_WORKBENCH.setCamera(yaw, pitch), frame.camera);
        }
        const svg = await workbench.evaluate(serializeSvg, { width: settings.width, height: settings.height, title: chapter.title });
        if (!svg.startsWith(`<svg xmlns="${SVG_NS}"`)) throw new Error("Invalid serialized SVG");
        if (canvas) {
          await canvas.setContent(`<!doctype html><html><body style="margin:0;overflow:hidden">${svg}</body></html>`);
          await canvas.evaluate(() => document.fonts.ready.then(() => true));
          await canvas.screenshot({ path: frame.path, animations: "disabled", scale: "css" });
        } else {
          await writeFile(frame.path, svg, "utf8");
        }
      }
    }
    if (failures.length || external.length) {
      throw new Error([...failures, ...external.map(url => `Unexpected external request: ${url}`)].join("\n"));
    }
  } finally {
    await browser.close();
  }
}

async function main() {
  const playwright = require(process.argv[2]);
  const settings = JSON.parse(await readFile(process.argv[3], "utf8"));
  await render(playwright, settings);
}

main().catch(error => {
  console.error(error.stack ?? error.message);
  process.exitCode = 1;
});
