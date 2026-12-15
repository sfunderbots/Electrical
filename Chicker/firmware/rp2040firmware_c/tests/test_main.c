/* NEW ========================== */
// Runs every test on the PC and prints the count, like scenarios.run_all.
#include "test_harness.h"

int checks_run = 0;
int checks_failed = 0;

int main(void)
{
    test_mode_sm();
    test_charge_sm();

    printf("\n%d checks, %d failed\n", checks_run, checks_failed);

    // non-zero exit so a script can tell it failed
    return checks_failed == 0 ? 0 : 1;
}
/* END ========================== */
