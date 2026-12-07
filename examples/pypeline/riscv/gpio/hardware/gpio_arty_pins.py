"""Connect the GPIO device to the Arty's green LEDs, buttons and switches."""

from pypeline import MAIN
import board.arty.buttons as button_pins
import board.arty.leds as led_pins
import board.arty.switches as switch_pins
import gpio.hardware.gpio_device as gpio


@MAIN
def gpio_arty_pins():
    led_pins.leds = gpio.leds
    gpio.buttons = button_pins.buttons
    gpio.switches = switch_pins.switches
