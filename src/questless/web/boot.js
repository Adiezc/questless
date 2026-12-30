// SPDX-License-Identifier: MIT. Copyright (c) 2026 Adrian Diez Cuadrado
//
// Made by `questless web`. Runs the Questless engine inside this page and answers the game's
// requests to /v1/ itself, so the game works as it does with `questless serve` but needs no server.
// The world is kept in this browser, so closing the page doesn't lose it.
"use strict";

(() => {
  const settings = SETTINGS_GO_HERE;
  const elsewhere = window.fetch.bind(window);
  const world = start();
  world.catch(() => {}); // each request reports it

  window.fetch = async (input, options) => {
    const { origin, pathname, search } = new URL(input?.url ?? input, document.baseURI);
    if (origin !== location.origin || !pathname.startsWith("/v1/")) return elsewhere(input, options);
    const request = new Request(input, options ?? {});
    const body = await request.text();
    let problem = "This page couldn't load its world. Check your connection and load it again, or try a newer browser.";
    let status, answer, save;
    try {
      const page = await world;
      problem = "Something went wrong inside the world.";
      [status, answer, save] = JSON.parse(page.answer(request.method, pathname + search, body));
    } catch (error) {
      console.error(error);
      status = 500;
      answer = { error: { code: "internal", message: `${problem} (${String(error.message ?? error).trim().split("\n").pop()})` } };
    }
    if (save) keep(settings.save, save);
    return new Response(JSON.stringify(answer), { status, headers: { "Content-Type": "application/json" } });
  };

  async function start() {
    const note = document.createElement("p");
    note.setAttribute("role", "status");
    note.textContent = "Waking the world up. The first time, this can take a minute on a slow connection.";
    note.style.cssText = "position:fixed;inset:auto 0 0;margin:0;padding:1rem;background:#17302d;color:#fff;font:1rem/1.4 system-ui,sans-serif;text-align:center;z-index:9999";
    const show = () => document.body.append(note);
    if (document.body) show();
    else addEventListener("DOMContentLoaded", show);
    try {
      const at = (path) => new URL(path, document.baseURI).href;
      const base = at(settings.pyodide);
      const [{ loadPyodide }, engine] = await Promise.all([
        import(`${base}pyodide.mjs`),
        elsewhere(at(settings.engine)).then((response) => {
          if (!response.ok) throw new Error(`${settings.engine}: ${response.status}`);
          return response.json();
        }),
      ]);
      const python = await orWhy(() => loadPyodide({ indexURL: base }));
      const home = "/questless-engine";
      const files = {
        ...engine.files,
        // So the engine knows its own version, as it does when installed.
        [`questless-${engine.version}.dist-info/METADATA`]: `Metadata-Version: 2.1\nName: questless\nVersion: ${engine.version}\n`,
      };
      for (const [path, text] of Object.entries(files)) {
        const full = `${home}/${path}`;
        python.FS.mkdirTree(full.slice(0, full.lastIndexOf("/")));
        python.FS.writeFile(full, text);
      }
      python.runPython(`import sys; sys.path.insert(0, "${home}")`);
      const before = saved();
      const page = python.pyimport("questless.web.page").Page(engine.world, before);
      if (page.lost) keep(`${settings.save}-old`, before); // rather than write over it
      return page;
    } finally {
      note.remove();
      removeEventListener("DOMContentLoaded", show);
    }
  }

  // When the engine's biggest file can't be fetched, or the browser is too old for it, Pyodide logs
  // that and then waits for ever. This passes the reason on.
  function orWhy(load) {
    const real = WebAssembly.instantiateStreaming;
    return new Promise((resolve, reject) => {
      WebAssembly.instantiateStreaming = (...args) => {
        const made = real.apply(WebAssembly, args);
        made.catch(reject);
        return made;
      };
      load().then(resolve, reject);
    }).finally(() => { WebAssembly.instantiateStreaming = real; });
  }

  // Storage can be full or switched off. The game still works, but forgets when the page closes.
  function saved() {
    try {
      return localStorage.getItem(settings.save);
    } catch {
      return null;
    }
  }

  function keep(name, save) {
    try {
      localStorage.setItem(name, save);
    } catch {}
  }
})();
