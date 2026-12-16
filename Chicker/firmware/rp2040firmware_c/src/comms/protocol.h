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
#define F_CHG_UVLO_THERMAL 1
#define F_CHG_TOO_SLOW 2
#define F_OVERVOLT 3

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
