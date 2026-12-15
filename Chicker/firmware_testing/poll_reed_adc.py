# Reed check on GPIO 28 (ADC, flywire from SHELL_OFF): prints the voltage until you press Ctrl+C
from machine import ADC, Pin
import utime

# GPIO 9 is on the same net; its reset pull-down drags the divider low
shell_digital = Pin(9, Pin.IN, None)
shell_adc = ADC(28)

# same conversion and limits as the firmware (constants.py)
ADC_VREF = 3.3
ADC_FULL_SCALE = 65535.0
SHELL_ON_MAX_V = 1.2
SHELL_DISCONNECTED_MIN_V = 2.5


def shell_reading(voltage):
    """Name the level the way the firmware's thresholds see it."""
    if voltage < SHELL_ON_MAX_V:
        reading = "ON (reed closed)"
    elif voltage < SHELL_DISCONNECTED_MIN_V:
        reading = "OFF (reed open)"
    else:
        reading = "DISCONNECTED"
    return reading


previous_reading = None

while True:
    voltage = shell_adc.read_u16() * ADC_VREF / ADC_FULL_SCALE
    reading = shell_reading(voltage)

    # flag changes so a brief flick isn't missed between prints
    if reading != previous_reading:
        print("CHANGED ->", reading)
        previous_reading = reading

    print("%.2f V  %s" % (voltage, reading))
    utime.sleep_ms(100)
