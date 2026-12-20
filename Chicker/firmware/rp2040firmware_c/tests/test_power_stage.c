// The power stage on the PC: every rule on its chart, with the hardware faked behind hal.h.
#include <string.h>
#include "test_harness.h"
#include "../src/hardware/power_stage.h"

// one loop pass on the board, about 2 ms
#define PASS_MS 2

// ---- the fake hardware behind hal.h
typedef struct {
    bool selftest_ok;
    bool busy;
    bool pin_high;
    bool rise_seen;
    bool fall_seen;
    bool shut_down;
    int fires;
    KickerActionType last_action;
} FakeDriver;

static uint32_t now_ms;
static uint8_t charge_level;
static uint8_t not_discharge_level;

// -1 = reads what was written, 0 / 1 = stuck at that level
static int charge_stuck_at;

static FakeDriver drivers[2];
static PowerStage power;

uint32_t hal_now_ms(void) { return now_ms; }
void hal_write_charge(uint8_t level) { charge_level = level; }
uint8_t hal_read_charge(void) { return charge_stuck_at >= 0 ? (uint8_t)charge_stuck_at : charge_level; }
void hal_write_not_discharge(uint8_t level) { not_discharge_level = level; }
uint8_t hal_read_not_discharge(void) { return not_discharge_level; }
bool hal_driver_selftest_ok(DriverId driver) { return drivers[driver].selftest_ok; }
bool hal_driver_idle(DriverId driver) { return !drivers[driver].busy; }
bool hal_pin_high(DriverId driver) { return drivers[driver].pin_high; }
bool hal_pin_rise_seen(DriverId driver) { return drivers[driver].rise_seen; }
bool hal_pin_fall_seen(DriverId driver) { return drivers[driver].fall_seen; }
void hal_driver_shutdown(DriverId driver) { drivers[driver].shut_down = true; }

void hal_pin_edges_reset(DriverId driver)
{
    drivers[driver].rise_seen = false;
    drivers[driver].fall_seen = false;
}

void hal_driver_run(DriverId driver, const KickerAction *action)
{
    drivers[driver].last_action = action->type;
    if (action->type == ACT_FIRE_PW || action->type == ACT_START_PWM) {
        drivers[driver].fires += 1;
    }
}

// ---- helpers
static const KickerAction NONE = { .type = ACT_NONE };
static const KickerAction FIRE = { .type = ACT_FIRE_PW, .width_us = 500 };
static const KickerAction START_PWM = { .type = ACT_START_PWM, .freq_hz = 30000, .duty_percent = 12.0f,
                                        .duration_us = 1000000 };
static const KickerAction STOP = { .type = ACT_STOP_PWM };
static const KickerAction SET_DUTY = { .type = ACT_SET_DUTY, .duty_percent = 20.0f };

static void start(void)
{
    now_ms = 1000;
    charge_stuck_at = -1;
    memset(drivers, 0, sizeof drivers);
    drivers[KICKER_DRIVER].selftest_ok = true;
    drivers[CHIPPER_DRIVER].selftest_ok = true;
    power_stage_init(&power, &default_constants, now_ms);
}

// one loop pass: Kick/Chip Action, Pins
static void pass(const KickerAction *action, bool charge_req, bool discharge_req)
{
    now_ms += PASS_MS;
    power_stage_run_actions(&power, action, 200.0f);
    power_stage_apply(&power, charge_req, discharge_req);
}

static void passes(int count, const KickerAction *action, bool charge_req, bool discharge_req)
{
    for (int i = 0; i < count; i++) {
        pass(action, charge_req, discharge_req);
    }
}

static bool fault_is(uint8_t fault_code, int32_t value_c)
{
    return power.event.code == EV_FAULT && power.event.a == fault_code && power.event.c == value_c;
}

static bool all_safe(void)
{
    return charge_level == 0 && not_discharge_level == 0 && drivers[KICKER_DRIVER].shut_down
           && drivers[CHIPPER_DRIVER].shut_down;
}

void test_power_stage(void)
{
    printf("\n== power stage: pins\n");
    start();
    pass(&NONE, false, true);
    CHECK("boot: discharge on, CHARGE low", not_discharge_level == 0 && charge_level == 0 && power.dischg_on);
    pass(&NONE, true, false);
    CHECK("discharge just off: CHARGE waits out the dead time", charge_level == 0 && not_discharge_level == 1);
    passes(30, &NONE, true, false);
    CHECK("after 50 ms: CHARGE high", charge_level == 1 && power.charge_on);
    pass(&NONE, false, false);
    drivers[KICKER_DRIVER].busy = true;
    passes(10, &NONE, true, false);
    CHECK("kicker busy: CHARGE waits, no event", charge_level == 0 && power.event.code == EV_NONE);
    drivers[KICKER_DRIVER].busy = false;
    drivers[CHIPPER_DRIVER].busy = true;
    pass(&NONE, true, false);
    CHECK("chipper busy: CHARGE waits", charge_level == 0);
    drivers[CHIPPER_DRIVER].busy = false;
    pass(&NONE, true, false);
    CHECK("both idle: CHARGE high", charge_level == 1);
    CHECK("time_since_last_chg restarts at the edge", power_stage_time_since_last_chg(&power, now_ms) == 0);
    pass(&NONE, false, true);
    CHECK("discharge asked: CHARGE drops, the discharge waits", charge_level == 0 && not_discharge_level == 1);
    passes(30, &NONE, false, true);
    CHECK("50 ms after CHARGE off: discharge on", not_discharge_level == 0 && power.dischg_on);

    printf("\n== power stage: Pins faults\n");
    start();
    pass(&NONE, true, true);
    CHECK("CHARGE and discharge asked: F_CHARGE_AND_DISCHARGE", fault_is(F_CHARGE_AND_DISCHARGE, 0));
    CHECK("EV_FAULT b = HV in tenths", power.event.b == 2000);
    CHECK("force safe: pins safe, both drivers shut down", all_safe());
    CHECK("power_disabled latched", power.power_disabled);
    drivers[KICKER_DRIVER].shut_down = false;
    drivers[CHIPPER_DRIVER].shut_down = false;
    pass(&FIRE, true, false);
    CHECK("next pass: no second event, nothing fired, CHARGE low",
          power.event.code == EV_NONE && drivers[KICKER_DRIVER].fires == 0 && charge_level == 0);
    CHECK("...and forced safe again", all_safe());
    passes(100, &NONE, true, false);
    CHECK("still disabled 200 ms later, still safe", power.power_disabled && all_safe());

    start();
    pass(&NONE, false, false);
    charge_stuck_at = 1;
    pass(&NONE, false, false);
    CHECK("CHARGE reads high: F_CHG_PIN_READBACK, c = CHARGE", fault_is(F_CHG_PIN_READBACK, CHARGE_PIN_WRONG));

    printf("\n== power stage: Kick/Chip Action\n");
    start();
    pass(&FIRE, false, false);
    CHECK("fire handed on, pulse check pending", drivers[KICKER_DRIVER].fires == 1 && power.kicker_checks.pulse_pending);
    drivers[KICKER_DRIVER].rise_seen = true;
    drivers[KICKER_DRIVER].fall_seen = true;
    passes(6, &NONE, false, false);
    CHECK("10 ms later, rose and fell: no fault", power.event.code == EV_NONE && !power.kicker_checks.pulse_pending);

    start();
    pass(&FIRE, false, false);
    passes(6, &NONE, false, false);
    CHECK("no rise: F_NO_PULSE_AFTER_FIRE, c = KICK", fault_is(F_NO_PULSE_AFTER_FIRE, KICKER_DRIVER));
    CHECK("Action's force safe: everything safe", all_safe());

    start();
    pass(&START_PWM, false, false);
    drivers[KICKER_DRIVER].rise_seen = true;
    passes(6, &NONE, false, false);
    CHECK("rose, never fell: F_STUCK_HIGH_AFTER_FIRE", fault_is(F_STUCK_HIGH_AFTER_FIRE, KICKER_DRIVER));

    start();
    pass(&START_PWM, false, false);
    pass(&STOP, false, false);
    drivers[KICKER_DRIVER].rise_seen = true;
    passes(6, &NONE, false, false);
    CHECK("pulse after stop: F_PULSE_AFTER_STOP", fault_is(F_PULSE_AFTER_STOP, KICKER_DRIVER));

    start();
    pass(&START_PWM, false, false);
    pass(&STOP, false, false);
    drivers[KICKER_DRIVER].busy = true;
    drivers[KICKER_DRIVER].pin_high = true;
    passes(6, &NONE, false, false);
    CHECK("high 10 ms after stop: F_STUCK_HIGH_AFTER_STOP", fault_is(F_STUCK_HIGH_AFTER_STOP, KICKER_DRIVER));

    start();
    pass(&START_PWM, false, false);
    pass(&STOP, false, false);
    CHECK("a stop ends the fire check", !power.kicker_checks.pulse_pending && power.kicker_checks.stop_pending);
    pass(&FIRE, false, false);
    CHECK("a fire ends the stop check", !power.kicker_checks.stop_pending);

    printf("\n== power stage: stop PWM every pass\n");
    start();
    passes(10, &STOP, false, false);
    CHECK("stops with no hold started: handed on, no check",
          drivers[KICKER_DRIVER].last_action == ACT_STOP_PWM && !power.kicker_checks.stop_pending);

    start();
    pass(&START_PWM, false, false);
    pass(&STOP, false, false);
    drivers[KICKER_DRIVER].rise_seen = true;
    passes(6, &STOP, false, false);
    CHECK("pulse after a real stop, stops repeating: still F_PULSE_AFTER_STOP",
          fault_is(F_PULSE_AFTER_STOP, KICKER_DRIVER));

    start();
    pass(&START_PWM, false, false);
    drivers[KICKER_DRIVER].rise_seen = true;
    drivers[KICKER_DRIVER].fall_seen = true;
    passes(20, &NONE, false, false);
    passes(10, &STOP, false, false);
    CHECK("hold ran out by itself, then stops: latches reset once, no fault",
          power.event.code == EV_NONE && !power.kicker_checks.stop_pending && !power.kicker_checks.pwm_started);

    start();
    pass(&FIRE, false, false);
    drivers[KICKER_DRIVER].rise_seen = true;
    drivers[KICKER_DRIVER].fall_seen = true;
    passes(6, &STOP, false, false);
    CHECK("kick then stops every pass: fire check still passes",
          power.event.code == EV_NONE && !power.kicker_checks.pulse_pending);

    start();
    drivers[KICKER_DRIVER].pin_high = true;
    pass(&NONE, false, false);
    CHECK("idle and high: F_STUCK_HIGH_AT_REST", fault_is(F_STUCK_HIGH_AT_REST, KICKER_DRIVER));

    start();
    drivers[CHIPPER_DRIVER].selftest_ok = false;
    pass(&NONE, false, false);
    CHECK("chipper self-test failed: F_DRIVER_SELFTEST, c = CHIP", fault_is(F_DRIVER_SELFTEST, CHIPPER_DRIVER));

    start();
    passes(30, &NONE, true, false);
    pass(&FIRE, true, false);
    CHECK("fire with CHARGE high: F_FIRE_WHILE_CHARGING", fault_is(F_FIRE_WHILE_CHARGING, KICKER_DRIVER));
    CHECK("...not fired, and CHARGE dropped", drivers[KICKER_DRIVER].fires == 0 && charge_level == 0);

    start();
    pass(&SET_DUTY, false, false);
    CHECK("set duty passed straight on", drivers[KICKER_DRIVER].last_action == ACT_SET_DUTY);
    CHECK("the chipper gets none", drivers[CHIPPER_DRIVER].last_action == ACT_NONE);

    printf("\n== power stage: the first fault stops the pass\n");
    start();
    drivers[KICKER_DRIVER].pin_high = true;
    drivers[CHIPPER_DRIVER].selftest_ok = false;
    pass(&NONE, true, false);
    CHECK("one event, the kicker's", fault_is(F_STUCK_HIGH_AT_REST, KICKER_DRIVER));
    CHECK("Pins left CHARGE low", charge_level == 0);
}
