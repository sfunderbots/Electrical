// Power stage: the safety driver for CHARGE, ~DISCHARGE, KICK and CHIP (flowcharts/fw-flowcharts/pngs/power-stage.png).
// The same logic as rp2040firmware/hardware/power_stage.py, one function per chart.
#ifndef POWER_STAGE_H
#define POWER_STAGE_H

#include <stdbool.h>
#include <stdint.h>
#include "../constants.h"
#include "../comms/protocol.h"
#include "hal.h"
#include "kicker_action.h"

// EV_FAULT c for F_CHG_PIN_READBACK: which pin read back wrong
#define CHARGE_PIN_WRONG 0
#define NOT_DISCHARGE_PIN_WRONG 1
#define BOTH_PINS_WRONG 2

// one driver's variables on the Kick/Chip Action chart
typedef struct {
    // a fire or start PWM waits for its 10 ms pulse check
    bool pulse_pending;
    uint32_t fire_time_ms;

    // a stop PWM waits for its 10 ms no-pulse check
    bool stop_pending;
    uint32_t stop_time_ms;

    // a hold was started: only the next stop PWM is checked, not the repeats
    bool pwm_started;
} DriverChecks;

typedef struct {
    const Constants *constants;

    // ---- outputs
    // STATUS flags, the DONE latch reset and the charge machine
    bool charge_on;
    bool dischg_on;

    // none / EV_FAULT for CAN Send; one at most a pass, the first fault stops the pass
    Event event;

    // to the supervisor's Ready: a fault, everything forced safe; latched until a reboot
    bool power_disabled;

    // ---- variables
    uint32_t chg_last_off_ms;
    uint32_t dischg_last_off_ms;
    uint32_t chg_last_on_ms;
    DriverChecks kicker_checks;
    DriverChecks chipper_checks;

    // hardcoded for now: no machine chips yet, the checks are already there
    KickerAction chipper_action;

    // b of the EV_FAULT, the main loop sets it every pass
    float HV_voltage;
} PowerStage;

void power_stage_init(PowerStage *power, const Constants *constants, uint32_t now_ms);

// Kick/Chip Action, after the mode machine: kicker_action, then the hardcoded chipper_action.
// HV_voltage is b of any EV_FAULT this pass
void power_stage_run_actions(PowerStage *power, const KickerAction *kicker_action, float HV_voltage);

// Pins, after the charge machine
void power_stage_apply(PowerStage *power, bool charge_req, bool discharge_req);

// ms since CHARGE last went high, for the charge machine
int32_t power_stage_time_since_last_chg(const PowerStage *power, uint32_t now_ms);

#endif
