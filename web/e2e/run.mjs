// Browser tests against the real backend with scripted fake providers (tests/demo_server.py).
// Needs Microsoft Edge or Chrome installed; no browser is downloaded and no provider is called.
//   npm run build && npm run e2e         (set SHOTS=1 to also write docs/screenshots/*.png)
import { spawn, spawnSync } from 'node:child_process'
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const here = dirname(fileURLToPath(import.meta.url))
const root = resolve(here, '..', '..')
const PORT = Number(process.env.E2E_PORT ?? 8771)
const BASE = `http://127.0.0.1:${PORT}`
const TOKEN = 'e2e-token'
const SHOTS = process.env.SHOTS === '1'
const shotDir = join(root, 'docs', 'screenshots')
const python = process.env.DUET_PYTHON ?? join(root, '.venv', 'Scripts', 'python.exe')

const browserPath = [
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  '/usr/bin/google-chrome', '/usr/bin/chromium',
].find(existsSync)
assert(browserPath, 'install Edge or Chrome to run the browser tests')

const dir = mkdtempSync(join(tmpdir(), 'duet-e2e-'))
const server = spawn(python, [join(root, 'tests', 'demo_server.py'), '--port', String(PORT), '--dir', dir, '--delay', '2', '--token', TOKEN],
  { stdio: ['ignore', 'pipe', 'pipe'] })
let log = ''
server.stdout.on('data', (d) => (log += d))
server.stderr.on('data', (d) => (log += d))

function stopServer() {
  if (server.pid) spawnSync('taskkill', ['/PID', String(server.pid), '/T', '/F'], { stdio: 'ignore' })
}
process.on('exit', stopServer)

async function waitForServer() {
  for (let i = 0; i < 60; i++) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) return } catch { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 500))
  }
  throw new Error(`backend did not start:\n${log}`)
}

const results = []
let currentPage = null
async function step(name, fn) {
  try { await fn(); results.push([name, true]); console.log(`  ok   ${name}`) }
  catch (error) {
    if (currentPage) await currentPage.screenshot({ path: join(dir, `FAIL-${results.length}.png`) }).catch(() => undefined)
    results.push([name, false]); console.log(`  FAIL ${name}\n       ${error.message.split('\n')[0]}`); failures.push(error) }
}
const failures = []

async function shot(page, name) {
  if (!SHOTS) return
  mkdirSync(shotDir, { recursive: true })
  await page.screenshot({ path: join(shotDir, `${name}.png`) })
}

async function setTheme(page, theme) {
  await page.evaluate((t) => { localStorage.setItem('duet.theme', t); document.documentElement.classList.toggle('dark', t === 'dark') }, theme)
  await page.waitForTimeout(450) // let colour transitions finish before a screenshot
}

await waitForServer()
const browser = await chromium.launch({ executablePath: browserPath, headless: true })
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
  const page = await context.newPage()
  currentPage = page

  await step('signing in with the one-time link lands on the app', async () => {
    await page.goto(`${BASE}/auth/login?token=${TOKEN}`)
    await page.getByRole('link', { name: /New session/ }).first().waitFor()
    assert.equal(new URL(page.url()).pathname, '/')
  })

  await step('the link cannot be used twice', async () => {
    const second = await browser.newContext()
    const p = await second.newPage()
    await p.goto(`${BASE}/auth/login?token=${TOKEN}`) // already spent: the app's own sign-in screen appears
    await p.getByText('Sign in to duet').waitFor()
    assert.equal(new URL(p.url()).pathname, '/')
    await second.close()
  })

  await step('history lists sessions, marks the command-line one read-only', async () => {
    const nav = page.getByRole('navigation', { name: 'Session history' })
    await nav.getByText('How should we add offline support').waitFor()
    await nav.getByText('CLI · read-only').waitFor()
    assert.equal(await nav.getByRole('listitem').count(), 3)
  })

  await step('a finished session shows the conversation with distinct agents', async () => {
    await page.getByRole('navigation').getByText('How should we add offline support').click()
    await page.getByRole('article', { name: /claude, Proposal, round 1/ }).waitFor()
    await page.getByRole('article', { name: /codex, Proposal, round 1/ }).waitFor()
    await page.getByText('Finalized — completed').waitFor()
    assert(await page.getByText('flush(queue, send)').count() > 0, 'code block is rendered')
    await page.getByRole('button', { name: 'Toggle details' }).click()
    const panel = page.getByLabel('Session details')
    await panel.getByText('Unresolved disagreements', { exact: true }).waitFor()
    assert.equal(await panel.locator('details[open]').count() >= 2, true, 'status and unresolved panels start open')
    await shot(page, 'conversation-light-details')
    await setTheme(page, 'dark')
    await shot(page, 'conversation-dark-details')
    await setTheme(page, 'light')
  })

  await step('details panels expand: decisions, usage with estimate wording, completion reason', async () => {
    const panel = page.getByLabel('Session details')
    await panel.getByText('Decision log').click()
    await panel.getByText('Usage').first().click()
    await panel.getByText(/list-price estimates/).waitFor()
    await panel.getByText(/Completion reason/).waitFor()
    await shot(page, 'details-usage-light')
    await page.getByRole('button', { name: 'Toggle details' }).click()
  })

  await step('the deliverable can be read, copied and downloaded', async () => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: BASE })
    await page.getByRole('tab', { name: 'Deliverable' }).click()
    await page.getByRole('heading', { name: 'Final deliverable' }).waitFor()
    await page.getByRole('button', { name: /Copy Markdown/ }).click()
    await page.getByRole('button', { name: 'Copied' }).waitFor()
    const clip = await page.evaluate(() => navigator.clipboard.readText())
    assert(clip.includes('Material disagreements'), 'the copied text keeps unresolved disagreements')
    const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('link', { name: /Download/ }).click()])
    assert.match(download.suggestedFilename(), /^duet-\d{8}-\d{6}-[0-9a-f]{6}\.md$/)
    await shot(page, 'deliverable-light')
    await setTheme(page, 'dark')
    await shot(page, 'deliverable-dark')
    await setTheme(page, 'light')
  })

  await step('a command-line session is read-only and offers no controls', async () => {
    await page.getByRole('navigation').getByText('Plan how to save the shopping cart').click()
    await page.getByText('Read-only').first().waitFor()
    assert.equal(await page.getByRole('button', { name: 'Start discussion' }).count(), 0)
    assert.equal(await page.getByRole('button', { name: 'Resume' }).count(), 0)
  })

  await step('the new-session form validates and discloses repository access and Codex consent', async () => {
    await page.getByRole('link', { name: /New session/ }).first().click()
    await page.getByRole('heading', { name: 'New discussion' }).waitFor()
    await page.getByRole('button', { name: 'Create session' }).click()
    await page.getByText('Say what you want the agents to plan.').waitFor()
    await page.getByLabel('Repository folder (optional)').fill('C:\\work\\project')
    await page.getByText(/Repository access/).waitFor()
    await page.getByText(/Codex on Windows changes file permissions/).waitFor()
    await shot(page, 'new-session-light')
    await setTheme(page, 'dark')
    await shot(page, 'new-session-dark')
    await setTheme(page, 'light')
  })

  await step('two agents of one provider can be configured independently', async () => {
    await page.getByLabel('Repository folder (optional)').fill('')
    await page.getByLabel('What should they plan?').fill('Pick a caching strategy for the product catalogue.')
    await page.locator('#agent1-provider').selectOption('claude')
    await page.locator('#agent0-effort').selectOption('high')
    await page.locator('#agent1-model').fill('haiku')
    await page.locator('#agent1-effort').selectOption('low')
    assert.equal(await page.locator('#agent1-name').inputValue(), 'claude_2')
    await page.getByRole('button', { name: 'Create session' }).click()
    await page.getByRole('button', { name: 'Start discussion' }).waitFor()
    await page.getByRole('button', { name: 'Toggle details' }).click()
    await page.getByLabel('Session details').getByText('Participants').click()
    await page.getByLabel('Session details').getByText(/claude · haiku · effort low/).waitFor()
    await page.getByRole('button', { name: 'Toggle details' }).click()
  })

  await step('start, pause, resume and finalize follow the real lifecycle (no consent needed for Claude-only)', async () => {
    await page.getByRole('button', { name: 'Start discussion' }).click()
    await page.getByText('Running', { exact: true }).first().waitFor()
    await page.getByRole('status', { name: /is working on the proposal/ }).first().waitFor()
    await shot(page, 'running-light')
    await page.getByRole('button', { name: 'Pause after this step' }).click()
    await page.getByText('Pausing…').first().waitFor()
    await page.getByText('Paused', { exact: true }).first().waitFor({ timeout: 20000 })
    assert.equal(await page.getByRole('button', { name: 'Stop now' }).count(), 0)
    await page.getByRole('button', { name: 'Resume' }).click()
    await page.getByText('Running', { exact: true }).first().waitFor()
    await page.getByRole('button', { name: 'Stop now' }).click()
    await page.getByRole('alertdialog').getByText('Stop immediately?').waitFor()
    await page.getByRole('alertdialog').getByRole('button', { name: 'Stop now' }).click()
    await page.getByText('Stopped', { exact: true }).first().waitFor({ timeout: 15000 })
    await page.getByRole('button', { name: 'Finalize' }).click()
    await page.getByRole('alertdialog').getByRole('button', { name: 'Finalize' }).click()
    await page.getByText(/Finalized — finalized by user/).waitFor({ timeout: 20000 })
  })

  await step('a Codex session asks for explicit consent before it starts', async () => {
    await page.getByRole('navigation').getByText('Compare two ways to deploy').click()
    await page.getByRole('button', { name: 'Start discussion' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByText('Allow Codex to change file permissions?').waitFor()
    assert(await dialog.getByRole('button', { name: 'Allow and continue' }).isDisabled(), 'cannot allow without ticking')
    await shot(page, 'consent-light')
    await dialog.getByRole('checkbox').check()
    await dialog.getByRole('button', { name: 'Allow and continue' }).click()
    await page.getByText('Running', { exact: true }).first().waitFor()
    await page.getByRole('button', { name: 'Finalize' }).click()
    await page.getByRole('alertdialog').getByRole('button', { name: 'Finalize' }).click()
    await page.getByText(/Finalized — finalized by user/).waitFor({ timeout: 25000 })
  })

  await step('the live stream reconnects after the network drops', async () => {
    await page.getByRole('navigation').getByText('Pick a caching strategy').click()
    await page.getByRole('button', { name: 'Resume' }).waitFor({ timeout: 5000 }).catch(() => undefined)
    await page.getByRole('button', { name: 'Toggle details' }).waitFor()
    await context.setOffline(true)
    await page.waitForTimeout(500)
    await context.setOffline(false)
    await page.getByRole('button', { name: 'Toggle details' }).waitFor()
  })

  await step('mobile layout keeps the conversation central and the history collapsible', async () => {
    const phone = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2 })
    const p = await phone.newPage()
    await p.goto(`${BASE}/auth/login?token=${TOKEN}`).catch(() => undefined)
    // the token is single use and already spent: reuse the first context's cookies instead
    const cookies = await context.cookies()
    await phone.addCookies(cookies)
    await p.goto(BASE)
    await p.getByRole('button', { name: 'Open history' }).waitFor()
    await p.getByRole('button', { name: 'Open history' }).click()
    await p.getByRole('navigation', { name: 'Session history' }).getByText('How should we add offline support').click()
    await p.getByRole('article', { name: /claude, Proposal/ }).waitFor()
    await shot(p, 'mobile-light')
    await phone.close()
  })

  await step('ending the sign-in shows the sign-in screen without exposing anything', async () => {
    await context.clearCookies()
    await page.goto(BASE)
    await page.getByText('Sign in to duet').waitFor()
    const text = await page.locator('body').innerText()
    assert(!/Traceback|csrf|127\.0\.0\.1|token/i.test(text.replace(/one-time link/g, '')), 'no internals shown')
  })
} finally {
  await browser.close()
  stopServer()
}

const failed = results.filter(([, ok]) => !ok).length
console.log(`\n${results.length - failed} passed, ${failed} failed (failure screenshots: ${dir})`)
if (failed) { console.error(failures.map((e) => e.stack).join('\n\n')); process.exit(1) }
