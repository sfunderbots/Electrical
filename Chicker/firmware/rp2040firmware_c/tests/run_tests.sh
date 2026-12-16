#!/bin/sh
# Builds the state machines and their tests with the PC's gcc, then runs them. From rp2040firmware_c:
#   sh tests/run_tests.sh
# Warnings are errors, so the board build (stricter ARM compiler) doesn't meet them first.
set -e
cd "$(dirname "$0")/.."
mkdir -p tests/build
gcc -std=c11 -Wall -Wextra -Werror -O2 \
    src/constants.c src/hardware/damp_duty.c src/hardware/power_stage.c src/state_machines/*/*.c tests/*.c \
    -o tests/build/run_tests -lm
./tests/build/run_tests
