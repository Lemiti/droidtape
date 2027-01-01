"use strict";
// Recorded text comes from the device and is untrusted: only ever add it as text nodes.

const main = document.getElementById("main");
const crumb = document.getElementById("crumb");
let run = null;
let selected = 0;

function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (value !== null && value !== false) node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.filter((c) => c !== null));
  return node;
}

function svg(tag, attributes, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

async function get(path) {
  const response = await fetch(path);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error);
  return body;
}

const seconds = (s) => (s === null ? "" : s >= 60 ? `${Math.floor(s / 60)} min ${Math.round(s % 60)} s` : `${s.toFixed(1)} s`);
const when = (t) => (t === null ? "" : new Date(t * 1000).toLocaleString());
const statusText = (r) => (r.outcome ? `${r.status}, ${r.outcome}` : r.status);

function statusClass(r) {
  if (r.outcome === "success") return "good";
  return r.outcome === "failure" || ["errored", "unreadable"].includes(r.status) ? "bad" : "";
}

function elementLabel(e) {
  return e.text || e.description || e.label || e.resource_id || `unlabelled ${e.type}`;
}

// Compared by content, because refs in a recording are not positions in the list.
function sameElement(a, b) {
  const key = (e) => JSON.stringify([e.type, e.text, e.description, e.resource_id, e.bounds]);
  return key(a) === key(b);
}

function describe(action) {
  if (!action) return "Last look, no action";
  const p = action.params;
  const target = p.element && typeof p.element === "object"
    ? `“${elementLabel(p.element)}”`
    : p.element ? `element ${p.element}` : `(${p.x}, ${p.y})`;
  switch (action.name) {
    case "tap": return `Tap ${target}`;
    case "long_press": return `Long-press ${target}`;
    case "swipe": return `Swipe (${p.x1}, ${p.y1}) to (${p.x2}, ${p.y2})`;
    case "type_text": return `Type “${p.text}”`;
    case "press_key": return `Press ${p.key}`;
    case "launch_app": return `Open ${p.package}`;
    case "wait": return `Wait ${p.seconds} s`;
    default: return action.name;
  }
}

const FLAGS = {
  changed: "Text changed, no action recorded", cleared: "Erased what it had typed",
  repeated: "Repeats earlier work from here", stuck: "Same action on the same screen",
};
// Failed actions are left out, because every step already shows whether it failed.
const flagsOf = (index) => run.struggles.filter((s) => s.step === index + 1 && FLAGS[s.kind]);

function stepNote(step, index) {
  const flag = flagsOf(index)[0];
  if (flag) return [FLAGS[flag.kind], "flag"];
  if (step.action && !step.action.ok) return [step.action.blocked ? "Blocked: app not allowed" : "Failed", "bad"];
  if (step.just_before) return ["Screen had already changed", ""];
  if (step.settled && step.settled.changed === false) return ["No lasting change", ""];
  if (step.observations.some((o) => o.degraded)) return ["No UI tree", ""];
  return null;
}

async function showRuns() {
  run = null;
  crumb.textContent = "";
  document.title = "droidtape";
  const runs = await get("api/runs");
  if (!runs.length) {
    main.replaceChildren(el("h1", {}, "No recordings yet"),
      el("p", { class: "note" }, "Connect an agent with “droidtape serve”, then reload this page."));
    return;
  }
  const rows = runs.map((r) => el("tr", {},
    el("td", {}, r.status === "unreadable"
      ? r.run_id
      : el("a", { href: `#${r.run_id}` }, r.task || "(no task given)")),
    el("td", { class: statusClass(r) }, statusText(r)),
    el("td", { class: "num" }, String(r.steps)),
    el("td", { class: "num nowrap" }, seconds(r.duration)),
    el("td", {}, r.device),
    el("td", { class: "nowrap" }, when(r.started))));
  main.replaceChildren(el("h1", {}, "Recorded runs"), el("div", { class: "scroll" }, el("table", {},
    el("thead", {}, el("tr", {}, el("th", {}, "Task"), el("th", {}, "Result"),
      el("th", { class: "num" }, "Steps"), el("th", { class: "num" }, "Duration"),
      el("th", {}, "Device"), el("th", {}, "Started"))),
    el("tbody", {}, ...rows))));
}

function showRun() {
  crumb.textContent = run.run_id;
  document.title = `${run.task || run.run_id} - droidtape`;
  const steps = run.steps.map((step, i) => {
    const note = stepNote(step, i);
    return el("li", {}, el("button", { type: "button", onclick: () => go(i) },
      el("span", { class: "n" }, String(i + 1)),
      el("span", { class: "what" }, describe(step.action),
        note && el("small", { class: note[1] }, note[0]))));
  });
  main.replaceChildren(
    el("h1", {}, run.task || "(no task given)"),
    el("div", {}, el("span", { class: statusClass(run) }, statusText(run)),
      ` · ${run.device.model}, Android ${run.device.android_version} · ${when(run.started)} · ${seconds(run.duration)}`),
    run.reason ? el("div", { class: "note" }, run.reason) : "",
    run.continues ? el("div", { class: "note" }, "Continues ",
      el("a", { href: `#${run.continues}` }, run.continues), ", which was cut short") : "",
    run.allowed_apps && run.allowed_apps.length
      ? el("div", { class: "note" }, `Limited to ${run.allowed_apps.join(", ")}`) : "",
    run.steps.length
      ? el("div", { class: "run" }, el("div", {},
        el("ol", { class: "steps", "aria-label": "Steps" }, ...steps),
        el("p", { class: "note" }, "Use the ← and → keys to change step.")),
        el("div", { id: "screens" }), el("div", { id: "details" }))
      : el("p", { class: "note" }, "This run has no steps."));
}

function overlay(action, screen) {
  const box = svg("svg", { viewBox: `0 0 ${screen.width} ${screen.height}`, preserveAspectRatio: "none", "aria-hidden": "true" });
  if (!action) return box;
  const p = action.params;
  const both = (tag, a) => box.append(svg(tag, { ...a, class: "halo" }), svg(tag, { ...a, class: "mark" }));
  if (p.element && p.element.bounds) {
    const [left, top, right, bottom] = p.element.bounds;
    both("rect", { x: left, y: top, width: right - left, height: bottom - top });
  }
  if (action.name === "swipe") {
    both("line", { x1: p.x1, y1: p.y1, x2: p.x2, y2: p.y2 });
    both("circle", { cx: p.x1, cy: p.y1, r: screen.width / 40 });
    box.append(svg("circle", { cx: p.x2, cy: p.y2, r: screen.width / 45, class: "dot" }));
  } else if (Number.isFinite(p.x) && Number.isFinite(p.y)) {
    box.append(svg("circle", { cx: p.x, cy: p.y, r: screen.width / 40, class: "dot" }));
  }
  return box;
}

function whatAgentSaw(seen) {
  if (seen.withheld) return "Hidden from the agent";
  if (!seen.tree) return seen.screenshot_shown ? "Agent saw the screenshot only" : "Agent could not read this screen";
  return seen.screenshot_shown ? "Agent saw the text and the screenshot" : "Agent saw the text, not the screenshot";
}

function picture(seen, title, missing, marks = null, caption = null) {
  return el("figure", {},
    title && el("figcaption", {}, el("strong", {}, title), seen && el("span", { class: "note" }, caption || whatAgentSaw(seen))),
    el("div", { class: "screen" }, ...(seen && seen.screenshot
      ? [el("img", { src: `api/runs/${run.run_id}/${seen.screenshot}`, width: seen.screen.width,
        height: seen.screen.height, alt: title || `Screen before step ${selected + 1}` }), marks]
      : [el("p", { class: "note" }, seen && seen.withheld
        ? "This app was not allowed, so its screen was not shown to the agent or saved."
        : seen ? "No screenshot was saved for this step." : missing)])));
}

// The screens on either side of a flagged step, and what the agent knew when it acted.
function pair(step, flag, seen, marks) {
  const next = run.steps[selected + 1];
  const after = next && next.observations[0];
  const missing = "The agent did not look at the screen before this action.";
  const none = "The agent did not look at the screen right after this.";
  if (flag.kind === "changed" && flag.seen) {
    return [el("p", { class: "flagged" }, `${flag.what}. The agent saw the new text before its next action.`),
      el("div", { class: "pair" }, picture(step.observations[flag.look], "Before the change", missing),
        picture(step.observations[flag.look + 1], "Next look", none,
          flag.look + 2 === step.observations.length ? marks : null))];
  }
  const unseen = flag.kind === "changed" ? ". The agent had not seen the new text when it acted." : "";
  return [el("p", { class: "flagged" }, flag.what + unseen),
    el("div", { class: "pair" }, picture(seen, "Agent’s last look", missing, marks),
      picture(after, `After: ${describe(step.action)}`, none, null, after && `Then: ${whatAgentSaw(after).toLowerCase()}`))];
}

function facts(step, seen, flag) {
  const rows = [];
  const add = (name, value, style = null) => rows.push(el("dt", {}, name), el("dd", { class: style }, value));
  for (const s of flagsOf(selected)) if (s !== flag) add("Also", s.what, "flag");
  const a = step.action;
  if (a) {
    add("Action", describe(a));
    add("Result", a.ok ? "Succeeded" : `Failed: ${a.error}`, a.ok ? null : "bad");
    add("Took", seconds(a.duration));
    if (step.just_before) add("Just before", "The screen had changed since the agent last looked");
  }
  if (step.settled) {
    const s = step.settled;
    const text = s.changed === null ? "Could not tell"
      : !s.changed ? "No lasting change" : s.stable ? "Changed, then settled" : "Still changing";
    add("Screen after", `${text} (${seconds(s.duration)})`);
  }
  if (seen) {
    add("App", seen.screen.app || "Unknown");
    if (seen.screenshot_shown !== undefined) {
      add("Agent was given", seen.screenshot_shown ? "Elements and screenshot" : "Elements only");
    }
    add("Looking took", seconds(seen.duration));
    if (step.observations.length > 1) add("Looks", `${step.observations.length}, showing the last`);
  }
  return el("dl", {}, ...rows);
}

function showStep() {
  const step = run.steps[selected];
  const seen = step.observations.at(-1);
  const base = `api/runs/${run.run_id}`;
  document.querySelectorAll(".steps button").forEach((button, i) => {
    if (i === selected) {
      button.setAttribute("aria-current", "step");
      button.scrollIntoView({ block: "nearest" });
    } else button.removeAttribute("aria-current");
  });

  const screens = document.getElementById("screens");
  const details = document.getElementById("details");
  const marks = seen ? overlay(step.action, seen.screen) : null;
  const flags = flagsOf(selected);
  const flag = flags.find((s) => s.kind === "changed") || flags[0];
  screens.parentElement.classList.toggle("wide", Boolean(flag));
  screens.replaceChildren(...(flag ? pair(step, flag, seen, marks)
    : [picture(seen, null, "The agent did not look at the screen before this action.", marks)]));
  details.replaceChildren(facts(step, seen, flag));
  if (!seen) return;
  if (!seen.tree) {
    details.append(el("p", { class: "note" }, seen.withheld
      ? "Its elements were hidden too." : "The UI tree was not available on this screen."));
    return;
  }
  const list = el("ul", { class: "elements", "aria-label": "Elements on screen" });
  details.append(el("h2", {}, "Elements on screen"), list);
  const shown = selected;
  get(`${base}/${seen.tree}`).then((elements) => {
    if (selected !== shown) return;
    const target = step.action && step.action.params.element;
    for (const e of elements) {
      let highlight = null;
      const show = () => {
        const [left, top, right, bottom] = e.bounds;
        highlight = svg("rect", { x: left, y: top, width: right - left, height: bottom - top, class: "hover" });
        marks.append(highlight);
      };
      const hide = () => highlight && highlight.remove();
      list.append(el("li", {
        class: target && target.bounds && sameElement(target, e) ? "target" : null, onmouseenter: show, onmouseleave: hide,
      }, elementLabel(e), " ", el("small", {}, [e.type, ...e.states].join(", "))));
    }
  }).catch((error) => list.replaceWith(el("p", { class: "bad" }, error.message)));
}

function go(index) {
  location.hash = `${run.run_id}/${index + 1}`;
}

async function route() {
  const [id, step] = location.hash.slice(1).split("/");
  try {
    if (!id) return await showRuns();
    if (!run || run.run_id !== id) {
      run = await get(`api/runs/${encodeURIComponent(id)}`);
      showRun();
    }
    if (!run.steps.length) return;
    selected = Math.min(Math.max((parseInt(step, 10) || 1) - 1, 0), run.steps.length - 1);
    showStep();
  } catch (error) {
    run = null;
    main.replaceChildren(el("h1", {}, "Could not open this page"), el("p", { class: "bad" }, error.message),
      el("p", {}, el("a", { href: "#" }, "Back to all runs")));
  }
}

addEventListener("hashchange", route);
addEventListener("keydown", (event) => {
  if (!run || !run.steps.length || event.ctrlKey || event.metaKey || event.altKey) return;
  const last = run.steps.length - 1;
  const next = {
    ArrowRight: selected + 1, ArrowLeft: selected - 1,
  }[event.key];
  if (next === undefined) return;
  event.preventDefault();
  if (next >= 0 && next <= last) go(next);
});
route();
