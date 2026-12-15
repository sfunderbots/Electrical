/* NEW ========================== */
// PASS / FAIL lines, like bench/onboard/scenarios.py. Runs on the PC only, never on the board.
#ifndef TEST_HARNESS_H
#define TEST_HARNESS_H

#include <stdio.h>

extern int checks_run;
extern int checks_failed;

// One PASS / FAIL line; a macro so the FAIL line shows the file and line
#define CHECK(description, passed)                                                       \
    do {                                                                                 \
        checks_run += 1;                                                                 \
        if (passed) {                                                                    \
            printf("  PASS  %s\n", description);                                         \
        } else {                                                                         \
            checks_failed += 1;                                                          \
            printf("  FAIL  %s  (%s:%d)\n", description, __FILE__, __LINE__);            \
        }                                                                                \
    } while (0)

void test_mode_sm(void);
void test_charge_sm(void);

#endif
/* END ========================== */
