import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import {
  assertClassicScript,
  createStaticizeTemp,
  dependencyFingerprint,
  hasCompleteRollupNativePackage,
  hasDynamicImport,
  isMissingPackageVersionError,
  loadViteUserConfig,
  assertNpmProject,
  staticize,
  runViteBuild,
  selectRollupFallbackVersion,
  syncDirectoryInPlace,
} from './staticize-react.mjs'

test('install failures preserve stderr and only esbuild -88 self-check failures suggest an unprivileged retry', {
  skip: process.platform === 'win32',
}, async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'esbuild-install-error-'))
  const bin = path.join(root, 'bin')
  const script = fileURLToPath(new URL('./staticize-react.mjs', import.meta.url))
  const cases = [
    { error: 'spawnSync /project/node_modules/esbuild/bin/esbuild Unknown system error -88\n    at validateBinaryVersion (/project/node_modules/esbuild/install.js:99:28)', retry: true },
    { error: 'spawnSync /project/node_modules/esbuild/bin/esbuild EACCES\n    at validateBinaryVersion (/project/node_modules/esbuild/install.js:99:28)', retry: false },
    { error: 'spawnSync /project/node_modules/other/bin/esbuild Unknown system error -88\n    at /project/node_modules/other/install.js:99:28', retry: false },
    { error: 'SyntaxError: unexpected token in src/App.jsx', retry: false },
  ]
  try {
    await fs.mkdir(bin)
    await fs.writeFile(path.join(root, 'package.json'), '{}\n')
    await fs.writeFile(path.join(bin, 'npm'), `#!/usr/bin/env node
const fs = require('node:fs');
fs.appendFileSync(process.env.INSTALL_CALLS, 'install\\n');
console.error(process.env.INSTALL_ERROR);
process.exit(1);
`, { mode: 0o755 })
    for (const [index, item] of cases.entries()) {
      const calls = path.join(root, `calls-${index}`)
      const result = spawnSync(process.execPath, [script, '--project', root], {
        env: { ...process.env, PATH: `${bin}${path.delimiter}${process.env.PATH || ''}`, INSTALL_ERROR: item.error, INSTALL_CALLS: calls },
        encoding: 'utf8',
        timeout: 10000,
      })
      assert.ifError(result.error)
      assert.equal(result.status, 1)
      assert.ok(result.stderr.includes(item.error), result.stderr)
      assert.equal(result.stderr.includes('按原命令、原权限重试一次'), item.retry, result.stderr)
      assert.equal(await fs.readFile(calls, 'utf8'), 'install\n', 'the CLI must leave the retry to the caller')
      assert.equal(result.stdout.includes('"out"'), false)
    }
  } finally {
    await fs.rm(root, { recursive: true, force: true })
  }
})

test('dependency fingerprint changes only with dependency inputs', async () => {
  const project = await fs.mkdtemp(path.join(os.tmpdir(), 'dependency-fingerprint-'))
  try {
    await fs.writeFile(path.join(project, 'package.json'), '{"dependencies":{"react":"18"}}\n')
    const initial = await dependencyFingerprint(project)
    await fs.writeFile(path.join(project, 'App.jsx'), 'export default 1\n')
    assert.equal(await dependencyFingerprint(project), initial)
    await fs.writeFile(path.join(project, 'package-lock.json'), '{"lockfileVersion":3}\n')
    assert.notEqual(await dependencyFingerprint(project), initial)
  } finally {
    await fs.rm(project, { recursive: true, force: true })
  }
})

test('staticize temporary copies stay inside the project', async () => {
  const project = await fs.mkdtemp(path.join(os.tmpdir(), 'staticize-project-'))
  try {
    const temp = await createStaticizeTemp(project)
    assert.equal(path.dirname(temp), path.join(project, '.web_builder', 'tmp'))
    assert.match(path.basename(temp), /^staticize-/)
  } finally {
    await fs.rm(project, { recursive: true, force: true })
  }
})

test('Vite config is loaded directly without Vite config bundling', async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'vite-direct-config-'))
  try {
    await fs.writeFile(path.join(root, 'package.json'), '{"type":"module"}\n')
    await fs.writeFile(path.join(root, 'vite.config.js'), `
      export default ({ command, mode }) => ({
        command,
        mode,
        build: { minify: false },
      })
    `)
    assert.deepEqual(
      await loadViteUserConfig(root, { command: 'build', mode: 'production' }),
      { command: 'build', mode: 'production', build: { minify: false } },
    )
  } finally {
    await fs.rm(root, { recursive: true, force: true })
  }
})

test('a native package installed after a miss is detected immediately', async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'rollup-native-check-'))
  const nodeModules = path.join(root, 'node_modules')
  const name = '@rollup/rollup-test-native'
  const packageDir = path.join(nodeModules, name)
  try {
    assert.equal(await hasCompleteRollupNativePackage(nodeModules, name), false)
    await fs.mkdir(packageDir, { recursive: true })
    await fs.writeFile(path.join(packageDir, 'package.json'), JSON.stringify({
      name,
      version: '4.64.6',
      main: './rollup.test-native.node',
    }))
    assert.equal(await hasCompleteRollupNativePackage(nodeModules, name), false)
    await fs.writeFile(path.join(packageDir, 'rollup.test-native.node'), 'native')
    assert.equal(await hasCompleteRollupNativePackage(nodeModules, name), true)
  } finally {
    await fs.rm(root, { recursive: true, force: true })
  }
})

test('Rollup fallback selects the newest lower stable version in the same major', () => {
  assert.equal(selectRollupFallbackVersion('4.64.10', [
    '3.29.5',
    '4.63.0',
    '4.64.6',
    '4.64.7-0',
    '4.64.10',
    '4.65.0',
    '5.0.0-0',
  ]), '4.64.6')
  assert.equal(selectRollupFallbackVersion('4.64.10', ['3.29.5', '4.64.10', '5.0.0']), null)
  assert.equal(selectRollupFallbackVersion('invalid', ['4.64.6']), null)
})

test('Rollup fallback only handles registry missing-version errors', () => {
  const targetError = new Error('npm 退出码 1')
  targetError.stderr = 'npm error code ETARGET\nnpm error notarget No matching version found'
  assert.equal(isMissingPackageVersionError(targetError), true)
  assert.equal(isMissingPackageVersionError(new Error('getaddrinfo EAI_AGAIN registry')), false)
  assert.equal(isMissingPackageVersionError(new Error('EACCES: permission denied')), false)
})

test('React error text and other non-code import() mentions stay valid', () => {
  const source = [
    'const hint = "lazy: Expected the result of a dynamic import() call";',
    'const example = "lazy(() => import(\'./MyComponent\'))";',
    'const template = `example: import()`;',
    'const pattern = /[import(]/;',
    '// import("./not-code.js")',
    '/* import("./also-not-code.js") */',
    'const obj = { import() { return 1 } }; obj.import();',
  ]
  for (const line of source) assert.equal(hasDynamicImport(line), false, line)
  const combined = source.join('\n')
  assert.equal(hasDynamicImport(combined), false)
  assert.doesNotThrow(() => assertClassicScript(combined, 'index.html', './assets/index.js'))
})

test('actual dynamic imports are rejected, including template expressions', () => {
  for (const source of [
    'const page = import("./page.js")',
    'const page = import /* comment */ ("./page.js")',
    'const label = `page: ${import("./page.js")}`',
  ]) {
    assert.equal(hasDynamicImport(source), true)
    assert.throws(() => assertClassicScript(source, 'index.html', './assets/index.js'), /动态 import/)
  }
})

test('module-only syntax is rejected before changing the HTML script tag', () => {
  for (const source of ['import x from "./x.js"', 'export const x = 1', 'console.log(import.meta.url)']) {
    assert.throws(() => assertClassicScript(source, 'index.html', './assets/index.js'), /不是可直接运行的经典脚本/)
  }
})

test('in-place dist synchronization removes obsolete build files', async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'staticizer-sync-'))
  const source = path.join(root, 'source')
  const destination = path.join(root, 'destination')
  try {
    await fs.mkdir(path.join(source, 'assets'), { recursive: true })
    await fs.mkdir(path.join(destination, 'assets'), { recursive: true })
    await fs.writeFile(path.join(source, 'index.html'), 'new')
    await fs.writeFile(path.join(source, 'assets', 'new.js'), 'new')
    await fs.writeFile(path.join(destination, 'index.html'), 'old')
    await fs.writeFile(path.join(destination, 'assets', 'old.js'), 'old')
    await fs.writeFile(path.join(destination, 'obsolete.txt'), 'old')
    await fs.mkdir(path.join(destination, 'favicon.svg'))
    await fs.writeFile(path.join(source, 'favicon.svg'), 'icon')

    await syncDirectoryInPlace(source, destination)

    assert.equal(await fs.readFile(path.join(destination, 'index.html'), 'utf8'), 'new')
    assert.equal(await fs.readFile(path.join(destination, 'assets', 'new.js'), 'utf8'), 'new')
    assert.equal(await fs.readFile(path.join(destination, 'favicon.svg'), 'utf8'), 'icon')
    await assert.rejects(fs.access(path.join(destination, 'assets', 'old.js')))
    await assert.rejects(fs.access(path.join(destination, 'obsolete.txt')))
  } finally {
    await fs.rm(root, { recursive: true, force: true })
  }
})


test('nested Vite dependencies load TS config, build and stop the same esbuild', async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'vite-non-hoisted-'))
  try {
    const modules = path.join(root, 'node_modules', '.fixture-store', 'vite-fixture', 'node_modules')
    const vite = path.join(modules, 'vite')
    const esbuild = path.join(modules, 'esbuild')
    await fs.mkdir(path.join(vite, 'dist', 'node'), { recursive: true })
    await fs.mkdir(path.join(esbuild, 'lib'), { recursive: true })
    await fs.writeFile(path.join(root, 'package.json'), '{"type":"module"}')
    await fs.writeFile(path.join(vite, 'package.json'), '{"type":"module"}')
    await fs.writeFile(path.join(esbuild, 'package.json'), '{"main":"lib/main.cjs"}')
    // Executable fixture: fail if config was not transformed or the sandbox-safe
    // build options were lost; no dependency download is needed in CI.
    await fs.writeFile(path.join(esbuild, 'lib', 'main.cjs'), `
      const fs = require('node:fs')
      exports.transform = async (source, options) => {
        if (options.loader !== 'ts') throw new Error('expected TypeScript transform')
        fs.writeFileSync(${JSON.stringify(path.join(root, 'transformed'))}, 'yes')
        return { code: source }
      }
      exports.stop = () => fs.writeFileSync(${JSON.stringify(path.join(root, 'stopped'))}, 'yes')
    `)
    await fs.writeFile(path.join(vite, 'dist', 'node', 'index.js'), `
      import fs from 'node:fs/promises'
      import path from 'node:path'
      export const mergeConfig = (user, overrides) => ({ ...user, ...overrides })
      export async function build(config) {
        if (config.configFile !== false || config.custom !== 'from TS config') throw new Error('invalid config')
        if (config.build.rollupOptions.output.format !== 'iife') throw new Error('invalid output format')
        await fs.mkdir(path.join(config.root, 'dist'), { recursive: true })
        await fs.writeFile(path.join(config.root, 'dist', 'index.html'), '<h1>Built</h1>')
      }
    `)
    await fs.symlink(vite, path.join(root, 'node_modules', 'vite'), 'junction')
    await fs.writeFile(path.join(root, 'vite.config.ts'), 'export default { custom: "from TS config" }')
    await assert.rejects(fs.access(path.join(root, 'node_modules', 'esbuild')))
    await runViteBuild(root)
    assert.equal(await fs.readFile(path.join(root, 'dist', 'index.html'), 'utf8'), '<h1>Built</h1>')
    assert.equal(await fs.readFile(path.join(root, 'transformed'), 'utf8'), 'yes')
    assert.equal(await fs.readFile(path.join(root, 'stopped'), 'utf8'), 'yes')
  } finally {
    await fs.rm(root, { recursive: true, force: true })
  }
})


test('unsupported manager lockfiles are rejected before touching a static project', async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'npm-only-locks-'))
  try {
    const manifest = '{"scripts":{"build":"vite build"}}'
    await fs.writeFile(path.join(root, 'package.json'), manifest)
    await fs.mkdir(path.join(root, 'dist'))
    await fs.writeFile(path.join(root, 'dist', 'index.html'), 'previous build')
    for (const lock of ['pnpm-lock.yaml', 'pnpm-workspace.yaml', 'yarn.lock', '.yarnrc.yml', '.pnp.cjs']) {
      await fs.writeFile(path.join(root, lock), 'keep original')
      await assert.rejects(staticize({ project: root, out: path.join(root, 'dist'), install: false }), /仅支持 npm/)
      assert.equal(await fs.readFile(path.join(root, lock), 'utf8'), 'keep original')
      assert.equal(await fs.readFile(path.join(root, 'package.json'), 'utf8'), manifest)
      assert.equal(await fs.readFile(path.join(root, 'dist', 'index.html'), 'utf8'), 'previous build')
      await assert.rejects(fs.access(path.join(root, '.web_builder')))
      await fs.unlink(path.join(root, lock))
    }
  } finally { await fs.rm(root, { recursive: true, force: true }) }
})

test('manager declarations are enforced even before the first lockfile exists', async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'npm-only-config-'))
  try {
    for (const pkg of [
      { packageManager: 'pnpm@9.15.0' }, { packageManager: 'yarn@1.22.22' },
      { devEngines: { packageManager: { name: 'yarn' } } }, { pnpm: { overrides: {} } },
    ]) {
      await fs.writeFile(path.join(root, 'package.json'), JSON.stringify(pkg))
      await assert.rejects(assertNpmProject(root), /仅支持 npm/)
    }
    for (const pkg of [{}, { packageManager: 'npm@11.13.0' }, { devEngines: { packageManager: { name: 'npm' } } }]) {
      await fs.writeFile(path.join(root, 'package.json'), JSON.stringify(pkg))
      await assertNpmProject(root)
    }
  } finally { await fs.rm(root, { recursive: true, force: true }) }
})
