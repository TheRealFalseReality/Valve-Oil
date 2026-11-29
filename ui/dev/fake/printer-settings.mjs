// Settings → Printer: the Max 4's closed-loop X/Y drivers in its config, and the Valve Oil modules whose settings the
// section shows, as Klipper objects. Their status here is empty; the settings themselves are saved variables, which the
// core's SAVE_VARIABLE keeps.

export function install(fake) {
  fake.settings({ 'closed_loop x': {}, 'closed_loop y': {} })
  fake.status((status) => {
    for (const name of ['vo_pause_timeout', 'vo_homing_guard', 'vo_step_loss_monitor', 'vo_box_humidity', 'vo_box_circulation', 'vo_resonance_sweep', 'vo_box_link_monitor']) {
      status[name] ??= {}
    }
  })
}
