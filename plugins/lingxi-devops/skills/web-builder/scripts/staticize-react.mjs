#!/usr/bin/env node
import fs from 'node:fs/promises'
import path from 'node:path'
import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { Script } from 'node:vm'
import { pathToFileURL } from 'node:url'
import { createRequire } from 'node:module'

function argValue(args, name, fallback) {
  const i = args.indexOf(name)
  return i >= 0 && args[i + 1] ? args[i + 1] : fallback
}

async function exists(p) { try { await fs.access(p); return true } catch { return false } }

async function removeTree(target) {
  await fs.rm(target, {
    recursive: true,
    force: true,
    // Windows can keep a just-executed binary locked for a short time even
    // after its child process exits.
    maxRetries: process.platform === 'win32' ? 20 : 0,
    retryDelay: 100,
  })
}

async function copyTree(src, dst) {
  const excluded = new Set(['node_modules', '.git', '.web_builder', 'dist', 'dist-static'])
  await fs.mkdir(dst, { recursive: true })
  for (const entry of await fs.readdir(src, { withFileTypes: true })) {
    if (excluded.has(entry.name)) continue
    await fs.cp(path.join(src, entry.name), path.join(dst, entry.name), { recursive: true, filter: (s) => {
      const rel = path.relative(src, s)
      return !rel.split(path.sep).some(part => excluded.has(part))
    }})
  }
}

export async function createStaticizeTemp(project) {
  const parent = path.join(project, '.web_builder', 'tmp')
  await fs.mkdir(parent, { recursive: true })
  return fs.mkdtemp(path.join(parent, 'staticize-'))
}

async function linkProjectDependencies(project, temp) {
  const source = path.join(project, 'node_modules')
  const target = path.join(temp, 'node_modules')
  if (!(await exists(source))) return false
  // A linked tree with a missing Rollup optional binary cannot be repaired
  // without changing the source project. Install in the temporary copy.
  if (await missingRollupNative(source)) return false
  try {
    await fs.symlink(source, target, process.platform === 'win32' ? 'junction' : 'dir')
    return true
  } catch {
    // Junctions may be unavailable in restricted environments; fall back to
    // installing dependencies in the temporary copy.
    return false
  }
}

function rollupNativePackage() {
  const { platform, arch } = process
  if (platform === 'win32' && arch === 'x64') return '@rollup/rollup-win32-x64-msvc'
  if (platform === 'win32' && arch === 'arm64') return '@rollup/rollup-win32-arm64-msvc'
  if (platform === 'darwin' && arch === 'x64') return '@rollup/rollup-darwin-x64'
  if (platform === 'darwin' && arch === 'arm64') return '@rollup/rollup-darwin-arm64'
  if (platform === 'linux' && ['x64', 'arm64'].includes(arch)) {
    const libc = process.report?.getReport?.().header?.glibcVersionRuntime ? 'gnu' : 'musl'
    return `@rollup/rollup-linux-${arch}-${libc}`
  }
  return null
}

async function readCompleteRollupNativePackage(nodeModules, name) {
  const packageDir = path.join(nodeModules, name)
  const packageFile = path.join(packageDir, 'package.json')
  if (!(await exists(packageFile))) return null
  let pkg
  try { pkg = JSON.parse(await fs.readFile(packageFile, 'utf8')) }
  catch { return null }
  if (typeof pkg.main !== 'string' || !pkg.main) return null
  const entry = path.resolve(packageDir, pkg.main)
  const relative = path.relative(packageDir, entry)
  if (relative === '..' || relative.startsWith(`..${path.sep}`) || path.isAbsolute(relative)) return null
  return (await exists(entry)) ? pkg : null
}

export async function hasCompleteRollupNativePackage(nodeModules, name) {
  return Boolean(await readCompleteRollupNativePackage(nodeModules, name))
}

async function missingRollupNative(nodeModules) {
  const loader = path.join(nodeModules, 'rollup', 'dist', 'native.js')
  if (!(await exists(loader))) return false
  const name = rollupNativePackage()
  if (!name) return false
  // Node 24 may retain a failed package lookup in the current process after
  // npm installs that package. Check the package metadata and native binary
  // directly so a successful repair is visible immediately.
  return !(await hasCompleteRollupNativePackage(nodeModules, name))
}

async function patchFiles(root) {
  const entry = path.join(root, 'index.html')
  if (!(await exists(entry))) return
  const html = await fs.readFile(entry, 'utf8')
  // Removing a remote font link is safe. Rewriting /assets in source CSS or
  // JS is not: its relative base changes after Vite emits files into dist.
  await fs.writeFile(entry, html.replace(/\s*<link\b[^>]+(?:fonts\.googleapis\.com|fonts\.gstatic\.com)[^>]*>/gi, ''))
}

const VITE_CONFIG_FILES = [
  'vite.config.js', 'vite.config.mjs', 'vite.config.ts',
  'vite.config.cjs', 'vite.config.mts', 'vite.config.cts',
]

async function findViteConfig(root, explicit) {
  if (explicit) {
    const resolved = path.resolve(root, explicit)
    if (!(await exists(resolved))) throw new Error(`Vite 配置文件不存在: ${explicit}`)
    return resolved
  }
  for (const name of VITE_CONFIG_FILES) {
    const candidate = path.join(root, name)
    if (await exists(candidate)) return candidate
  }
  return null
}

async function packageIsModule(root) {
  try {
    const pkg = JSON.parse(await fs.readFile(path.join(root, 'package.json'), 'utf8'))
    return pkg.type === 'module'
  } catch {
    return false
  }
}

async function loadViteEsbuild(root) {
  // Resolve Vite's own esbuild dependency, including nested dependency layouts.
  const viteEntry = await fs.realpath(path.join(root, 'node_modules', 'vite', 'dist', 'node', 'index.js'))
  const esbuildEntry = createRequire(viteEntry).resolve('esbuild')
  return import(pathToFileURL(esbuildEntry).href)
}

async function loadTransformedConfig(root, configFile, isEsm) {
  const esbuild = await loadViteEsbuild(root)
  const source = await fs.readFile(configFile, 'utf8')
  const extension = path.extname(configFile).toLowerCase()
  const loader = ['.ts', '.mts', '.cts'].includes(extension) ? 'ts' : 'js'
  const result = await esbuild.transform(source, {
    loader,
    format: isEsm ? 'esm' : 'cjs',
    platform: 'node',
    target: `node${process.versions.node}`,
    sourcefile: configFile,
    sourcemap: 'inline',
  })
  const output = path.join(root, `.web-builder-vite-config.${isEsm ? 'mjs' : 'cjs'}`)
  await fs.writeFile(output, result.code)
  return output
}

export async function loadViteUserConfig(root, configEnv, explicit) {
  const configFile = await findViteConfig(root, explicit)
  if (!configFile) return {}
  const extension = path.extname(configFile).toLowerCase()
  const isEsm = ['.mjs', '.mts'].includes(extension) ||
    (!['.cjs', '.cts'].includes(extension) && await packageIsModule(root))
  // Vite 5 normally bundles its config with esbuild. In the restricted Windows
  // host, that bundle step enumerates directories above the project and is
  // denied. JS configs can be loaded by Node directly; TS and CJS-flavoured JS
  // are transformed without dependency resolution, so no ancestor scan occurs.
  const source = await fs.readFile(configFile, 'utf8')
  const needsTransform = ['.ts', '.mts', '.cts'].includes(extension) ||
    (extension === '.js' && !isEsm && /\b(?:import|export)\b/.test(source))
  const loadFrom = needsTransform ? await loadTransformedConfig(root, configFile, isEsm) : configFile
  const loaded = await import(pathToFileURL(loadFrom).href)
  const exported = loaded.default ?? loaded
  const config = typeof exported === 'function' ? await exported(configEnv) : await exported
  if (!config || typeof config !== 'object' || Array.isArray(config)) {
    throw new Error(`Vite 配置必须导出对象或返回对象: ${path.basename(configFile)}`)
  }
  return config
}

function run(cmd, args, cwd, { capture = false, silent = false } = {}) {
  return new Promise((resolve, reject) => {
    const p = spawn(cmd, args, {
      cwd,
      stdio: capture ? ['inherit', 'pipe', 'pipe'] : 'inherit',
      shell: false,
    })
    let stdout = ''
    let stderr = ''
    if (capture) {
      p.stdout.setEncoding('utf8')
      p.stderr.setEncoding('utf8')
      p.stdout.on('data', chunk => {
        stdout += chunk
        if (!silent) process.stdout.write(chunk)
      })
      p.stderr.on('data', chunk => {
        stderr += chunk
        if (!silent) process.stderr.write(chunk)
      })
    }
    p.on('error', reject)
    p.on('close', code => {
      const result = { stdout, stderr }
      if (code === 0) {
        resolve(result)
        return
      }
      const error = new Error(`${cmd} 退出码 ${code}`)
      Object.assign(error, { exitCode: code, stdout, stderr })
      reject(error)
    })
  })
}

// Windows uses the bundled npm CLI through the current Node executable.
function runNpm(args, cwd, options) {
  if (process.platform !== 'win32') return run('npm', args, cwd, options)
  const cli = path.join(path.dirname(process.execPath), 'node_modules', 'npm', 'bin', 'npm-cli.js')
  return run(process.execPath, [cli, ...args], cwd, options)
}

export async function assertNpmProject(root) {
  const unsupported = ['pnpm-lock.yaml', 'pnpm-workspace.yaml', 'yarn.lock', '.yarnrc', '.yarnrc.yml', '.pnp.cjs', '.pnp.js']
  for (const name of unsupported) {
    if (await exists(path.join(root, name))) {
      throw new Error(`Web Builder 目前仅支持 npm，检测到 ${name}；不会自动转换项目或删除锁文件`)
    }
  }
  const pkg = JSON.parse(await fs.readFile(path.join(root, 'package.json'), 'utf8'))
  if (!pkg || typeof pkg !== 'object' || Array.isArray(pkg)) throw new Error('项目 package.json 必须是对象')
  if (pkg.packageManager !== undefined &&
      (typeof pkg.packageManager !== 'string' || !/^npm(?:@|$)/.test(pkg.packageManager))) {
    throw new Error('Web Builder 目前仅支持 npm，请使用原包管理器处理此项目；不会自动转换配置')
  }
  const engines = pkg.devEngines?.packageManager
  for (const engine of Array.isArray(engines) ? engines : engines ? [engines] : []) {
    if (!engine || engine.name !== 'npm') throw new Error('Web Builder 目前仅支持 npm，devEngines.packageManager 配置不受支持')
  }
  if (pkg.pnpm !== undefined) throw new Error('Web Builder 目前仅支持 npm，检测到 pnpm 专用配置')
}

function parseStableVersion(value) {
  const match = /^(\d+)\.(\d+)\.(\d+)$/.exec(String(value))
  if (!match) return null
  return { raw: match[0], parts: match.slice(1).map(Number) }
}

function compareVersions(left, right) {
  for (let i = 0; i < left.parts.length; i++) {
    if (left.parts[i] !== right.parts[i]) return left.parts[i] - right.parts[i]
  }
  return 0
}

export function selectRollupFallbackVersion(currentVersion, availableVersions) {
  const current = parseStableVersion(currentVersion)
  if (!current || !Array.isArray(availableVersions)) return null
  const compatible = availableVersions
    .map(parseStableVersion)
    .filter(version => version && version.parts[0] === current.parts[0] && compareVersions(version, current) < 0)
    .sort((left, right) => compareVersions(right, left))
  return compatible[0]?.raw || null
}

export function isMissingPackageVersionError(error) {
  const detail = [error?.message, error?.stdout, error?.stderr].filter(Boolean).join('\n')
  return /(?:\bETARGET\b|\bnotarget\b|No matching version found)/i.test(detail)
}

async function availablePackageVersions(root, name) {
  const result = await runNpm(['view', name, 'versions', '--json'], root, { capture: true, silent: true })
  let versions
  try { versions = JSON.parse(result.stdout) }
  catch { throw new Error(`无法解析 ${name} 的可用版本列表`) }
  if (typeof versions === 'string') return [versions]
  if (!Array.isArray(versions)) throw new Error(`${name} 的可用版本列表无效`)
  return versions
}

async function assertRollupNative(root, name, expectedVersion) {
  const nodeModules = path.join(root, 'node_modules')
  const native = await readCompleteRollupNativePackage(nodeModules, name)
  if (!native) {
    throw new Error(`Rollup 可选依赖安装后仍缺失: ${name}@${expectedVersion}`)
  }
  const rollup = JSON.parse(await fs.readFile(path.join(nodeModules, 'rollup', 'package.json'), 'utf8'))
  if (rollup.version !== expectedVersion || native.version !== expectedVersion) {
    throw new Error(`Rollup 主包与平台包版本不一致: rollup@${rollup.version}, ${name}@${native.version}`)
  }
}

async function installDependencies(root) {
  await assertNpmProject(root)
  try {
    await runNpm(['install', '--no-audit', '--no-fund', '--legacy-peer-deps'], root, { capture: true })
  } catch (error) {
    const detail = [error?.stdout, error?.stderr].filter(Boolean).join('\n')
    if (/[\\/]esbuild[\\/]install\.js\b/.test(detail) &&
        /\bspawn(?:Sync)?\b[^\r\n]*\besbuild(?:\.exe)?\s+Unknown system error -88\b/.test(detail)) {
      error.message += '\n[web-builder] esbuild 安装自检启动失败（-88）：请按原命令、原权限重试一次；已重试仍失败则排查原始错误，不据此直接提权。后续构建仍先用默认权限。'
    }
    throw error
  }
}

const DEPENDENCY_INPUTS = ['package.json', 'package-lock.json', 'npm-shrinkwrap.json']

export async function dependencyFingerprint(root) {
  const hash = createHash('sha256')
  for (const name of DEPENDENCY_INPUTS) {
    const file = path.join(root, name)
    if (!(await exists(file))) continue
    hash.update(name).update('\0').update(await fs.readFile(file)).update('\0')
  }
  return hash.digest('hex')
}

async function prepareProjectDependencies(root) {
  const nodeModules = path.join(root, 'node_modules')
  const stateFile = path.join(nodeModules, '.lingxi-web-builder-state.json')
  const expected = await dependencyFingerprint(root)
  let current = null
  try { current = JSON.parse(await fs.readFile(stateFile, 'utf8')).fingerprint }
  catch {}
  if (!(await exists(nodeModules)) || current !== expected) {
    await installDependencies(root)
  }
  await ensureRollupNative(root)
  // npm may create or update a lock file, so record the post-install inputs.
  const fingerprint = await dependencyFingerprint(root)
  await fs.writeFile(stateFile, `${JSON.stringify({ fingerprint })}\n`)
}

async function ensureRollupNative(root) {
  await assertNpmProject(root)
  const nodeModules = path.join(root, 'node_modules')
  if (!(await missingRollupNative(nodeModules))) return
  const name = rollupNativePackage()
  const rollup = JSON.parse(await fs.readFile(path.join(nodeModules, 'rollup', 'package.json'), 'utf8'))
  const spec = `${name}@${rollup.version}`
  console.warn(`[web-builder] Rollup 可选依赖缺失，补装到当前依赖目录: ${spec}`)
  const installArgs = ['install', '--no-save', '--no-package-lock', '--no-audit', '--no-fund', '--legacy-peer-deps']
  try {
    await runNpm([...installArgs, spec], root, { capture: true })
    await assertRollupNative(root, name, rollup.version)
    return
  } catch (error) {
    if (!isMissingPackageVersionError(error)) throw error
  }

  const availableVersions = await availablePackageVersions(root, name)
  const fallbackVersion = selectRollupFallbackVersion(rollup.version, availableVersions)
  if (!fallbackVersion) {
    throw new Error(`${name} 缺少与 rollup@${rollup.version} 兼容的稳定版本`)
  }
  console.warn(`[web-builder] 镜像缺少 ${spec}，改用 rollup@${fallbackVersion} 与 ${name}@${fallbackVersion}`)
  await runNpm([...installArgs, `rollup@${fallbackVersion}`, `${name}@${fallbackVersion}`], root)
  await assertRollupNative(root, name, fallbackVersion)
}

function parseViteBuildArgs(args) {
  let mode = 'production'
  let configFile
  const positional = []
  for (let i = 0; i < args.length; i++) {
    const arg = args[i]
    if (arg === '--mode' || arg === '--config') {
      if (!args[i + 1]) throw new Error(`${arg} 缺少参数`)
      if (arg === '--mode') mode = args[++i]
      else configFile = args[++i]
      continue
    }
    if (arg.startsWith('--mode=')) { mode = arg.slice('--mode='.length); continue }
    if (arg.startsWith('--config=')) { configFile = arg.slice('--config='.length); continue }
    // staticize owns these values. Accept common generated overrides but keep
    // the fixed file:// output contract below.
    if (arg === '--base' || arg === '--outDir') { i++; continue }
    if (arg.startsWith('--base=') || arg.startsWith('--outDir=')) continue
    if (arg.startsWith('-')) throw new Error(`staticize 暂不支持 Vite 构建参数: ${arg}`)
    positional.push(arg)
  }
  if (positional.length > 1 || (positional[0] && positional[0] !== '.')) {
    throw new Error('staticize 的 Vite 构建入口必须是当前项目目录')
  }
  return { mode, configFile }
}

function assertStaticViteConfig(config) {
  const build = config.build || {}
  const input = build.rollupOptions?.input
  if (build.lib || build.ssr || (Array.isArray(input) && input.length !== 1) ||
      (input && typeof input === 'object' && !Array.isArray(input) && Object.keys(input).length !== 1)) {
    throw new Error('file:// 静态交付目前只支持单 HTML 入口；请移除库、SSR 或多入口构建配置')
  }
  if (Array.isArray(build.rollupOptions?.output)) {
    throw new Error('file:// 静态交付不支持多个 Rollup 输出')
  }
}

export async function runViteBuild(root, args = []) {
  const { mode, configFile } = parseViteBuildArgs(args)
  const viteEntry = path.join(root, 'node_modules', 'vite', 'dist', 'node', 'index.js')
  if (!(await exists(viteEntry))) throw new Error('项目依赖中缺少 Vite')
  const vite = await import(pathToFileURL(viteEntry).href)
  const previousCwd = process.cwd()
  process.chdir(root)
  try {
    const configEnv = { command: 'build', mode, isSsrBuild: false, isPreview: false }
    const userConfig = await loadViteUserConfig(root, configEnv, configFile)
    assertStaticViteConfig(userConfig)
    const config = vite.mergeConfig(userConfig, {
      configFile: false,
      root,
      mode,
      base: './',
      build: {
        outDir: 'dist',
        modulePreload: false,
        rollupOptions: { output: { format: 'iife', inlineDynamicImports: true } },
      },
    })
    config.build.rollupOptions.output = {
      ...(userConfig.build?.rollupOptions?.output || {}),
      format: 'iife',
      inlineDynamicImports: true,
    }
    await vite.build(config)
  } finally {
    // Programmatic Vite/esbuild keeps a service process alive for reuse. Its
    // executable lives under the temporary node_modules tree and Windows will
    // reject cleanup with EPERM until the service is stopped explicitly.
    try {
      const esbuild = await loadViteEsbuild(root)
      esbuild.stop?.()
    } catch (error) {
      console.warn(`[web-builder] 停止 esbuild 服务失败，将在清理时重试: ${error.message}`)
    }
    process.chdir(previousCwd)
  }
}

async function runBuild(root) {
  const pkg = JSON.parse(await fs.readFile(path.join(root, 'package.json'), 'utf8'))
  const script = pkg.scripts?.build || ''
  // The common Vite build scripts can run through Node directly. npm run
  // would start cmd.exe for these scripts on Windows, which some hosts deny.
  const bins = {
    vite: path.join(root, 'node_modules', 'vite', 'bin', 'vite.js'),
    tsc: path.join(root, 'node_modules', 'typescript', 'bin', 'tsc'),
  }
  const steps = script.split(/\s*&&\s*/).map(step => step.trim())
  const parsed = steps.map(step => {
    if (/["'`;|$()]/.test(step)) return null
    const [tool, ...args] = step.split(/\s+/)
    return bins[tool] && args.length ? { tool, bin: bins[tool], args } : null
  })
  if (parsed.length && parsed.every(Boolean) && (await Promise.all(parsed.map(({ bin }) => exists(bin)))).every(Boolean)) {
    for (const { tool, bin, args } of parsed) {
      if (tool === 'vite' && args[0] === 'build') await runViteBuild(root, args.slice(1))
      else await run(process.execPath, [bin, ...args], root)
    }
    return
  }
  await runNpm(['run', 'build'], root)
}

function attribute(tag, name) {
  const match = tag.match(new RegExp(`(?:^|\\s)${name}\\s*=\\s*(["'])(.*?)\\1`, 'i'))
  return match?.[2]
}

function isMethodImport(source, openParen) {
  let cursor = openParen + 1
  let depth = 1
  let quote = null
  while (cursor < source.length) {
    const ch = source[cursor]
    if (quote) {
      if (ch === '\\') cursor += 2
      else { if (ch === quote) quote = null; cursor++ }
      continue
    }
    if (ch === '"' || ch === "'" || ch === '`') { quote = ch; cursor++; continue }
    if (ch === '(') depth++
    else if (ch === ')' && --depth === 0) {
      cursor++
      while (/\s/.test(source[cursor] || '')) cursor++
      return source[cursor] === '{'
    }
    cursor++
  }
  return false
}

// A text search also matches React's error messages such as "dynamic import() call".
// Inspect code tokens so strings, comments and template text are not mistaken
// for an actual dynamic import in a classic script.
export function hasDynamicImport(source) {
  let i = 0
  let previous = ''
  const skipQuoted = quote => {
    i++
    while (i < source.length) {
      if (source[i] === '\\') i += 2
      else if (source[i++] === quote) return
    }
  }
  const skipComment = () => {
    if (source[i + 1] === '/') {
      i = source.indexOf('\n', i + 2)
      if (i < 0) i = source.length
      return true
    }
    if (source[i + 1] === '*') {
      const end = source.indexOf('*/', i + 2)
      i = end < 0 ? source.length : end + 2
      return true
    }
    return false
  }
  const scanCode = templateExpression => {
    let braces = templateExpression ? 1 : 0
    while (i < source.length) {
      const ch = source[i]
      if (ch === '"' || ch === "'") { skipQuoted(ch); previous = 'value'; continue }
      if (ch === '/' && skipComment()) continue
      if (ch === '`') {
        i++
        while (i < source.length) {
          if (source[i] === '\\') { i += 2; continue }
          if (source[i] === '`') { i++; break }
          if (source[i] === '$' && source[i + 1] === '{') {
            i += 2
            if (scanCode(true)) return true
            continue
          }
          i++
        }
        previous = 'value'
        continue
      }
      // A regular expression may contain the text import( in a character class.
      if (ch === '/' && (!previous || /[=([{,:;!?&|+*%^~<>-]/.test(previous) ||
          ['return', 'throw', 'yield', 'case', 'delete', 'void', 'typeof', 'instanceof', 'in', 'of', 'else', 'do'].includes(previous))) {
        i++
        let inClass = false
        while (i < source.length) {
          if (source[i] === '\\') { i += 2; continue }
          if (source[i] === '[') inClass = true
          if (source[i] === ']') inClass = false
          if (source[i++] === '/' && !inClass) break
        }
        while (/[a-z]/i.test(source[i] || '') && i < source.length) i++
        previous = 'value'
        continue
      }
      if (/[A-Za-z_$]/.test(ch)) {
        const start = i++
        while (i < source.length && /[\w$]/.test(source[i])) i++
        const word = source.slice(start, i)
        if (word === 'import' && previous !== '.') {
          let next = i
          while (next < source.length) {
            if (/\s/.test(source[next])) { next++; continue }
            if (source.startsWith('//', next)) {
              next = source.indexOf('\n', next + 2)
              if (next < 0) next = source.length
              continue
            }
            if (source.startsWith('/*', next)) {
              const end = source.indexOf('*/', next + 2)
              next = end < 0 ? source.length : end + 2
              continue
            }
            break
          }
          if (source[next] === '(' && !isMethodImport(source, next)) return true
        }
        previous = ['return', 'throw', 'yield', 'case', 'delete', 'void', 'typeof', 'instanceof', 'in', 'of', 'else', 'do'].includes(word) ? word : 'value'
        continue
      }
      if (templateExpression && ch === '{') braces++
      if (templateExpression && ch === '}' && --braces === 0) { i++; return false }
      if (!/\s/.test(ch)) previous = ch
      i++
    }
    return false
  }
  return scanCode(false)
}

export function assertClassicScript(script, htmlFile, src) {
  try { new Script(script, { filename: src }) }
  catch (error) { throw new Error(`${htmlFile} 的脚本不是可直接运行的经典脚本: ${src}: ${error.message}`) }
  if (hasDynamicImport(script)) throw new Error(`${htmlFile} 的脚本仍包含动态 import(): ${src}`)
}

async function localResource(out, fromFile, value) {
  if (!value || value.startsWith('#') || /^data:/i.test(value)) return null
  if (/^(?:[a-z][a-z\d+.-]*:)?\/\//i.test(value) || /^[a-z][a-z\d+.-]*:/i.test(value)) return null
  if (value.startsWith('/')) throw new Error(`${fromFile} 使用了根路径资源: ${value}`)
  let decoded
  try { decoded = decodeURIComponent(value.split(/[?#]/, 1)[0]) }
  catch { throw new Error(`${fromFile} 的资源路径编码无效: ${value}`) }
  if (!decoded) throw new Error(`${fromFile} 的资源路径为空: ${value}`)
  const target = path.resolve(out, path.dirname(fromFile), decoded)
  const relative = path.relative(out, target)
  if (relative === '..' || relative.startsWith(`..${path.sep}`) || path.isAbsolute(relative)) {
    throw new Error(`${fromFile} 的资源路径越过静态产物目录: ${value}`)
  }
  if (!(await exists(target))) throw new Error(`${fromFile} 引用的资源不存在: ${value}`)
  return target
}

async function patchAndScanHtml(out, htmlFile) {
  const htmlPath = path.join(out, htmlFile)
  let html = await fs.readFile(htmlPath, 'utf8')
  if (/fonts\.(?:googleapis|gstatic)\.com/i.test(html)) {
    throw new Error(`${htmlFile} 仍引用在线字体`)
  }
  const scriptTags = [...html.matchAll(/<script\b[^>]*>(?:[\s\S]*?<\/script\s*>)?/gi)]
  for (const match of scriptTags) {
    const tag = match[0]
    const src = attribute(tag, 'src')
    const isModule = attribute(tag, 'type')?.toLowerCase() === 'module'
    if (!src) {
      if (isModule) throw new Error(`${htmlFile} 包含内联 ES module，不能直接用于 file://`)
      continue
    }
    if (/^(?:https?:)?\/\//i.test(src)) throw new Error(`${htmlFile} 引用了在线脚本: ${src}`)
    const target = await localResource(out, htmlFile, src)
    if (!target) throw new Error(`${htmlFile} 的脚本不是本地资源: ${src}`)
    const script = await fs.readFile(target, 'utf8')
    assertClassicScript(script, htmlFile, src)
    let replacement = tag.replace(/\s+crossorigin(?:\s*=\s*(?:["'][^"']*["']|[^\s>]+))?/i, '')
    if (isModule) {
      replacement = replacement.replace(/\s+type\s*=\s*["']module["']/i, '')
      // Modules are deferred by default. Preserve execution after DOM parsing.
      if (!/\sdefer(?:\s|>|=)/i.test(replacement)) replacement = replacement.replace(/<script\b/i, '<script defer')
    }
    html = html.replace(tag, replacement)
  }
  for (const match of html.matchAll(/<link\b[^>]*>/gi)) {
    const tag = match[0]
    const rel = attribute(tag, 'rel')?.toLowerCase() || ''
    const href = attribute(tag, 'href')
    if (rel.split(/\s+/).includes('modulepreload')) {
      throw new Error(`${htmlFile} 包含 modulepreload；静态脚本不应预加载模块`)
    }
    if (!href) continue
    if (rel.split(/\s+/).some(x => ['stylesheet', 'icon', 'preload'].includes(x))) {
      if (/^(?:https?:)?\/\//i.test(href) && rel.includes('stylesheet')) {
        throw new Error(`${htmlFile} 引用了在线样式: ${href}`)
      }
      await localResource(out, htmlFile, href)
      if (!/^[a-z][a-z\d+.-]*:/i.test(href) && !href.startsWith('//')) {
        html = html.replace(tag, tag.replace(/\s+crossorigin(?:\s*=\s*(?:["'][^"']*["']|[^\s>]+))?/i, ''))
      }
    }
  }
  for (const match of html.matchAll(/<(?:img|source|video|audio)\b[^>]*>/gi)) {
    const tag = match[0]
    for (const name of ['src', 'poster']) {
      const value = attribute(tag, name)
      if (value) await localResource(out, htmlFile, value)
    }
    const srcset = attribute(tag, 'srcset')
    if (srcset && !/^\s*data:/i.test(srcset)) {
      for (const candidate of srcset.split(',')) {
        const value = candidate.trim().split(/\s+/, 1)[0]
        if (value) await localResource(out, htmlFile, value)
      }
    }
  }
  for (const match of html.matchAll(/\b(?:src|href)=["']\/(?!\/)[^"']+["']/gi)) {
    throw new Error(`${htmlFile} 使用了根路径资源: ${match[0]}`)
  }
  await fs.writeFile(htmlPath, html)
}

async function scanDist(out) {
  const htmlFiles = []
  const cssFiles = []
  async function collect(dir) {
    for (const ent of await fs.readdir(dir, { withFileTypes: true })) {
      const file = path.join(dir, ent.name)
      if (ent.isDirectory()) await collect(file)
      else if (ent.isFile() && /\.html?$/i.test(ent.name)) htmlFiles.push(path.relative(out, file))
      else if (ent.isFile() && /\.css$/i.test(ent.name)) cssFiles.push(path.relative(out, file))
    }
  }
  await collect(out)
  if (!htmlFiles.includes('index.html')) throw new Error('静态产物缺少 index.html')
  for (const file of htmlFiles) await patchAndScanHtml(out, file)
  for (const file of cssFiles) {
    const css = await fs.readFile(path.join(out, file), 'utf8')
    for (const match of css.matchAll(/url\(\s*(["']?)(.*?)\1\s*\)/gi)) {
      await localResource(out, file, match[2].trim())
    }
    if (/@import\s+(?:url\()?\s*["']?https?:\/\//i.test(css)) {
      throw new Error(`${file} 引用了在线样式`)
    }
  }
  return { htmlFiles: htmlFiles.length, cssFiles: cssFiles.length }
}

export async function syncDirectoryInPlace(source, destination) {
  // Windows may refuse to rename a dist directory while IAB has it open. Copy
  // new assets before index.html, then remove entries that are not part of the
  // new build. Type conflicts must be removed before copying the new entry.
  await fs.mkdir(destination, { recursive: true })

  async function removeTypeConflicts(sourceDir, destinationDir) {
    for (const entry of await fs.readdir(sourceDir, { withFileTypes: true })) {
      const sourceEntry = path.join(sourceDir, entry.name)
      const destinationEntry = path.join(destinationDir, entry.name)
      if (!(await exists(destinationEntry))) continue
      const destinationStat = await fs.stat(destinationEntry)
      if (entry.isDirectory() !== destinationStat.isDirectory()) {
        await fs.rm(destinationEntry, { recursive: true, force: true })
      } else if (entry.isDirectory()) {
        await removeTypeConflicts(sourceEntry, destinationEntry)
      }
    }
  }

  await removeTypeConflicts(source, destination)
  const sourceEntries = await fs.readdir(source, { withFileTypes: true })
  for (const entry of sourceEntries.filter(entry => entry.name !== 'index.html')) {
    await fs.cp(path.join(source, entry.name), path.join(destination, entry.name), {
      recursive: true,
      force: true,
    })
  }
  if (sourceEntries.some(entry => entry.name === 'index.html')) {
    await fs.cp(path.join(source, 'index.html'), path.join(destination, 'index.html'), { force: true })
  }

  async function removeObsolete(sourceDir, destinationDir) {
    const sourceNames = new Set((await fs.readdir(sourceDir)).map(String))
    for (const entry of await fs.readdir(destinationDir, { withFileTypes: true })) {
      const destinationEntry = path.join(destinationDir, entry.name)
      const sourceEntry = path.join(sourceDir, entry.name)
      if (!sourceNames.has(entry.name)) {
        await fs.rm(destinationEntry, { recursive: true, force: true })
        continue
      }
      const sourceStat = await fs.stat(sourceEntry)
      if (entry.isDirectory() && sourceStat.isDirectory()) {
        await removeObsolete(sourceEntry, destinationEntry)
      } else if (entry.isDirectory() !== sourceStat.isDirectory()) {
        await fs.rm(destinationEntry, { recursive: true, force: true })
        await fs.cp(sourceEntry, destinationEntry, { recursive: true, force: true })
      }
    }
  }

  await removeObsolete(source, destination)
}

export async function staticize({ project, out, install = true }) {
  project = path.resolve(project); out = path.resolve(out)
  if (!(await exists(path.join(project, 'package.json')))) throw new Error('项目目录缺少 package.json')
  await assertNpmProject(project)
  if (install) await prepareProjectDependencies(project)
  const temp = await createStaticizeTemp(project)
  try {
    await copyTree(project, temp)
    await patchFiles(temp)
    const linkedDependencies = await linkProjectDependencies(project, temp)
    if (!linkedDependencies) {
      if (!install) throw new Error('无法从项目目录复用 node_modules')
      console.warn('[web-builder] 无法挂载项目依赖，改为在临时副本安装')
      await installDependencies(temp)
      await ensureRollupNative(temp)
    }
    await runBuild(temp)
    const distOutput = path.join(temp, 'dist')
    const craOutput = path.join(temp, 'build')
    const built = (await exists(path.join(distOutput, 'index.html'))) ? distOutput : craOutput
    if (!(await exists(path.join(built, 'index.html')))) throw new Error('构建完成但未找到 dist/index.html 或 build/index.html')
    const staged = `${out}.staging-${process.pid}-${Date.now()}`
    const backup = `${out}.backup-${process.pid}-${Date.now()}`
    await fs.rm(staged, { recursive: true, force: true })
    try {
      await fs.cp(built, staged, { recursive: true })
      const checks = await scanDist(staged)
      // ZIP creation is owned by web_builder_cli.py, which uses Python's
      // cross-platform zipfile implementation. Keep this helper focused on
      // building and validating the dist tree.
      const hadPrevious = await exists(out)
      if (hadPrevious) {
        try {
          await fs.rename(out, backup)
        } catch (error) {
          // Chromium/IAB can keep the current dist directory open. Windows
          // then rejects the directory rename even though its files can still
          // be updated. Synchronize the staged tree in place so obsolete hash
          // assets do not accumulate across repeated builds.
          if (process.platform !== 'win32' || !['EPERM', 'EACCES', 'EBUSY'].includes(error?.code)) throw error
          await syncDirectoryInPlace(staged, out)
          return { out, checks }
        }
      }
      try {
        await fs.rename(staged, out)
      } catch (error) {
        if (hadPrevious) await fs.rename(backup, out)
        throw error
      }
      if (hadPrevious) await fs.rm(backup, { recursive: true, force: true }).catch(() => {})
      return { out, checks }
    } finally {
      await fs.rm(staged, { recursive: true, force: true })
    }
  } finally { await removeTree(temp) }
}

// The app-server may invoke this file through a Windows portable Node path,
// where argv[1] and fileURLToPath(import.meta.url) can have different path
// prefixes. Use the required CLI flag as the entry marker instead of silently
// exiting with code 0 when the paths do not compare equal.
const args = process.argv.slice(2)
if (args.includes('--ensure-rollup-native')) {
  const project = argValue(args, '--project')
  if (!project) { console.error('用法: node staticize-react.mjs --ensure-rollup-native --project <项目目录>'); process.exit(2) }
  ensureRollupNative(path.resolve(project)).catch(e => { console.error(e.stack || e); process.exit(1) })
} else if (args.includes('--project')) {
  const project = argValue(args, '--project')
  if (!project) { console.error('用法: node staticize-react.mjs --project <项目目录> [--out <输出目录>]'); process.exit(2) }
  // Keep the build artifact at the conventional, stable project path. Each
  // staticize run replaces this directory's contents; it must not create a
  // second dist-static tree beside a normal Vite dist.
  const expectedOut = path.resolve(project, 'dist')
  const out = path.resolve(argValue(args, '--out', expectedOut))
  if (out !== expectedOut) {
    console.error(`staticize 输出目录固定为项目 dist: ${expectedOut}`)
    process.exit(2)
  }
  if (args.includes('--zip')) {
    console.error('Node 静态化脚本不生成 ZIP；请通过 web_builder.sh staticize ... --zip 调用')
    process.exit(2)
  }
  staticize({ project, out }).then(r => console.log(JSON.stringify(r, null, 2))).catch(e => { console.error(e.stack || e); process.exit(1) })
}
