/* NEW ========================== */
// The CAN protocol's codes the state machines use, as in rp2040firmware/comms/protocol.py.
// Frame encoding and decoding come with the CAN driver.
#ifndef PROTOCOL_H
#define PROTOCOL_H

#include <stdint.h>

// ---- modes (MODE, KICK and DAMP frames)
#define MODE_IDLE 0
#define MODE_CHARGE 1
#define MODE_AUTOKICK 2
#define MODE_DAMP 3

// ---- events (EVENT frame); 0 means no event this pass
#define EV_NONE 0
/* CHANGED: layouts match protocol.py, HV in b */
#define EV_BOOT 1             // a = reset cause, c = FW major*100 + minor
#define EV_KICK_FIRED 2       // a = width_us, b = HV dV before, c = HV dV after (PW/1000 + 25 ms later)
#define EV_DAMP_DONE 3        // a = hold_ms actual, b = HV dV before the Initial Kick, c = HV dV at the end
#define EV_ARM_EXPIRED 4      // a = kick width, b = HV dV, c = 1 armed, no ball; 0 asked, never armed
#define EV_FAULT 5            // a = fault code, b = HV dV
#define EV_CMD_REJECTED 6     // a = CAN id, b = command kind, c = reason
#define EV_HEARTBEAT_LOST 7   // a = heartbeat gaps so far, b = HV dV
/* END ========================== */
#define EV_SHELL_READING 9
/* CHANGED: HV moved from a to b, where every event keeps it */
#define EV_SAFE_CHG_DONE 10   // b = HV dV
/* END ========================== */

// ---- fault codes (STATUS byte 3, EVENT FAULT a)
/* CHANGED: 1-4 the charge machine, 5-6 the board; kept in step with protocol.py */
#define F_CHG_UVLO_THERMAL 1
#define F_CHG_TOO_SLOW 2
#define F_CHG_OVERVOLT 3           // was F_OVERVOLT
#define F_CHG_NOT_GRANTED 4        // the power stage never let CHARGE go high within 1 s
#define F_CAN_INIT 5               // CAN start failed at power-up, was 4
#define F_CRASH 6                  // an exception reached main.py: the board stays crashed, blinking this code. Was 5
/* END ========================== */
/* NEW: the 2026-12-16 numbering, kept in step with protocol.py; 11-19 = power stage */
#define F_DRIVER_SELFTEST 11       // a driver's boot self-test failed
#define F_NO_PULSE_AFTER_FIRE 12   // no rising edge within 10 ms of a fire
#define F_STUCK_HIGH_AFTER_FIRE 13 // rose but never fell within 10 ms of a fire
#define F_PULSE_AFTER_STOP 14      // a rising edge within 10 ms after a stop PWM
#define F_STUCK_HIGH_AFTER_STOP 15 // pin still high 10 ms after a stop PWM
#define F_STUCK_HIGH_AT_REST 16    // pin high while the driver is idle
#define F_FIRE_WHILE_CHARGING 17   // a fire or PWM start asked while CHARGE is on
#define F_CHARGE_AND_DISCHARGE 18  // charge_req and discharge_req both on
#define F_CHG_PIN_READBACK 19      // CHARGE / ~DISCHARGE don't read back as written
/* END ========================== */

// A Pi command after CAN Receive checked it: only the fields its mode uses are set
typedef struct {
    uint8_t mode;             // MODE_IDLE / CHARGE / AUTOKICK / DAMP
    uint32_t width_us;        // AUTOKICK: kick pulse width
    uint32_t freq_hz;         // DAMP: PWM frequency
    float duty;               // DAMP: duty, percent
    uint32_t hold_ms;         // DAMP: timeout
    uint32_t init_kick_us;    // DAMP: Initial Kick pulse width
} Command;

// One machine's event output for CAN Send
typedef struct {
    uint8_t code;             // EV_NONE = no event this pass
    int32_t a;
    int32_t b;
    int32_t c;
} Event;

#endif
/* END ========================== */
