/* Status LEDs of the smart PCB: white (D2, GPIO 8) and green (D3, GPIO 9, shared with BOOT), each off,
   solid or blinking. A pin pulls low to light its LED. */
#pragma once

#include <cstdint>

#include "units.h"

/* Which LEDs are lit, as a bit mask. */
constexpr uint8_t LEDS_NONE = 0;
constexpr uint8_t LED_WHITE = 1 << 0;
constexpr uint8_t LED_GREEN = 1 << 1;
constexpr uint8_t LEDS_BOTH = LED_WHITE | LED_GREEN;

constexpr std::chrono::milliseconds SOLID = 0ms;

struct led_look_t {
    uint8_t leds;
    std::chrono::milliseconds blink;  // half period, or SOLID
    uint8_t leds_alt;                 // LEDs lit in the other blink phase
};

constexpr led_look_t LED_OFF{LEDS_NONE, SOLID, LEDS_NONE};
constexpr led_look_t LED_PAIRING{LED_WHITE, 500ms, LEDS_NONE};    // waiting to be paired
constexpr led_look_t LED_JOINING{LED_WHITE, 250ms, LED_GREEN};    // pairing in progress: white / green
constexpr led_look_t LED_PAIRED{LED_GREEN, SOLID, LEDS_NONE};     // shown for a moment after pairing
constexpr led_look_t LED_NO_THREAD{LED_GREEN, 1s, LEDS_NONE};     // paired, Thread network lost
constexpr led_look_t LED_UPDATING{LEDS_BOTH, 1s, LEDS_NONE};      // firmware update downloading / applying
constexpr led_look_t LED_IDENTIFY{LED_WHITE, 150ms, LEDS_NONE};
/* While BOOT is held, the button itself lights the green LED; these only drive the white one. */
constexpr led_look_t LED_RESETTING{LED_WHITE, SOLID, LEDS_NONE};  // BOOT held
constexpr led_look_t LED_RESET{LED_WHITE, 100ms, LEDS_NONE};      // BOOT held long enough: clearing pairings

/* Sets up both pins; call before the BOOT button is set up. */
void led_init();
/* What the device state calls for. */
void led_set(led_look_t look);
/* Shown over led_set() until led_override_clear(), e.g. while identifying. */
void led_override(led_look_t look);
void led_override_clear();

/* True while the green LED pulls GPIO 9 low: BOOT can't be read then. */
bool led_green_driving();
/* Called each time the green LED lets go of GPIO 9 again, so the button can be read (and wake the chip)
   again. */
void led_on_green_released(void (*callback)());
