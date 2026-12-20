// The mode machine on the PC: each sheet, the renews, the damp's kick and the faults.
#include <string.h>
#include "test_harness.h"
#include "../src/state_machines/mode_sm/mode_sm.h"

// one loop pass on the board, about 2 ms
#define PASS_MS 2

// a pulse long ago, so no spacing wait holds anything up
#define LONG_AGO_MS 100000

// ---- the fake board around the machine
static ModeSM mode_sm;
static ModeInputs inputs;
static uint32_t now_ms;

// a fresh machine, ready, full bank, charger idle
static void start(void)
{
    now_ms = 1000;
    mode_sm_init(&mode_sm, &default_constants, now_ms);
    memset(&inputs, 0, sizeof inputs);
    inputs.ready = 1;
    inputs.HV_voltage = 200.0f;
    inputs.time_since_last_pulse_ms = LONG_AGO_MS;
    inputs.time_since_last_pulse_us = LONG_AGO_MS * 1000u;
}

// one pass, no command
static void step(void)
{
    now_ms += PASS_MS;
    inputs.command = NULL;
    mode_sm_update_state(&mode_sm, now_ms, &inputs);
}

// one pass with a command
static void step_with(const Command *command)
{
    now_ms += PASS_MS;
    inputs.command = command;
    mode_sm_update_state(&mode_sm, now_ms, &inputs);
}

// passes until time_ms has gone by
static void run_for(uint32_t time_ms)
{
    uint32_t end_ms = now_ms + time_ms;
    while ((int32_t)(end_ms - now_ms) > 0) {
        step();
    }
}

static int in_state(ModeState state)
{
    return mode_sm.state == state;
}

// passes until the machine is in state, for one-pass states; gives up after limit_ms
static void step_until(ModeState state, uint32_t limit_ms)
{
    uint32_t end_ms = now_ms + limit_ms;
    while (!in_state(state) && (int32_t)(end_ms - now_ms) > 0) {
        step();
    }
}

static const Command IDLE = { .mode = MODE_IDLE };
static const Command CHARGE = { .mode = MODE_CHARGE };
static const Command AUTOKICK = { .mode = MODE_AUTOKICK, .width_us = 1000 };
static const Command DAMP = { .mode = MODE_DAMP, .freq_hz = 30000, .duty = 12.0f, .hold_ms = 3000,
                              .init_kick_us = 800 };

// boots into Not Ready, then Idle once ready
static void to_idle(void)
{
    start();
    step();
}

// AUTOKICK from Idle, run to Wait for Kick
static void to_wait_for_kick(void)
{
    to_idle();
    step_with(&AUTOKICK);
    step();
    step();
    step();
    step();
}

// DAMP from Idle, run to the damp's Wait with the PWM on
static void to_damp_wait(void)
{
    to_idle();
    step_with(&DAMP);
    while (!in_state(WAIT) && !in_state(NOT_READY)) {
        // the Initial Kick is the last pulse from here
        if (in_state(INITIAL_KICK)) {
            inputs.time_since_last_pulse_ms = 0;
            inputs.time_since_last_pulse_us = 0;
        }
        step();
        inputs.time_since_last_pulse_ms += PASS_MS;
        inputs.time_since_last_pulse_us += PASS_MS * 1000u;
    }
}

// ==================================================================== Mode sheet
static void test_mode_sheet(void)
{
    printf("\n== mode sheet\n");
    start();
    CHECK("boots in Not Ready", in_state(NOT_READY));
    step();
    CHECK("ready -> Idle Mode", in_state(IDLE_MODE));
    CHECK("Idle dumps", mode_sm.chg_stop_mode_ctrl == 1);
    CHECK("Idle stops the PWM", mode_sm.kicker_action.type == ACT_STOP_PWM);
    CHECK("STATUS byte 0 = 1", mode_sm_status_mode(&mode_sm) == 1);

    step_with(&CHARGE);
    CHECK("CHARGE -> Charge Mode", in_state(CHARGE_MODE));
    CHECK("Charge Mode charges", mode_sm.chg_stop_mode_ctrl == 0 && mode_sm.chg_hold_mode_ctrl == 0);

    step_with(&AUTOKICK);
    CHECK("AUTOKICK from Charge -> De-arm Kick", in_state(DE_ARM_KICK));
    CHECK("STATUS byte 0 = 3", mode_sm_status_mode(&mode_sm) == STATUS_AUTOKICK);

    inputs.ready = 0;
    step();
    CHECK("ready == 0 -> Not Ready", in_state(NOT_READY));
    step_with(&IDLE);
    CHECK("Not Ready ignores commands", in_state(NOT_READY));
    inputs.ready = 1;
    step();
    CHECK("ready again -> Idle Mode", in_state(IDLE_MODE));
}

// ==================================================================== Kick sheet
static void test_kick_sheet(void)
{
    printf("\n== kick sheet\n");
    to_wait_for_kick();
    CHECK("AUTOKICK runs to Wait for Kick", in_state(WAIT_FOR_KICK));
    CHECK("armed in Wait for Kick", mode_sm.armed == 1);

    mode_sm_assign_kick(&mode_sm, false);
    CHECK("no ball, nothing assigned", mode_sm.kick_assigned == 0);

    step_with(&AUTOKICK);
    CHECK("an AUTOKICK repeat is a renew, no switch", in_state(WAIT_FOR_KICK));

    mode_sm_assign_kick(&mode_sm, true);
    step();
    CHECK("the beam -> Kick Charge Hold", in_state(KICK_CHARGE_HOLD));
    CHECK("Kick Charge Hold holds the charger", mode_sm.chg_hold_mode_ctrl == 1);

    step_with(&AUTOKICK);
    CHECK("a repeat during Kick Charge Hold keeps the kick", mode_sm.kick_assigned == 1);
    CHECK("done == 0 -> Kick with PW Assigned", in_state(KICK_WITH_PW_ASSIGNED));
    CHECK("fires the PW", mode_sm.kicker_action.type == ACT_FIRE_PW && mode_sm.kicker_action.width_us == 1000);
    CHECK("no EV_KICK_FIRED in the fire pass", mode_sm.event.code == EV_NONE && mode_sm.kick_fired_pending == 1);
    uint32_t fire_ms = now_ms;

    // the bank drains through the coil
    inputs.HV_voltage = 180.0f;

    step();
    CHECK("then De-arm Kick", in_state(DE_ARM_KICK) && mode_sm.kick_assigned == 0 && mode_sm.armed == 0);
    step();
    CHECK("then Kick Ready", in_state(KICK_READY));
    step();
    CHECK("one AUTOKICK = one kick", in_state(KICK_READY));

    // the EVERY PASS box sends it once PW/1000 + 25 ms have passed
    uint32_t drain_time_ms = 1000u / 1000u + default_constants.KICK_HV_SETTLE_MS;
    while (mode_sm.event.code != EV_KICK_FIRED && now_ms - fire_ms < 100) {
        step();
    }
    uint32_t sent_after_ms = now_ms - fire_ms;
    CHECK("EV_KICK_FIRED once the bank has drained",
          mode_sm.event.code == EV_KICK_FIRED && sent_after_ms >= drain_time_ms && sent_after_ms < drain_time_ms + PASS_MS);
    CHECK("EV_KICK_FIRED a = PW, b = HV before, c = HV after",
          mode_sm.event.a == 1000 && mode_sm.event.b == 2000 && mode_sm.event.c == 1800);
    step();
    CHECK("sent once", mode_sm.event.code == EV_NONE && mode_sm.kick_fired_pending == 0);

    printf("\n== kick timeout\n");
    to_wait_for_kick();
    run_for(default_constants.KICK_ARM_TIMEOUT_MS - 20);
    CHECK("still waiting before 2 s", in_state(WAIT_FOR_KICK));
    step_until(TIMEOUT, 30);
    CHECK("2 s, no ball -> Timeout", in_state(TIMEOUT));
    CHECK("EV_ARM_EXPIRED c = 1", mode_sm.event.code == EV_ARM_EXPIRED && mode_sm.event.c == 1);

    printf("\n== kick spacing and PW cap\n");
    to_idle();
    inputs.time_since_last_pulse_ms = 100;
    Command wide_kick = { .mode = MODE_AUTOKICK, .width_us = 9000 };
    step_with(&wide_kick);
    CHECK("PW capped to 5000 us", mode_sm.kick_PW == 5000);
    step();
    step();
    step();
    CHECK("waits for the 500 ms spacing", in_state(WAIT_FOR_SPACING));
    inputs.time_since_last_pulse_ms = default_constants.KICK_MIN_INTERVAL_MS;
    step();
    CHECK("spacing passed -> Arm Kick", in_state(ARM_KICK));

    printf("\n== kick below 100 V\n");
    to_wait_for_kick();
    inputs.HV_voltage = 90.0f;
    mode_sm_assign_kick(&mode_sm, true);
    step();
    CHECK("below 100 V it waits, charger free", in_state(WAIT_FOR_KICK) && mode_sm.chg_hold_mode_ctrl == 0);
    run_for(default_constants.KICK_ARM_TIMEOUT_MS + 100);
    CHECK("an assigned kick never times out", in_state(WAIT_FOR_KICK));
    inputs.HV_voltage = 100.0f;
    step();
    CHECK("100 V -> Kick Charge Hold", in_state(KICK_CHARGE_HOLD));

    printf("\n== Idle during a kick\n");
    to_wait_for_kick();
    step_with(&IDLE);
    CHECK("IDLE -> Idle Mode, disarmed", in_state(IDLE_MODE) && mode_sm.armed == 0);
    mode_sm_assign_kick(&mode_sm, true);
    CHECK("a ball after Idle isn't assigned", mode_sm.kick_assigned == 0);
}

// ==================================================================== Damp sheet
static void test_damp_sheet(void)
{
    printf("\n== damp sheet\n");
    to_damp_wait();
    CHECK("DAMP runs to Wait", in_state(WAIT));
    CHECK("STATUS byte 0 = 4", mode_sm_status_mode(&mode_sm) == STATUS_DAMP);

    step_with(&DAMP);
    CHECK("a DAMP repeat -> Renew Damp, not De-arm Damp",
          in_state(RENEW_DAMP) && mode_sm.kicker_action.type == ACT_RENEW_PWM);
    step();
    CHECK("back to Wait", in_state(WAIT));

    step_with(&AUTOKICK);
    CHECK("AUTOKICK held off while damp_active", mode_sm_status_mode(&mode_sm) == STATUS_DAMP);
    run_for(default_constants.DAMP_BEAM_BLANK_MS - 10);
    CHECK("still holding inside the 100 ms blank, not armed", mode_sm_status_mode(&mode_sm) == STATUS_DAMP
          && !in_state(STOP_PWM) && mode_sm.armed == 0);
    // b = HV before the Initial Kick (200 V), c = HV at the stop
    inputs.HV_voltage = 190.0f;
    step_until(STOP_PWM, 30);
    CHECK("after the blank -> Stop PWM", in_state(STOP_PWM) && mode_sm.kicker_action.type == ACT_STOP_PWM);
    CHECK("EV_DAMP_DONE at the stop", mode_sm.event.code == EV_DAMP_DONE);
    CHECK("EV_DAMP_DONE b = HV before the Initial Kick, c = HV now",
          mode_sm.event.b == 2000 && mode_sm.event.c == 1900);
    CHECK("Stop PWM sets mode = AUTOKICK", mode_sm.mode == MODE_AUTOKICK);
    CHECK("Stop PWM clears damp_active, not armed", mode_sm.damp_active == 0 && mode_sm.armed == 0);

    inputs.time_since_last_pulse_ms = 0;
    step();
    CHECK("then Coil Off Wait, not armed", in_state(COIL_OFF_WAIT) && mode_sm.armed == 0);
    mode_sm_assign_kick(&mode_sm, true);
    CHECK("the beam can't assign while the plunger comes back", mode_sm.kick_assigned == 0);
    step_with(&AUTOKICK);
    CHECK("an AUTOKICK repeat in Coil Off Wait is a renew", in_state(COIL_OFF_WAIT));

    inputs.time_since_last_pulse_ms = default_constants.DAMP_COIL_OFF_WAIT_MS;
    step();
    CHECK("50 ms -> Wait for Kick (Kick sheet), armed", in_state(WAIT_FOR_KICK) && mode_sm.armed == 1);
    CHECK("STATUS byte 0 = 3 after the damp's kick", mode_sm_status_mode(&mode_sm) == STATUS_AUTOKICK);
    mode_sm_assign_kick(&mode_sm, true);
    step();
    CHECK("the beam -> Kick Charge Hold", in_state(KICK_CHARGE_HOLD));
    step();
    CHECK("the damp's kick fires", in_state(KICK_WITH_PW_ASSIGNED));

    step();
    step();
    step_with(&DAMP);
    CHECK("a DAMP after the damp's kick is a switch", in_state(DE_ARM_DAMP));

    printf("\n== a DAMP cancels an AUTOKICK during the damp\n");
    to_damp_wait();
    step_with(&AUTOKICK);
    CHECK("the AUTOKICK is waiting", mode_sm.new_kick_request == 1);
    step_with(&DAMP);
    CHECK("the DAMP clears it, and Wait takes it as a renew", mode_sm.new_kick_request == 0 && in_state(RENEW_DAMP));
    run_for(default_constants.DAMP_BEAM_BLANK_MS + 20);
    CHECK("past the blank: still damping, no Stop PWM",
          mode_sm.mode == MODE_DAMP && mode_sm.damp_active == 1 && mode_sm_status_mode(&mode_sm) == STATUS_DAMP);

    printf("\n== AUTOKICK before the PWM starts\n");
    to_idle();
    step_with(&DAMP);
    step_until(INITIAL_KICK, 1000);
    CHECK("Initial Kick sets damp_active", in_state(INITIAL_KICK) && mode_sm.damp_active == 1);

    // the Initial Kick is the last pulse from here
    inputs.time_since_last_pulse_ms = 0;
    inputs.time_since_last_pulse_us = 0;
    step();
    step_with(&AUTOKICK);
    CHECK("an AUTOKICK in Wait for Settle stays on the Damp sheet",
          in_state(WAIT_FOR_SETTLE) && mode_sm.new_kick_request == 1);
    while (!in_state(STOP_PWM) && !in_state(DAMP_DONE)) {
        step();
        inputs.time_since_last_pulse_ms += PASS_MS;
        inputs.time_since_last_pulse_us += PASS_MS * 1000u;
    }
    CHECK("then Wait takes it after the blank -> Stop PWM", in_state(STOP_PWM));

    printf("\n== damp timeout\n");
    to_damp_wait();
    run_for(3000 + 10);
    CHECK("the timeout ends the damp", in_state(DAMP_READY) || in_state(DE_ARM_DAMP) || in_state(DAMP_DONE));

    printf("\n== damp below 30 V\n");
    to_damp_wait();
    inputs.HV_voltage = 25.0f;
    step();
    CHECK("HV <= 30 V -> Damp Done", in_state(DAMP_DONE) && mode_sm.event.code == EV_DAMP_DONE);

    printf("\n== AUTOKICK inside the blank, then the damp ends\n");
    to_damp_wait();
    step_with(&AUTOKICK);
    inputs.HV_voltage = 25.0f;
    step();
    CHECK("HV <= 30 V inside the blank -> Damp Done", in_state(DAMP_DONE));
    step();
    CHECK("the AUTOKICK -> Arm Expired", in_state(ARM_EXPIRED));
    CHECK("EV_ARM_EXPIRED c = 0, never armed", mode_sm.event.code == EV_ARM_EXPIRED && mode_sm.event.c == 0);

    printf("\n== Idle and a fault during a damp\n");
    to_damp_wait();
    step_with(&IDLE);
    CHECK("IDLE -> Idle Mode, PWM stopped", in_state(IDLE_MODE) && mode_sm.kicker_action.type == ACT_STOP_PWM);
    CHECK("Idle Mode clears damp_active", mode_sm.damp_active == 0);
    step_with(&AUTOKICK);
    CHECK("so an AUTOKICK from Idle still switches", in_state(DE_ARM_KICK));
    to_damp_wait();
    inputs.ready = 0;
    step();
    CHECK("ready == 0 -> Not Ready, PWM stopped",
          in_state(NOT_READY) && mode_sm.kicker_action.type == ACT_STOP_PWM);
}

void test_mode_sm(void)
{
    test_mode_sheet();
    test_kick_sheet();
    test_damp_sheet();
}
