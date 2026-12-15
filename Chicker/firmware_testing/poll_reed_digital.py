# Reed check on GPIO 9: prints the pin value until you press Ctrl+C
from machine import Pin
import utime

shell_pin = Pin(9, Pin.IN)

previous_value = shell_pin.value()
print("start:", previous_value)

while True:
    value = shell_pin.value()

    # flag changes so a brief close isn't missed between prints
    if value != previous_value:
        print("CHANGED ->", value)
        previous_value = value

    print(value)
    utime.sleep_ms(100)