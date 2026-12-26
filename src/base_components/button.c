#include "button.h"
#include "hal/printf_selector.h"
#include "hal/tasks.h"
#include "hal/timer.h"
#include <stdbool.h>
#include <stddef.h>

void _btn_gpio_callback(hal_gpio_pin_t pin, void *arg);
void _btn_update_callback(void *arg);
void btn_update_debounced(button_t *button, uint8_t is_pressed,
                          uint32_t changed_at);
static void btn_schedule_held_check(button_t *button);

// While a button is held its pin level is re-checked periodically, as a
// safety net for missed GPIO edge interrupts. Fast until the long press
// fires (so a release missed during a short press is caught before it turns
// into a long press), slower afterwards, and rare once held for a while
// (toggle switches can stay "pressed" for a long time, something can lean on
// a battery remote, and every check wakes the chip up).
#define BUTTON_HELD_POLL_MS          50
#define BUTTON_HELD_POLL_SLOW_MS     250
#define BUTTON_HELD_POLL_IDLE_MS     5000
#define BUTTON_HELD_IDLE_AFTER_MS    10000

// After a long press, every 2nd slow check (500 ms) also tells the owner that
// the button is still held, 10 times (5 s) at most. A receiver can then tell a
// lost release from a button that is still held.
#define BUTTON_STILL_HELD_CHECKS     2
#define BUTTON_STILL_HELD_REPORTS    10

void btn_init(button_t *button) {
    // During device startup, button may be already pressed, but this should not
    // be detected as user press. So, to avoid such situation, special init is
    // required.
    uint8_t state = hal_gpio_read(button->pin);

    if (state == button->pressed_when_high) {
        button->pressed      = true;
        button->long_pressed = true;
    }
    button->debounce_last_state = state;
    button->update_task.handler = _btn_update_callback;
    button->update_task.arg     = button;
    hal_tasks_init(&button->update_task);
    hal_gpio_callback(button->pin, _btn_gpio_callback, button);
    if (button->pressed) {
        btn_schedule_held_check(button);
    }
}

void _btn_gpio_callback(hal_gpio_pin_t pin, void *arg) {
    button_t *button    = (button_t *)arg;
    uint8_t   new_state = hal_gpio_read(button->pin);

    if (new_state == button->debounce_last_state) {
        return;
    }

    hal_tasks_unschedule(&button->update_task);
    button->debounce_last_state  = new_state;
    button->debounce_last_change = hal_millis();
    hal_tasks_schedule(&button->update_task, button->debounce_delay_ms);
}

// Schedule the next check while the button is held. Besides timing the long
// press, this keeps re-reading the pin so that a missed release edge is
// noticed (see _btn_update_callback).
static void btn_schedule_held_check(button_t *button) {
    uint32_t pressed_for = hal_millis() - button->pressed_at_ms;
    uint32_t delay;

    if (button->long_pressed) {
        delay = pressed_for < BUTTON_HELD_IDLE_AFTER_MS
                ? BUTTON_HELD_POLL_SLOW_MS
                : BUTTON_HELD_POLL_IDLE_MS;
    } else {
        delay = pressed_for < button->long_press_duration_ms
                ? button->long_press_duration_ms - pressed_for
                : 0;
        if (delay > BUTTON_HELD_POLL_MS) {
            delay = BUTTON_HELD_POLL_MS;
        }
    }
    hal_tasks_schedule(&button->update_task, delay);
}

static void btn_report_still_held(button_t *button) {
    if (button->still_held_checks_left == 0) {
        return;
    }
    button->still_held_checks_left--;
    if (button->still_held_checks_left % BUTTON_STILL_HELD_CHECKS == 0 &&
        button->on_still_held != NULL) {
        button->on_still_held(button->callback_param);
    }
}

// The clock can start again from zero while a button is held (every 268 s on
// Telink). Measured across that, a tap looks like a very long press, so time it
// from the restart instead.
static void btn_handle_clock_restart(button_t *button) {
    uint32_t now = hal_millis();

    if (now < button->debounce_last_change) {
        button->debounce_last_change = now;
    }
    if (now < button->pressed_at_ms) {
        button->pressed_at_ms = now;
    }
}

void _btn_update_callback(void *arg) {
    button_t *button = (button_t *)arg;
    uint8_t   state  = hal_gpio_read(button->pin);

    btn_handle_clock_restart(button);

    if (state != button->debounce_last_state) {
        // The pin changed without a GPIO callback, i.e. an edge interrupt was
        // missed (e.g. a transition while the IRQ was being re-armed during
        // contact bounce). Without this check the button would stay "pressed"
        // until the next real edge, which shows up as a spurious long press
        // followed by a late release. Treat it like a regular change and
        // restart the debounce window.
        printf("Missed edge detected\r\n");
        button->debounce_last_state  = state;
        button->debounce_last_change = hal_millis();
        hal_tasks_schedule(&button->update_task, button->debounce_delay_ms);
        return;
    }

    uint8_t is_pressed = state == button->pressed_when_high;

    if (is_pressed && button->long_pressed) {
        btn_report_still_held(button);
    }
    btn_update_debounced(button, is_pressed, button->debounce_last_change);
    if (button->pressed) {
        btn_schedule_held_check(button);
    }
}

void btn_update_debounced(button_t *button, uint8_t is_pressed,
                          uint32_t changed_at) {
    if (!button->pressed && is_pressed) {
        printf("Press detected\r\n");
        button->pressed_at_ms = changed_at;
        button->pressed       = true;
        if (button->on_press != NULL) {
            button->on_press(button->callback_param);
        }
        if (changed_at - button->released_at_ms < button->multi_press_duration_ms) {
            button->multi_press_cnt += 1;
            printf("Multi press detected: %d\r\n", button->multi_press_cnt);
            if (button->on_multi_press != NULL) {
                button->on_multi_press(button->callback_param, button->multi_press_cnt);
            }
        } else {
            button->multi_press_cnt = 1;
        }
    } else if (button->pressed && !is_pressed) {
        printf("Release detected\r\n");
        button->released_at_ms = changed_at;
        button->pressed        = false;
        button->long_pressed   = false;
        if (button->on_release != NULL) {
            button->on_release(button->callback_param);
        }
    }
    button->pressed = is_pressed;

    uint32_t now = hal_millis();
    if (is_pressed && !button->long_pressed &&
        (button->long_press_duration_ms <= (now - button->pressed_at_ms))) {
        button->long_pressed           = true;
        button->still_held_checks_left =
            BUTTON_STILL_HELD_CHECKS * BUTTON_STILL_HELD_REPORTS;
        printf("Long press detected\r\n");
        if (button->on_long_press != NULL) {
            button->on_long_press(button->callback_param);
        }
    }
}
