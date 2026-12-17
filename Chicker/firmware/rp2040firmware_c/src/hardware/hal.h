// The hardware the power stage touches: CHARGE, ~DISCHARGE, the ms clock and the two PIO drivers.
// The PC tests fill these in with fakes; on the board the Pico SDK will.
#ifndef HAL_H
#define HAL_H

#include <stdbool.h>
#include <stdint.h>
#include "kicker_action.h"

// which PIO driver, also EV_FAULT's c
typedef enum {
    KICKER_DRIVER = 0,
    CHIPPER_DRIVER = 1,
} DriverId;

// ---- clock
uint32_t hal_now_ms(void);

// ---- CHARGE and ~DISCHARGE: write a level, read back what the pin really is
void hal_write_charge(uint8_t level);
uint8_t hal_read_charge(void);
void hal_write_not_discharge(uint8_t level);
uint8_t hal_read_not_discharge(void);

// ---- the kicker and chipper drivers (hardware/kicker.py's Kicker)
// the boot self-test passed; set once at boot
bool hal_driver_selftest_ok(DriverId driver);

// no hold, nothing queued or running in the PIO
bool hal_driver_idle(DriverId driver);

// the pin reads high now
bool hal_driver_pin_high(DriverId driver);

// the pin went high / low since the last fire, start PWM or arm_edge_check
bool hal_pulse_rise_seen(DriverId driver);
bool hal_pulse_fall_seen(DriverId driver);

// clear both latches and old edges; the power stage calls it on the first stop only
void hal_driver_arm_edge_check(DriverId driver);

// fire / start / renew / set duty / stop, picked by the driver
void hal_driver_run(DriverId driver, const KickerAction *action);

// PIO stopped, pin low as plain GPIO, every later call refused
void hal_driver_shutdown(DriverId driver);

#endif
