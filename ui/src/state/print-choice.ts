// The bed mesh and polar cooler chosen in the print dialog for the one print it starts (docs/print-start.md). The
// dialog starts from what the print would do without it, and sends Valve Oil's VO_PRINT_CHOICE for only what the
// operator changed, so a dialog left as it opened starts the print exactly as a slicer would.

export type PrintChoice = {
  /** A saved mesh's name, or '' for a fresh adaptive mesh of the print's area. */
  mesh: string
  /** Whether the polar cooler runs, or null where the dialog doesn't offer it. */
  polarCooler: boolean | null
}

const TRUE_WORDS = ['1', 'true', 'yes', 'on']
const truthy = (v: unknown) => (typeof v === 'string' ? TRUE_WORDS.includes(v.trim().toLowerCase()) : Number(v) > 0)

/** Whether the dialog offers the polar cooler: the printer has its pin and the operator says one is attached. */
export function polarCoolerOffered(objects: string[], variables: Record<string, unknown>) {
  return objects.includes('output_pin polar_cooler') && truthy(variables.vo_polar_cooler_attached)
}

/**
 * What the print does without a choice. The mesh is vo_start_bed_mesh_profile's. Valve Oil's OrcaSlicer start G-code
 * turns the polar cooler on, so it starts on for an OrcaSlicer file; otherwise it starts from QIDI's
 * enable_polar_cooler, which the Box flush follows.
 */
export function printChoiceDefaults(variables: Record<string, unknown>, offered: boolean, slicer: string | undefined): PrintChoice {
  const mesh = variables.vo_start_bed_mesh_profile
  return {
    mesh: mesh == null ? '' : String(mesh),
    polarCooler: offered ? /orca/i.test(slicer ?? '') || truthy(variables.enable_polar_cooler) : null,
  }
}

// Always quoted, so Klipper reads a name such as 1e5 or one with spaces as the text it is.
const quoted = (value: string) => `"${value.replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"`

/** VO_PRINT_CHOICE for what `chosen` changes from `defaults`, for the print of `filename`, or null if nothing. */
export function printChoiceCommand(filename: string, chosen: PrintChoice, defaults: PrintChoice): string | null {
  const words: string[] = []
  if (chosen.mesh !== defaults.mesh) words.push(`MESH_PROFILE=${quoted(chosen.mesh)}`)
  if (chosen.polarCooler != null && chosen.polarCooler !== defaults.polarCooler) words.push(`POLAR_COOLER=${chosen.polarCooler ? 1 : 0}`)
  return words.length ? `VO_PRINT_CHOICE FILE=${quoted(filename)} ${words.join(' ')}` : null
}

/** Drops a choice whose print didn't start. */
export const PRINT_CHOICE_CLEAR = 'VO_PRINT_CHOICE CLEAR=1'
