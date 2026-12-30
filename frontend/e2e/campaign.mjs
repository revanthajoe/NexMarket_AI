import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { randomBytes, scryptSync } from "node:crypto";
import { mkdtemp, rm } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { test } from "node:test";
import { setTimeout } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const frontend = fileURLToPath(new URL("../", import.meta.url));
const backend = resolve(frontend, "../backend");

async function freePort() {
  const listener = createServer();
  await new Promise((resolveListen, reject) => listener.once("error", reject).listen(0, "127.0.0.1", resolveListen));
  const { port } = listener.address();
  await new Promise((resolveClose) => listener.close(resolveClose));
  return port;
}

function start(program, args, cwd, settings) {
  const child = spawn(program, args, {
    cwd, env: { ...process.env, ...settings }, stdio: ["ignore", "pipe", "pipe"],
    detached: process.platform !== "win32", windowsHide: true,
  });
  let lastOutput = "";
  child.on("error", (error) => { lastOutput += String(error); });
  for (const stream of [child.stdout, child.stderr]) {
    stream.on("data", (chunk) => { lastOutput = (lastOutput + chunk).slice(-3500); });
  }
  return { child, output: () => lastOutput };
}

function stop({ child }) {
  if (!child.pid || child.exitCode !== null) return;
  if (process.platform === "win32") {
    spawnSync("taskkill.exe", ["/PID", String(child.pid), "/T", "/F"], { windowsHide: true });
  } else {
    try { process.kill(-child.pid, "SIGTERM"); } catch (error) {
      if (error.code !== "ESRCH") throw error;
    }
  }
}

async function ready(url, server) {
  for (let attempt = 0; attempt < 120 && server.child.exitCode === null; attempt++) {
    try {
      if ((await fetch(url, { signal: AbortSignal.timeout(1_000) })).ok) return;
    } catch {}
    await setTimeout(500);
  }
  throw new Error(`Service at ${url} did not start.\n${server.output()}`);
}

test("owner can create and edit a campaign, then publish in mock mode", { timeout: 150_000 }, async () => {
  const temp = await mkdtemp(join(tmpdir(), "nexmarket-browser-"));
  const servers = [];
  let browser;
  try {
    const backendPort = await freePort();
    const frontendPort = await freePort();
    const backendOrigin = `http://127.0.0.1:${backendPort}`;
    const frontendOrigin = `http://127.0.0.1:${frontendPort}`;
    const key = randomBytes(32).toString("hex");
    const password = randomBytes(12).toString("hex");
    const salt = randomBytes(16);
    const hash = `scrypt$${salt.toString("hex")}$${scryptSync(password, salt, 64).toString("hex")}`;
    const python = process.env.NEXMARKET_E2E_PYTHON || (process.platform === "win32"
      ? join(backend, ".venv/Scripts/python.exe") : join(backend, ".venv/bin/python"));
    const api = start(python, ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(backendPort)], backend, {
      APP_ENV: "development", USE_SQLITE_FALLBACK: "true", SQLITE_DB_PATH: join(temp, "fixture.db"),
      POSTER_UPLOAD_DIR: join(temp, "posters"), SOCIAL_MODE: "mock", IMAGE_PROVIDER: "mock",
      WORKER_IN_PROCESS: "false", SCHEDULER_ENABLED: "false", AI_PREWARM_ON_STARTUP: "false",
      LIVE_PUBLISHING_ENABLED: "false", AUTO_PUBLISH_LIVE: "false", N8N_WEBHOOK_BASE: "",
      APP_API_KEY: key, ALLOW_INSECURE_DEV_AUTH: "false",
    });
    servers.push(api);
    await ready(`${backendOrigin}/health`, api);
    const web = start(process.execPath, ["node_modules/next/dist/bin/next", "dev", "-H", "127.0.0.1", "-p", String(frontendPort)], frontend, {
      ADMIN_USERNAME: "browser-audit", ADMIN_PASSWORD_HASH: hash.replaceAll("$", "\\$"), SESSION_SECRET: randomBytes(32).toString("hex"),
      APP_API_KEY: key, ALLOW_INSECURE_DEV_AUTH: "false", SESSION_COOKIE_SECURE: "false",
      BACKEND_API_URL: backendOrigin, NEXT_PUBLIC_API_URL: "/api/backend",
      NEXT_PUBLIC_MEDIA_ORIGIN: backendOrigin, NEXT_TELEMETRY_DISABLED: "1",
    });
    servers.push(web);
    await ready(`${frontendOrigin}/login`, web);
    browser = await chromium.launch({ channel: process.env.NEXMARKET_E2E_BROWSER || undefined });
    const page = await browser.newPage();
    const failedRequests = [];
    page.on("response", (response) => {
      if (response.status() >= 400 && response.url().startsWith(frontendOrigin)) {
        failedRequests.push(`${response.status()} ${new URL(response.url()).pathname}`);
      }
    });
    await page.goto(`${frontendOrigin}/campaign/new`);
    assert.match(page.url(), /\/login\?/);
    assert.equal(new URL(page.url()).origin, frontendOrigin);
    await page.waitForLoadState("networkidle");
    await page.getByLabel("Username").fill("browser-audit");
    await page.getByLabel("Password").fill(password);
    const signIn = page.waitForResponse((response) => response.url().endsWith("/api/auth/login"));
    await page.getByRole("button", { name: "Sign in" }).click();
    const login = await signIn;
    if (login.status() !== 200) {
      assert.fail(`Sign-in returned ${login.status()}: ${await login.text()}\n${web.output()}\n${api.output()}`);
    }
    await page.waitForURL("**/campaign/new");
    await page.getByLabel("Campaign Name").fill("Browser delivery");
    await page.getByLabel("Product / Service Name").fill("Team Planner");
    await page.getByLabel("Product Description").fill("A shared planner for small teams.");
    await page.getByLabel("Offer / Promotion").fill("Free trial today");
    await page.getByLabel("Target Audience").fill("Small agencies");
    await page.getByRole("switch", { name: "Auto-run full AI pipeline" }).click();
    await page.getByRole("button", { name: "Launch Campaign" }).click();
    await page.waitForURL(/\/campaign\/[\w-]{36}$/);
    await page.getByRole("button", { name: "Edit campaign" }).click();
    await page.getByLabel("Campaign name").fill("Edited browser delivery");
    await page.getByRole("button", { name: "Save campaign" }).click();
    await page.getByRole("heading", { name: "Edited browser delivery" }).waitFor();
    const cid = page.url().split("/").at(-1);
    const logo = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAMAAAADCAIAAADZSiLoAAAAE0lEQVR4nGN0rX3IAAZMEAqFBQAtsAGplisaWgAAAABJRU5ErkJggg==", "base64");
    const uploaded = await page.request.post(`${frontendOrigin}/api/backend/brand-kit/${cid}/upload`, {
      multipart: { asset_type: "logo", file: { name: "logo.png", mimeType: "image/png", buffer: logo } },
    });
    assert.equal(uploaded.status(), 200, await uploaded.text());
    await page.getByRole("button", { name: "Posting", exact: true }).click();
    await page.getByRole("button", { name: "Post Now" }).click();
    await page.getByRole("button", { name: "Confirm", exact: true }).click();
    const historyUrl = `${frontendOrigin}/api/backend/posting/campaign/${cid}`;
    let posts = [];
    for (let attempt = 0; attempt < 30; attempt++) {
      const response = await page.request.get(historyUrl);
      assert.equal(response.status(), 200, `${await response.text()} at ${page.url()}\n${failedRequests.join("\n")}\n${web.output()}\n${api.output()}`);
      posts = await response.json();
      if (posts.some((post) => post.status === "posted")) break;
      await setTimeout(350);
    }
    assert.equal(posts.length, 1);
    assert.equal(posts[0].status, "posted");
    assert.equal(posts[0].is_mock, true);
    const generated = await page.request.post(`${frontendOrigin}/api/backend/posters/generate`, {
      data: { campaign_id: cid, variations: 1 },
    });
    assert.equal(generated.status(), 200, await generated.text());
    const [draft] = await generated.json();
    const legacyPath = new URL(draft.image_url).pathname;
    const draftUrl = `${frontendOrigin}/api/backend/poster-media/${legacyPath.split("/").at(-1)}`;
    assert.equal((await page.request.get(`${backendOrigin}${legacyPath}`)).status(), 404);
    const media = await page.request.get(draftUrl);
    assert.equal(media.status(), 200);
    assert.match(media.headers()["content-type"], /^image\/png/);
    await page.request.post(`${frontendOrigin}/api/auth/logout`);
    assert.equal((await page.request.get(historyUrl)).status(), 401);
    assert.equal((await page.request.head(draftUrl)).status(), 401);
  } finally {
    await browser?.close();
    for (const server of servers.reverse()) stop(server);
    await rm(temp, { recursive: true, force: true, maxRetries: 3 });
  }
});
