// The match values. Copied from rp2040firmware/constants.py: change both until the C version replaces it.
#include "constants.h"

const Constants default_constants = {
    // ---- charge machine (chart page 5)
    .BATT_SETTLE_MS = 2000,           // [RC26] "New Charge from Bat: Wait for 2s"
    .NEW_CHARGE_WAIT_MS = 50,         // [RC26] "New Charge: Wait for 50ms" (CHARGE held low)
    .CHARGE_SPACING_MS = 500,         // [Henry] GUARD "time since last chg >= 500ms" before every new cycle
    .CHARGE_START_CHECK_MS = 50,      // [RC26] "Charge Toggle Wait: wait for 50ms", then check the DONE latch
    // no power-stage wait reaches this state, so 1 s is a stuck flag
    .CHARGE_GRANT_TIMEOUT_MS = 1000,  // [Henry] "charge_on == 0 && time in state >= 1000ms": not granted fault
    .CHARGE_TIMEOUT_MS = 4500,        // [Henry] GUARD "time since last chg >= 4500ms": done still 1 = too slow
    .TOPOFF_PERIOD_MS = 5000,         // [Henry] GUARD "time since last chg >= 5000ms": toggle CHARGE to top off
    .SAFE_CHARGE = false,             // [Henry] safe_chg branch: charge to ~50 V once, then Disabled (bench)
    .SAFE_CHARGE_MS = 236,            // [Henry] GUARD "time since last chg >= 236ms" (~50 V)
    .SAFE_CHARGE_WAIT_MS = 5000,      // [Henry] "Charged to ~50V: wait 5s"
    .OVERVOLT_V = 225.0f,             // [Henry] X-1: ANY STATE HV >= 225 V -> Disabled
    .OVERVOLT_SAMPLES = 3,            // [Henry] X-1 trips after this many readings in a row

    // ---- kick (Kick sheet)
    .KICK_MIN_US = 100,               // [Henry] kick GUARD "PW >= 100 us"
    .KICK_MAX_US = 5000,              // [Henry] kick GUARD "PW <= 5000 us"
    .KICK_MIN_HV = 100.0f,            // [Henry] Wait for Kick: "HV >= 100V && kick_assigned"
    .KICK_ARM_TIMEOUT_MS = 2000,      // [RC26] an armed kick with no ball expires after this
    .KICK_MIN_INTERVAL_MS = 500,      // [Henry] "last kick >= 500ms": closer pulses combine into one
    // Kick sheet's EVERY PASS box, "PW/1000 + 25"
    .KICK_HV_SETTLE_MS = 25,          // [Henry] HV after the kick read this long after the pulse; well under NEW_CHARGE_WAIT_MS

    // ---- damp (Damp sheet)
    .DAMP_MIN_HV = 180.0f,            // [Henry] damp "HV >= 180" before Damp Charge Hold
    .DAMP_INITIAL_KICK_US = 800,      // [RC26] Initial Kick pulse width
    // [Henry] only a tap to push the plunger out, never a full kick
    .DAMP_INITIAL_KICK_MAX_US = 1000,
    .DAMP_SETTLE_PW_MULTIPLE = 5,     // [Henry] Wait for Settle: 5 x PW from the Initial Kick's start (800 us -> 4 ms)
    .DAMP_HOLD_MS_DEFAULT = 3000,     // [RC26] damp timeout when the DAMP command doesn't give one
    .DAMP_HOLD_MS_MAX = 5000,         // largest timeout a DAMP command may ask for
    .DAMP_COIL_OFF_WAIT_MS = 50,      // [Henry] Coil Off Wait: "time since last pulse >= 50 ms"
    .DAMP_MIN_HOLD_HV = 30.0f,        // [BENCH] Wait: "HV <= 30 V" ends the damp
    .DAMP_BEAM_BLANK_MS = 100,        // [BENCH] Wait: "kick_timer >= 100 ms" before Stop PWM
    .DAMP_FREQ_DEFAULT = 30000,       // [RC26]
    .DAMP_FREQ_MIN = 1000,
    .DAMP_FREQ_MAX = 40000,           // [RC26] ">37 kHz is pushing it"
    .DAMP_DUTY_DEFAULT = 12.0f,       // [RC26] percent
    .DAMP_DUTY_MIN = 0.5f,            // percent
    .DAMP_DUTY_MAX = 95.0f,           // [RC26]
    .DAMP_ADJUST_PERIOD_MS = 25,      // [RC26] Wait: "hv_adjust_timer >= DAMP_ADJUST_PERIOD_MS"
    .DAMP_SEGMENT_MS = 25,            // PIO segment length, same as DAMP_ADJUST_PERIOD_MS

    // ---- damping duty formula
    .DAMP_MIN_V = 60.0f,              // [RC26] lower clamp on HV inside the duty formula
    .DAMP_COMP_MODE = 2,              // 0 fixed, 1 hold force, 2 RoboCup 2026 formula
    .DAMP_COMP_MAX_GAIN = 2.0f,       // [NEW] hold-force gain cap
    .DAMP_LEGACY_NOMINAL_V = 210.0f,  // [RC26] mode 2 only
    .DAMP_LEGACY_EXP = 0.1f,          // [RC26] mode 2 only
    .DAMP_CATCH_MS = 0,               // [RC26] 120 ms catch boost, unused there -> off
    .DAMP_CATCH_BOOST = 2.0f,         // [RC26] percent
    .DAMP_R_EFF_OHM = 1.72f,          // [BENCH] fitted to the kick-drop table
    .DAMP_MAX_HOLD_POWER_W = 500.0f,  // [BENCH] placeholder, set from the bench hold-power sweep

    // ---- power stage
    .CHG_DISCHARGE_DEADTIME_MS = 50,  // [NEW] dead time in both directions
    // longer than the longest kick (5 ms) and one PWM period (1 ms at DAMP_FREQ_MIN)
    .PULSE_CHECK_MS = 10,             // the pin checks run this long after a fire or a stop PWM
};
