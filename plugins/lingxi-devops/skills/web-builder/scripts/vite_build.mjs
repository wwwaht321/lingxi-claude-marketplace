#!/usr/bin/env node

import fs from 'node:fs/promises'
import { builtinModules, createRequire } from 'node:module'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

const VITE_CONFIG_FILES = [
  'vite.config.js', 'vite.config.mjs', 'vite.config.ts',
  'vite.config.cjs', 'vite.config.mts', 'vite.config.cts',
]

async function exists(file) {
  try {
    await fs.access(file)
    return true
  } catch {
    return false
  }
}

const NODE_BUILTINS = new Set([...builtinModules, ...builtinModules.map(name => `node:${name}`)])

function sandboxDependencyResolver(project) {
  return {
    name: 'lingxi-sandbox-dependency-resolver',
    setup(build) {
      build.onResolve({ filter: /.*/ }, args => {
        if (!args.importer || !args.importer.replaceAll('\\', '/').includes('/node_modules/')) return null
        if (NODE_BUILTINS.has(args.path)) return null

        const importer = path.isAbsolute(args.importer)
          ? args.importer
          : path.resolve(project, args.importer)
        try {
          const resolved = createRequire(importer).resolve(args.path)
          if (resolved.replaceAll('\\', '/').includes('/node_modules/')) return { path: resolved }
        } catch {}
        return null
      })
    },
  }
}

function optionValue(args, name, fallback) {
  const direct = args.indexOf(name)
  if (direct >= 0) return args[direct + 1] ?? fallback
  const inline = args.find(arg => arg.startsWith(`${name}=`))
  return inline ? inline.slice(name.length + 1) : fallback
}

async function findViteConfig(root, explicit) {
  if (explicit) {
    const config = path.resolve(root, explicit)
    if (!(await exists(config))) throw new Error(`Vite 配置文件不存在: ${explicit}`)
    return config
  }
  for (const name of VITE_CONFIG_FILES) {
    const config = path.join(root, name)
    if (await exists(config)) return config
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

async function transformConfig(root, configFile, isEsm, viteEntry) {
  const esbuildEntry = createRequire(viteEntry).resolve('esbuild')
  const esbuild = await import(pathToFileURL(esbuildEntry).href)
  const source = await fs.readFile(configFile, 'utf8')
  const extension = path.extname(configFile).toLowerCase()
  const transformed = await esbuild.transform(source, {
    loader: ['.ts', '.mts', '.cts'].includes(extension) ? 'ts' : 'js',
    format: isEsm ? 'esm' : 'cjs',
    platform: 'node',
    target: `node${process.versions.node}`,
    sourcefile: configFile,
    sourcemap: 'inline',
  })
  // Keep the generated file beside the original config so its relative and
  // package imports retain the same resolution base.
  const output = path.join(
    root,
    `.web-builder-vite-config-${process.pid}-${Date.now()}.${isEsm ? 'mjs' : 'cjs'}`,
  )
  await fs.writeFile(output, transformed.code)
  return output
}

async function loadUserConfig(root, configEnv, explicit, viteEntry) {
  const configFile = await findViteConfig(root, explicit)
  if (!configFile) return { config: {}, generated: null }

  const extension = path.extname(configFile).toLowerCase()
  const isEsm = ['.mjs', '.mts'].includes(extension) ||
    (!['.cjs', '.cts'].includes(extension) && await packageIsModule(root))
  const source = await fs.readFile(configFile, 'utf8')
  const needsTransform = ['.ts', '.mts', '.cts'].includes(extension) ||
    (extension === '.js' && !isEsm && /\b(?:import|export)\b/.test(source))
  const generated = needsTransform
    ? await transformConfig(root, configFile, isEsm, viteEntry)
    : null
  try {
    const loaded = await import(pathToFileURL(generated || configFile).href)
    const exported = loaded.default ?? loaded
    const config = typeof exported === 'function' ? await exported(configEnv) : await exported
    if (!config || typeof config !== 'object' || Array.isArray(config)) {
      throw new Error(`Vite 配置必须导出对象或返回对象: ${path.basename(configFile)}`)
    }
    return { config, generated }
  } catch (error) {
    if (generated) await fs.rm(generated, { force: true }).catch(() => {})
    throw error
  }
}

export async function runViteBuild(root, args = []) {
  root = path.resolve(root)
  const mode = optionValue(args, '--mode', 'production')
  const explicitConfig = optionValue(args, '--config')
  const viteEntry = path.join(root, 'node_modules', 'vite', 'dist', 'node', 'index.js')
  const vite = await import(pathToFileURL(viteEntry).href)
  let generated = null
  try {
    const configEnv = { command: 'build', mode, isSsrBuild: false, isPreview: false }
    const loaded = await loadUserConfig(root, configEnv, explicitConfig, viteEntry)
    generated = loaded.generated
    const config = vite.mergeConfig(loaded.config, {
      configFile: false,
      root,
      mode,
    })
    await vite.build(config)
  } finally {
    if (generated) await fs.rm(generated, { force: true }).catch(() => {})
    try {
      const esbuildEntry = createRequire(viteEntry).resolve('esbuild')
      const esbuild = await import(pathToFileURL(esbuildEntry).href)
      esbuild.stop?.()
    } catch {}
  }
}

export async function runViteDevServer(project, { host, port }) {
  project = path.resolve(project)
  const viteEntry = path.join(project, 'node_modules', 'vite', 'dist', 'node', 'index.js')
  const vite = await import(pathToFileURL(viteEntry).href)
  let generated = null
  let server = null
  try {
    const configEnv = { command: 'serve', mode: 'development', isSsrBuild: false, isPreview: false }
    const loaded = await loadUserConfig(project, configEnv, undefined, viteEntry)
    generated = loaded.generated
    const config = vite.mergeConfig(loaded.config, {
      configFile: false,
      root: project,
      cacheDir: path.join(project, '.web_builder', 'vite-cache'),
      optimizeDeps: {
        esbuildOptions: {
          absWorkingDir: project,
          plugins: [sandboxDependencyResolver(project)],
        },
      },
      server: { host, port, strictPort: true },
    })
    server = await vite.createServer(config)
    await server.listen()
    if (generated) {
      await fs.rm(generated, { force: true }).catch(() => {})
      generated = null
    }

    server.printUrls()
    const localUrl = `http://localhost:${port}/`
    const networkUrl = server.resolvedUrls?.network?.[0] || null
    process.stdout.write(`本地访问: ${localUrl}\n`)
    if (networkUrl) process.stdout.write(`局域网访问: ${networkUrl}\n`)

    await new Promise(resolve => {
      process.once('SIGINT', resolve)
      process.once('SIGTERM', resolve)
    })
  } finally {
    if (generated) await fs.rm(generated, { force: true }).catch(() => {})
    if (server) await server.close().catch(() => {})
  }
}

const args = process.argv.slice(2)
const project = optionValue(args, '--project')
if (!project) {
  console.error('用法: node vite_build.mjs --project <项目目录> [--mode <模式>] [--config <配置>]')
  process.exit(2)
}
const projectIndex = args.indexOf('--project')
const remaining = args.filter((arg, index) =>
  !arg.startsWith('--project=') &&
  (projectIndex < 0 || (index !== projectIndex && index !== projectIndex + 1)),
)
const action = remaining.includes('--serve')
  ? runViteDevServer(project, {
      host: optionValue(remaining, '--host', '127.0.0.1'),
      port: Number(optionValue(remaining, '--port', 5173)),
    })
  : runViteBuild(project, remaining)
action.catch(error => {
  console.error(error.stack || error)
  process.exit(1)
})
