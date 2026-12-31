// Every constant the state machines read, as in rp2040firmware/constants.py (same names, same source tags).
// A struct, not #defines, so the tests can run a copy with changed timings (as make_test_constants does).
#ifndef CONSTANTS_H
#define CONSTANTS_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    // ---- charge machine (chart page 5)
    uint32_t BATT_SETTLE_MS;
    uint32_t NEW_CHARGE_WAIT_MS;
    uint32_t CHARGE_SPACING_MS;
    uint32_t CHARGE_START_CHECK_MS;
    // Charge not granted fault
    uint32_t CHARGE_GRANT_TIMEOUT_MS;
    uint32_t CHARGE_TIMEOUT_MS;
    uint32_t TOPOFF_PERIOD_MS;
    bool SAFE_CHARGE;
    uint32_t SAFE_CHARGE_MS;
    uint32_t SAFE_CHARGE_WAIT_MS;
    float OVERVOLT_V;
    uint32_t OVERVOLT_SAMPLES;

    // ---- kick (Kick sheet)
    uint32_t KICK_MIN_US;
    uint32_t KICK_MAX_US;
    float KICK_MIN_HV;
    uint32_t KICK_ARM_TIMEOUT_MS;
    uint32_t KICK_MIN_INTERVAL_MS;
    // Kick sheet's EVERY PASS box
    uint32_t KICK_HV_SETTLE_MS;

    // ---- damp (Damp sheet)
    float DAMP_MIN_HV;
    uint32_t DAMP_INITIAL_KICK_US;
    uint32_t DAMP_INITIAL_KICK_MAX_US;
    uint32_t DAMP_SETTLE_PW_MULTIPLE;
    uint32_t DAMP_HOLD_MS_DEFAULT;
    uint32_t DAMP_HOLD_MS_MAX;
    uint32_t DAMP_COIL_OFF_WAIT_MS;
    float DAMP_MIN_HOLD_HV;
    uint32_t DAMP_BEAM_BLANK_MS;
    uint32_t DAMP_FREQ_DEFAULT;
    uint32_t DAMP_FREQ_MIN;
    uint32_t DAMP_FREQ_MAX;
    float DAMP_DUTY_DEFAULT;
    float DAMP_DUTY_MIN;
    float DAMP_DUTY_MAX;
    uint32_t DAMP_ADJUST_PERIOD_MS;
    uint32_t DAMP_SEGMENT_MS;

    // ---- damping duty formula (kicker.py damp_duty)
    float DAMP_MIN_V;
    uint32_t DAMP_COMP_MODE;
    float DAMP_COMP_MAX_GAIN;
    float DAMP_LEGACY_NOMINAL_V;
    float DAMP_LEGACY_EXP;
    uint32_t DAMP_CATCH_MS;
    float DAMP_CATCH_BOOST;
    float DAMP_R_EFF_OHM;
    float DAMP_MAX_HOLD_POWER_W;

    // ---- power stage (flowcharts/fw-flowcharts/pngs/power-stage.png)
    uint32_t CHG_DISCHARGE_DEADTIME_MS;
    uint32_t PULSE_CHECK_MS;
} Constants;

// the match values, in constants.c
extern const Constants default_constants;

#endif
