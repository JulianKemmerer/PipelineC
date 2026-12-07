"""Put GPIO LED bits 0 to 2 on the pico-ice's active-low RGB LED."""

from pypeline import MAIN
import board.pico_ice.rgb_led as led_pins
import gpio.hardware.gpio_device as gpio


@MAIN
def gpio_pico_ice_pins():
    gpio.buttons = 0
    gpio.switches = 0
    led_pins.led_r = ~gpio.leds[0]
    led_pins.led_g = ~gpio.leds[1]
    led_pins.led_b = ~gpio.leds[2]
