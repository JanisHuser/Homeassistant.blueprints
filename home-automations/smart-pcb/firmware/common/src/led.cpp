#include "led.h"

#include <atomic>

#include <driver/gpio.h>
#include <esp_pm.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>

#include "board.h"

/* Each LED runs from 3V3 through 100 Ohm into its pin, so a pin lights its LED by pulling low and lets it go
   dark by letting go (open drain). Letting go keeps the strapping pull-ups on GPIO 8 and 9 working. */
static constexpr uint32_t LED_ON_LEVEL = GPIO_LEVEL_LOW;
static constexpr uint32_t LED_OFF_LEVEL = GPIO_LEVEL_HIGH;

static esp_pm_lock_handle_t awake;
static esp_timer_handle_t blink_timer;
static SemaphoreHandle_t lock;
static led_look_t base, over;
static bool overridden, lit, awake_held;
static std::atomic<bool> green_driving{false};
static void (*green_released)();

bool led_green_driving()
{
    return green_driving;
}

void led_on_green_released(void (*callback)())
{
    green_released = callback;
}

/*
 * GPIO 9 is also the BOOT button, whose pin is held through light sleep (gpio_hold_en, device.cpp) when
 * peripherals power down there, so it is only let out of its hold while the green LED pulls it. When BOOT
 * is already pressed, the button lights the LED itself; pulling the pin then would only hide the button,
 * so it isn't pulled.
 */
static void green(bool on)
{
    if (on == green_driving) {
        return;
    }
    if (on) {
        if (gpio_get_level(PIN_BUTTON) == BUTTON_PRESSED_LEVEL) {
            return;
        }
        green_driving = true;
#if CONFIG_PM_POWER_DOWN_PERIPHERAL_IN_LIGHT_SLEEP
        gpio_hold_dis(PIN_BUTTON);
#endif
        gpio_set_level(PIN_BUTTON, LED_ON_LEVEL);
        return;
    }
    gpio_set_level(PIN_BUTTON, LED_OFF_LEVEL);
#if CONFIG_PM_POWER_DOWN_PERIPHERAL_IN_LIGHT_SLEEP
    gpio_hold_en(PIN_BUTTON);
#endif
    green_driving = false;
    if (green_released) {
        green_released();
    }
}

static void show(uint8_t leds)
{
    gpio_set_level(PIN_LED_WHITE, (leds & LED_WHITE) ? LED_ON_LEVEL : LED_OFF_LEVEL);
    green(leds & LED_GREEN);
}

/* The chip stays out of light sleep while an LED is on: the pins must stay driven. */
static void stay_awake(bool on)
{
    if (!awake || on == awake_held) {
        return;
    }
    awake_held = on;
    if (on) {
        esp_pm_lock_acquire(awake);
    } else {
        esp_pm_lock_release(awake);
    }
}

static void blink(void *arg)
{
    xSemaphoreTake(lock, portMAX_DELAY);
    const led_look_t look = overridden ? over : base;
    if (look.blink != SOLID) {  // the look may have changed while this tick waited
        lit = !lit;
        show(lit ? look.leds : look.leds_alt);
    }
    xSemaphoreGive(lock);
}

/* Shows the current look; call with lock held. */
static void apply()
{
    const led_look_t look = overridden ? over : base;
    esp_timer_stop(blink_timer);
    if (look.leds == LEDS_NONE && look.leds_alt == LEDS_NONE) {
        show(LEDS_NONE);
        stay_awake(false);
        return;
    }
    stay_awake(true);
    lit = true;
    show(look.leds);
    if (look.blink != SOLID) {
        esp_timer_start_periodic(blink_timer, to_us(look.blink));
    }
}

void led_init()
{
    // White: open drain, let go. Green (BOOT): readable while driven; the button sets up its wake-up.
    gpio_set_level(PIN_LED_WHITE, LED_OFF_LEVEL);
    const gpio_config_t white = {.pin_bit_mask = 1ULL << PIN_LED_WHITE, .mode = GPIO_MODE_OUTPUT_OD};
    gpio_config(&white);
    gpio_set_level(PIN_BUTTON, LED_OFF_LEVEL);
    const gpio_config_t boot = {
        .pin_bit_mask = 1ULL << PIN_BUTTON, .mode = GPIO_MODE_INPUT_OUTPUT_OD, .pull_up_en = GPIO_PULLUP_ENABLE};
    gpio_config(&boot);

    const esp_timer_create_args_t timer_args = {.callback = blink, .name = "led"};
    ESP_ERROR_CHECK(esp_timer_create(&timer_args, &blink_timer));
    lock = xSemaphoreCreateMutex();
    if (esp_pm_lock_create(ESP_PM_NO_LIGHT_SLEEP, PM_LOCK_NO_ARG, "led", &awake) != ESP_OK) {
        awake = nullptr;  // no power management
    }
}

void led_set(led_look_t look)
{
    if (!lock) {
        return;  // led_init() not called
    }
    xSemaphoreTake(lock, portMAX_DELAY);
    base = look;
    if (!overridden) {
        apply();
    }
    xSemaphoreGive(lock);
}

void led_override(led_look_t look)
{
    if (!lock) {
        return;  // led_init() not called
    }
    xSemaphoreTake(lock, portMAX_DELAY);
    over = look;
    overridden = true;
    apply();
    xSemaphoreGive(lock);
}

void led_override_clear()
{
    if (!lock) {
        return;  // led_init() not called
    }
    xSemaphoreTake(lock, portMAX_DELAY);
    overridden = false;
    apply();
    xSemaphoreGive(lock);
}
