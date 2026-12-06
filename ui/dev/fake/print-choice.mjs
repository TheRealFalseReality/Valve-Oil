// The print dialog's bed mesh and polar cooler for one print (Valve Oil's vo_print_choice). VO_PRINT_CHOICE holds the
// choice for the named file as Klipper does, refusing a mesh that isn't saved; the next print start uses it if it is
// that file, says so in the console, and drops it either way. The fake prints don't run a print start, so nothing
// meshes or cools.

// Klipper's parameters, quoted and escaped as its G-code parser (shlex) reads them.
function params(line) {
  const out = {}
  const words = line.trim().match(/(?:[^\s"\\]+|"(?:[^"\\]|\\.)*"|\\.)+/g) ?? []
  for (const word of words.slice(1)) {
    const text = word.replace(/"((?:[^"\\]|\\.)*)"/g, (_, inner) => inner.replace(/\\(.)/g, '$1'))
    const at = text.indexOf('=')
    if (at > 0) out[text.slice(0, at).toUpperCase()] = text.slice(at + 1)
  }
  return out
}

export function install(fake) {
  const { set, rpcError, pushConsole, state } = fake
  let pending = null

  fake.status((status) => {
    status.vo_print_choice = { pending_file: '', mesh_profile: null, polar_cooler: null }
  })
  fake.commands({ VO_PRINT_CHOICE: 'Choose the bed mesh and polar cooler for the next print of a file' })

  fake.gcode((C, _p, _words, line) => {
    if (C !== 'VO_PRINT_CHOICE') return false
    const p = params(line)
    if (p.CLEAR === '1') {
      pending = null
    } else {
      if (!p.FILE) throw rpcError('VO_PRINT_CHOICE needs FILE=')
      if (['printing', 'paused'].includes(state.status.print_stats.state)) throw rpcError('A print is running; choose for the next one when it has ended.')
      if (p.MESH_PROFILE && !(p.MESH_PROFILE in (state.status.bed_mesh?.profiles ?? {}))) throw rpcError(`No saved bed mesh is named '${p.MESH_PROFILE}'.`)
      if (p.POLAR_COOLER != null && !state.status['output_pin polar_cooler']) throw rpcError('This printer has no polar cooler.')
      pending = { file: p.FILE.replace(/^\//, ''), mesh: p.MESH_PROFILE ?? null, polar: p.POLAR_COOLER == null ? null : Number(p.POLAR_COOLER) }
    }
    set('vo_print_choice', { pending_file: pending?.file ?? '' })
    return true
  })

  fake.wrap('printer.print.start', (params, ws, next) => {
    const choice = pending
    pending = null
    const result = next(params, ws)
    const used = choice && choice.file === String(params.filename).replace(/^\//, '')
    set('vo_print_choice', { pending_file: '', mesh_profile: used ? choice.mesh : null, polar_cooler: used ? choice.polar : null })
    if (used) {
      const mesh = choice.mesh == null ? null : choice.mesh ? `loads ${choice.mesh}` : 'measures an adaptive mesh'
      const polar = choice.polar == null ? null : `polar cooler ${choice.polar ? 'on' : 'off'}`
      pushConsole(`// This print ${[mesh, polar].filter(Boolean).join(', ')}, as chosen for it`)
    }
    return result
  })
}
