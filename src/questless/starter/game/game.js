// SPDX-License-Identifier: MIT. Copyright (c) 2026 Adrian Diez Cuadrado
//
// A small trading game on a Questless world. You start with some coin and nothing else. People
// post jobs when they can't get what they need; you find the goods, deliver them and get paid.
//
// The world runs in `questless serve`. This page only asks it questions and tells it what the
// player does, so a game in any other engine would make the same calls. They are listed in
// https://github.com/Adiezc/questless/blob/main/docs/GAME_API.md
"use strict";

// ---- Talking to the world ----------------------------------------------------------------------

// If the world has a password (QUESTLESS_TOKEN), open the page as http://…/#token=the-password
const token = new URLSearchParams(location.hash.slice(1)).get("token");

async function call(path, body) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  let response;
  try {
    response = await fetch(`/v1/${path}`, {
      method: body ? "POST" : "GET",
      headers,
      body: body && JSON.stringify(body),
    });
  } catch {
    throw new Error("The world isn't answering. Is `questless serve` still running?");
  }
  const answer = await response.json();
  if (!response.ok) throw new Error(sentence(answer.error.message));
  return answer;
}

const act = (action, args) => call("actions", { action, args });

// ---- What the page knows -----------------------------------------------------------------------

let world, player, jobs; // the latest answers from the world
let news = []; // events so far, oldest first
let run = null; // changes when the world starts again and event numbers go back to 1
let busy = false; // a button was pressed and its result isn't drawn yet
let unanswered = false; // the message on screen says the world isn't answering
let queue = Promise.resolve(); // everything that redraws the page waits its turn here
const why = new Map(); // job id -> its explanation, while it's open
const amounts = new Map(); // good -> what's typed in its box
const prices = new Map(); // good -> what it would cost to get all you're still short of

async function refresh() {
  [world, player, jobs] = await Promise.all([
    call("world"),
    call("player"),
    call("contracts").then((answer) => answer.contracts),
  ]);
  const seen = news.length ? news[news.length - 1].seq : 0;
  let answer = await call(`events?since=${run === world.run ? seen : 0}`);
  if (run !== answer.run) {
    if (run !== null) answer = await call("events"); // a new world: read it from the start
    run = answer.run;
    news = [];
    why.clear();
  }
  news.push(...answer.events);

  prices.clear();
  const goods = new Set(jobs.filter((job) => job.status === "accepted" && supplied(job)).map((job) => job.good));
  await Promise.all([...goods].filter((good) => short(good) > 0).map(async (good) => {
    prices.set(good, await call(`quote?good=${good}&qty=${short(good)}`));
  }));
  draw();
}

// The further kinds in docs/QUESTS.md. This page shows them but has no buttons for doing them.
const further = (job) => ["guard", "investigate", "truce"].includes(job.kind);
const held = (good) => player.goods[good] ?? 0;
const coming = (good) => player.caravans.filter((c) => c.good === good).reduce((sum, c) => sum + c.qty, 0);
const supplied = (job) => job.kind !== "transport" && !further(job); // you bring the goods yourself
const missing = (job) => (!supplied(job) ? 0 : Math.max(job.qty - held(job.good), 0));

// What all your jobs together still need of a good, beyond what you hold and have ordered.
function short(good) {
  const needed = jobs.filter((job) => job.status === "accepted" && job.good === good && supplied(job));
  return needed.reduce((sum, job) => sum + job.qty, 0) - held(good) - coming(good);
}

// ---- Doing things ------------------------------------------------------------------------------

// Run one thing at a time, show what came of it, and draw the world as it is now.
function attempt(work) {
  if (busy) return;
  busy = true; // buttons stay enabled but do nothing, so the keyboard keeps its place
  document.body.setAttribute("aria-busy", "true");
  queue = queue.then(async () => {
    let result = "";
    let problem = false;
    for (const step of [async () => (result = (await work()) ?? ""), refresh]) {
      try {
        await step();
      } catch (error) {
        result = error.message;
        problem = true;
      }
    }
    busy = false;
    document.body.removeAttribute("aria-busy");
    unanswered = false;
    say(result, problem);
  });
}

function say(text, problem = false) {
  const message = document.getElementById("message");
  message.textContent = text;
  message.classList.toggle("problem", problem);
}

async function nextDay() {
  const { posted } = await call("step", { days: 1 });
  if (posted.length) return posted.length === 1 ? "A new job is up." : `${posted.length} new jobs are up.`;
}

// Let days pass until someone posts a job, or ten have gone by.
async function wait() {
  for (let i = 0; i < 10; i++) {
    const { posted } = await call("step", { days: 1 });
    if (posted.length) return "Someone needs help.";
  }
  return "Ten quiet days went by.";
}

async function buy(good, qty) {
  const { result } = await act("buy", { good, qty });
  const short = result < qty ? " Sellers part with only so much in a day." : "";
  return `Bought ${result} ${words(good)}.${short}`;
}

async function sell(good, qty) {
  const { result } = await act("sell", { good, qty });
  const short = result < qty ? " Nobody wants more today." : "";
  return `Sold ${result} ${words(good)}.${short}`;
}

async function order(good, qty) {
  const { result } = await act("caravan", { good, qty });
  return `Ordered ${qty} ${words(good)}. It arrives on day ${result}.`;
}

async function explain(job) {
  if (why.delete(job.id)) return;
  why.set(job.id, (await call(`contracts/${job.id}`)).why);
}

// ---- Drawing -----------------------------------------------------------------------------------

function draw() {
  document.title = world.name;
  text("name", world.name);
  const day = Math.min(world.day, world.days);
  const hungry = world.hungry ? `${world.hungry} of ${world.people} people are ${world.labels.hungry}` : "nobody goes without";
  text("situation", `Day ${world.day > world.days ? world.day : `${day} of ${world.days}`}: ${hungry}`);
  fill("purse", stat("Coin", player.coin), stat("Made", signed(player.coin - player.started_with)));

  const next = document.getElementById("next");
  next.hidden = world.seconds_per_day !== null; // its days pass on their own

  drawEnding();
  drawBoard();
  drawMarket();
  drawNews();
  fill("credits", "Built from ", ...world.credits.flatMap((c, i) => [i ? ", " : "", credit(c)]), ".");
}

function credit(c) {
  const name = /^https?:/.test(c.url ?? "") ? el("a", { href: c.url, "data-key": `credit ${c.url}` }, c.name) : c.name;
  return el("span", {}, name, ` by ${c.by} (${c.licence})`);
}

function drawBoard() {
  const mine = jobs.filter((job) => job.status === "accepted");
  const open = jobs.filter((job) => job.status === "open").sort((a, b) => a.deadline - b.deadline);
  const cards = [...mine, ...open].map(card);
  if (!cards.length) {
    cards.push(
      el("p", { class: "soft" }, "Nobody needs help today. Trouble will come."),
      el("div", { class: "buttons" }, world.seconds_per_day === null && button("wait", "Wait until someone does", wait)),
    );
  }
  fill("board", ...cards);
}

function card(job) {
  const mine = job.status === "accepted";
  const left = job.deadline - world.day; // it closes as this reaches 0, before that day's work
  const task = job.kind === "transport" ? `${job.qty} ${words(job.good)} hauled to market`
    : job.kind === "guard" ? `${job.qty} ${words(job.good)} guarded on the road`
    : job.kind === "investigate" ? "someone to find a thief"
    : job.kind === "truce" ? "a truce with the robbers" : `${job.qty} ${words(job.good)}`;
  const need = missing(job);
  const chain = why.get(job.id);
  const quote = job.quote;

  return el("article", { class: mine ? "job mine" : "job" },
    el("h3", {}, `${job.requester_name} needs ${task}`),
    el("p", { class: "terms" },
      el("span", {}, `Pays ${job.reward} coin`),
      el("span", { class: left <= 3 ? "alarm" : "" }, left < 1 ? "Time is up" : left === 1 ? "Last day" : `${left} days left`),
      further(job) && el("span", {}, "This page can't do jobs of this kind"),
      !quote && !mine && !further(job) && el("span", {}, "No way to get it in time"),
      quote && !mine && !further(job) && el("span", {}, `${quote.profit >= 0 ? "Profit" : "Loss"} about ${Math.abs(quote.profit)}`),
      mine && supplied(job) && el("span", {}, `You hold ${held(job.good)} of ${job.qty}`),
    ),
    el("div", { class: "buttons" },
      ...(left < 1 ? [] : mine ? supply(job, need) : further(job) ? [] : [
        button(`accept ${job.id}`, "Take the job", () => act("accept", { contract_id: job.id }).then(() => "The job is yours."), "main"),
      ]),
      button(`why ${job.id}`, chain ? "Hide why" : "Why?", () => explain(job), "link"),
    ),
    chain && el("ol", { class: "why" }, ...chain.map((line) => el("li", {}, line))),
  );
}

// What to do next on a job you have taken.
function supply(job, need) {
  const buttons = [];
  if (further(job)) {
    // Only giving it back.
  } else if (need === 0) {
    buttons.push(button(`deliver ${job.id}`, "Deliver", () => act("deliver", { contract_id: job.id }).then(() => "Delivered and paid."), "main"));
  } else {
    const lacking = short(job.good); // several jobs may need the same good
    const price = prices.get(job.good);
    if (coming(job.good)) {
      const next = player.caravans.find((c) => c.good === job.good);
      buttons.push(el("span", {}, `${coming(job.good)} on the way, next due day ${next.arrives}`));
    }
    if (lacking > 0 && world.day + world.caravan_days >= job.deadline) {
      buttons.push(el("span", { class: "alarm" }, "Too late to order it in"));
    } else if (lacking > 0 && price?.caravan != null) {
      buttons.push(button(`order ${job.id}`, `Order ${lacking} for ${price.caravan} (${world.caravan_days} days)`, () => order(job.good, lacking), "main"));
    }
    if (lacking > 0 && price?.market != null) {
      buttons.push(button(`buy ${job.id}`, `Buy here for about ${price.market}`, () => buy(job.good, lacking)));
    }
  }
  buttons.push(button(`return ${job.id}`, "Give it back", () => act("abandon", { contract_id: job.id }).then(() => "You gave the job back."), "link"));
  return buttons;
}

function drawMarket() {
  fill("market", ...world.goods.map((good) => {
    const change = Math.round((good.price / good.base - 1) * 100);
    const box = el("input", { type: "number", min: 1, max: 9999, "aria-label": `How many ${words(good.id)}`, "data-key": `amount ${good.id}` });
    box.value = amounts.get(good.id) ?? 10;
    box.addEventListener("input", () => amounts.set(good.id, box.value));
    const amount = () => Math.floor(Number(box.value));
    return el("div", { class: "good" },
      el("div", { class: "row" },
        el("b", {}, sentence(words(good.id))),
        el("span", { class: change >= 25 ? "alarm" : "" }, `${good.price} coin (${change === 0 ? "normal" : `${signed(change)}%`})`),
      ),
      el("p", { class: "soft" }, `You hold ${held(good.id)}`),
      el("div", { class: "buttons" },
        box,
        button(`buy ${good.id}`, "Buy", () => buy(good.id, amount())),
        button(`sell ${good.id}`, "Sell", () => sell(good.id, amount())),
        button(`order ${good.id}`, "Order in", () => order(good.id, amount())),
      ),
    );
  }));
}

function drawNews() {
  const shown = news.filter((e) => e.type !== "day.ended").slice(-40).reverse();
  fill("news", ...shown.map((e) => el("li", { class: e.type === "shock.started" ? "alarm" : "" },
    el("time", {}, `Day ${e.day}`), sentence(e.text))));
}

function drawEnding() {
  const ending = document.getElementById("ending");
  ending.hidden = world.day < world.days;
  if (ending.hidden) return;
  const delivered = news.filter((e) => e.type === "contract.delivered").length;
  const lost = news.filter((e) => e.type === "contract.expired").length;
  fill("ending",
    el("h2", {}, `${world.days} days are up`),
    el("p", {}, `You helped ${delivered} ${delivered === 1 ? "time" : "times"} and ${player.coin >= player.started_with ? "made" : "lost"} ${Math.abs(player.coin - player.started_with)} coin. ${lost} ${lost === 1 ? "job" : "jobs"} ran out of time.`),
    el("p", { class: "soft" }, "The world doesn't stop: carry on if you like."),
    el("div", { class: "buttons" }, button("restart", "Start again from day 0", () => call("restart", {}).then(() => "A new start."), "main")),
  );
}

// ---- Small helpers -----------------------------------------------------------------------------

// Text always goes in as text, never as HTML, so a name in a world file can't run anything.
function el(tag, attributes, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) if (value !== "") node.setAttribute(name, value);
  node.append(...children.filter((child) => child != null && child !== false));
  return node;
}

function button(key, label, work, kind = "") {
  const node = el("button", { type: "button", class: kind, "data-key": key }, label);
  node.addEventListener("click", () => attempt(work));
  return node;
}

// Replace what's inside an element, keeping the keyboard where it was. If that button is gone, move
// to the next one for the same job or good ("accept C-0001" to "order C-0001").
function fill(id, ...children) {
  const parent = document.getElementById(id);
  const key = parent.contains(document.activeElement) ? document.activeElement.dataset.key : null;
  parent.replaceChildren(...children);
  if (!key) return;
  const buttons = [...parent.querySelectorAll("[data-key]")];
  const about = key.split(" ").pop();
  const next = buttons.find((node) => node.dataset.key === key) ?? buttons.find((node) => node.dataset.key.endsWith(` ${about}`));
  (next ?? document.getElementById("next")).focus();
}

const stat = (label, value) => el("div", {}, el("dt", {}, label), el("dd", {}, String(value)));
const text = (id, value) => (document.getElementById(id).textContent = value);
const words = (id) => id.replaceAll("_", " ");
const sentence = (s) => s.charAt(0).toUpperCase() + s.slice(1);
const signed = (n) => (n > 0 ? `+${n}` : n < 0 ? `−${-n}` : "0");

// ---- Start -------------------------------------------------------------------------------------

document.getElementById("next").addEventListener("click", () => attempt(nextDay));
attempt(async () => {});

// Look for news every few seconds: the world's days may pass on their own, and other programs
// can act in the same world.
setInterval(() => {
  if (busy || document.hidden) return;
  queue = queue.then(async () => {
    try {
      const now = await call("world");
      // Compare with the world as drawn: a day may have passed while the page was reading it.
      if (now.run !== world?.run || now.last_event !== world.last_event) await refresh();
      if (unanswered) say("");
      unanswered = false;
    } catch (error) {
      say(error.message, true);
      unanswered = true;
    }
  });
}, 3000);
