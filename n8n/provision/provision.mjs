#!/usr/bin/env node
/**
 * Provision n8n with the NexMarket automation, then start it.
 *
 *   node provision.mjs                      import credentials + workflows, then `n8n start`
 *   node provision.mjs --render-only DIR    only write the rendered files to DIR (no n8n needed)
 *
 * What it does, in order:
 *   1. Renders the workflow templates in NEXMARKET_WORKFLOWS_DIR, replacing the fixed
 *      placeholders __BACKEND_URL__, __NOTIFY_WEBHOOK_URL__ and __TIMEZONE__. Values are baked in at import
 *      time on purpose: n8n 2.x blocks $env in expressions, and a workflow should not be able
 *      to read the server's environment.
 *   2. Builds ONE credential (Header Auth: X-N8N-API-Key) from N8N_API_KEY. The webhook trigger
 *      and every backend HTTP node use it; no workflow contains the key itself.
 *   3. n8n import:credentials, import:workflow, then publish:workflow for every workflow.
 *   4. Starts n8n and forwards termination signals to it.
 *   5. If N8N_OWNER_EMAIL and N8N_OWNER_PASSWORD are set and n8n has no owner yet, creates the owner
 *      account through n8n's own setup endpoint (otherwise whoever opens the editor first becomes the owner).
 *
 * Environment:
 *   N8N_API_KEY                      required  key the backend expects in X-N8N-API-Key
 *   N8N_ENCRYPTION_KEY               required  (not in --render-only) encrypts stored credentials
 *   NEXMARKET_BACKEND_URL            default http://backend:8000
 *   NEXMARKET_NOTIFY_WEBHOOK_URL     optional  Slack/Discord/Teams-style incoming webhook for
 *                                              failure notices and the daily digest
 *   NEXMARKET_WORKFLOWS_DIR          default <this dir>/../workflows
 *   N8N_BIN                          default n8n (may include leading arguments)
 *   N8N_OWNER_EMAIL / N8N_OWNER_PASSWORD   optional; password needs 8+ chars, an upper-case letter and a digit
 */
import { spawn, spawnSync } from "node:child_process";
import { mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));

export const CREDENTIAL_ID = "nexmarket-backend-key";
export const KNOWN_PLACEHOLDERS = ["__BACKEND_URL__", "__NOTIFY_WEBHOOK_URL__", "__TIMEZONE__"];

const jsonEscape = (value) => JSON.stringify(value).slice(1, -1);

/** Pure: workflow template text + settings -> rendered workflow text. Throws on leftovers. */
export function renderWorkflow(text, { backendUrl, notifyWebhookUrl, timezone }, label = "workflow") {
  let out = text
    .replaceAll("__BACKEND_URL__", jsonEscape(backendUrl.replace(/\/+$/, "")))
    .replaceAll("__NOTIFY_WEBHOOK_URL__", jsonEscape(notifyWebhookUrl ?? ""))
    .replaceAll("__TIMEZONE__", jsonEscape(timezone || "Asia/Kolkata"));
  const left = out.match(/__[A-Z][A-Z0-9_]*__/g);
  if (left) throw new Error(`${label}: unreplaced placeholder(s) ${[...new Set(left)].join(", ")}`);
  JSON.parse(out); // the rendered text must still be valid JSON
  return out;
}

/** Pure: the credentials file n8n imports. */
export function buildCredentials(apiKey) {
  return [
    {
      id: CREDENTIAL_ID,
      name: "NexMarket Backend Key",
      type: "httpHeaderAuth",
      data: { name: "X-N8N-API-Key", value: apiKey },
    },
  ];
}

export function render({ workflowsDir, outDir, env }) {
  const apiKey = env.N8N_API_KEY;
  if (!apiKey) throw new Error("N8N_API_KEY is required (it must equal the backend N8N_API_KEY)");
  const settings = {
    backendUrl: env.NEXMARKET_BACKEND_URL || "http://backend:8000",
    notifyWebhookUrl: env.NEXMARKET_NOTIFY_WEBHOOK_URL || "",
    // Schedules ("daily 08:00") and report dates are local business time, not UTC.
    timezone: env.NEXMARKET_TIMEZONE || env.GENERIC_TIMEZONE || "Asia/Kolkata",
  };
  const files = readdirSync(workflowsDir).filter((f) => f.endsWith(".json")).sort();
  if (!files.length) throw new Error(`no workflow templates found in ${workflowsDir}`);

  const wfOut = path.join(outDir, "workflows");
  rmSync(outDir, { recursive: true, force: true });
  mkdirSync(wfOut, { recursive: true });
  const ids = [];
  for (const file of files) {
    const rendered = renderWorkflow(readFileSync(path.join(workflowsDir, file), "utf8"), settings, file);
    ids.push(JSON.parse(rendered).id);
    writeFileSync(path.join(wfOut, file), rendered);
  }
  const credentialsFile = path.join(outDir, "credentials.json");
  writeFileSync(credentialsFile, JSON.stringify(buildCredentials(apiKey)), { mode: 0o600 });
  return { workflowsDir: wfOut, credentialsFile, ids };
}

// N8N_BIN may be a command with leading arguments, e.g. "node /path/to/n8n/bin/n8n".
function split(command) {
  const [bin, ...lead] = command.split(" ").filter(Boolean);
  return { bin, lead };
}

function run(command, args, label) {
  const { bin, lead } = split(command);
  const result = spawnSync(bin, [...lead, ...args], { stdio: "inherit", env: process.env });
  if (result.status !== 0) throw new Error(`${label} failed (exit ${result.status})`);
}


/**
 * Create the n8n owner account once, if none exists. n8n 2.x ignores N8N_BASIC_AUTH_*; the owner account is the
 * only protection of the editor. Never throws: failure to create it is logged, n8n keeps running.
 */
export async function ensureOwner({ baseUrl, email, password, fetchImpl = fetch, attempts = 60, delayMs = 2000 }) {
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  for (let i = 0; i < attempts; i++) {
    try {
      const response = await fetchImpl(`${baseUrl}/rest/settings`);
      if (response.ok) {
        const settings = (await response.json()).data;
        if (!settings?.userManagement?.showSetupOnFirstLoad) return "already-set-up";
        const setup = await fetchImpl(`${baseUrl}/rest/owner/setup`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email, firstName: "NexMarket", lastName: "Owner", password }),
        });
        return setup.ok ? "created" : `failed:${setup.status}`;
      }
    } catch {
      /* n8n is not accepting connections yet */
    }
    await wait(delayMs);
  }
  return "timeout";
}

function scheduleOwnerSetup(env) {
  const email = env.N8N_OWNER_EMAIL;
  const password = env.N8N_OWNER_PASSWORD;
  if (!email || !password) return;
  if (password.length < 8 || !/[A-Z]/.test(password) || !/\d/.test(password)) {
    console.error("[provision] N8N_OWNER_PASSWORD needs 8+ characters, an upper-case letter and a digit; owner not created");
    return;
  }
  const port = env.N8N_PORT || "5678";
  ensureOwner({ baseUrl: `http://127.0.0.1:${port}`, email, password }).then((result) =>
    console.log(`[provision] n8n owner account: ${result}`),
  );
}

function main() {
  const renderOnly = process.argv.indexOf("--render-only");
  const env = process.env;
  const workflowsDir = env.NEXMARKET_WORKFLOWS_DIR || path.resolve(here, "..", "workflows");

  if (renderOnly !== -1) {
    const outDir = process.argv[renderOnly + 1];
    if (!outDir) throw new Error("--render-only needs an output directory");
    const { ids } = render({ workflowsDir, outDir: path.resolve(outDir), env });
    console.log(`rendered ${ids.length} workflows: ${ids.join(", ")}`);
    return;
  }

  if (!env.N8N_ENCRYPTION_KEY || env.N8N_ENCRYPTION_KEY.length < 16) {
    throw new Error("N8N_ENCRYPTION_KEY (16+ characters) is required so stored credentials stay decryptable");
  }
  const bin = env.N8N_BIN || "n8n";
  const staging = path.join(tmpdir(), "nexmarket-n8n-provision");
  const { workflowsDir: renderedDir, credentialsFile, ids } = render({ workflowsDir, outDir: staging, env });

  try {
    console.log(`[provision] importing credential "${CREDENTIAL_ID}"`);
    run(bin, ["import:credentials", `--input=${credentialsFile}`], "import:credentials");
    console.log(`[provision] importing ${ids.length} workflows`);
    // --activeState=fromJson only works in queue/multi-main mode, so import inactive and
    // publish each workflow explicitly below (publishing from the CLI needs no running n8n).
    run(bin, ["import:workflow", "--separate", `--input=${renderedDir}`], "import:workflow");
    for (const id of ids) {
      console.log(`[provision] publishing ${id}`);
      run(bin, ["publish:workflow", `--id=${id}`], `publish:workflow ${id}`);
    }
  } finally {
    rmSync(staging, { recursive: true, force: true }); // never leave the key on disk
  }

  console.log("[provision] starting n8n");
  const { bin: startBin, lead } = split(bin);
  const child = spawn(startBin, [...lead, "start"], { stdio: "inherit", env: process.env });
  for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => child.kill(signal));
  scheduleOwnerSetup(env);
  child.on("exit", (code, signal) => process.exit(code ?? (signal ? 1 : 0)));
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    main();
  } catch (error) {
    console.error(`[provision] ${error.message}`);
    process.exit(1);
  }
}
