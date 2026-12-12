/* SPDX-License-Identifier: GPL-2.0-only */
#pragma once
#include <linux/input.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum { KEYBOARD, POINTER, CONSUMER, REPORT_COUNT };
enum { KEYBOARD_SIZE = 8, POINTER_SIZE = 4, CONSUMER_SIZE = 1, SLOTS = 4 };

extern const uint8_t report_map[];
extern const size_t report_map_size;
extern const size_t report_sizes[REPORT_COUNT];

struct keyboard {
    bool down[KEY_CNT];
    uint8_t last[KEYBOARD_SIZE], last_consumer;
};

struct contact { int id, x, y; };
struct touchpad {
    struct contact contacts[SLOTS], previous[SLOTS];
    int slot, scroll, button;
    bool click;
};

typedef void (*report_fn)(void *, int, const uint8_t *);

void keyboard_reset(struct keyboard *);
void keyboard_event(struct keyboard *, const struct input_event *, report_fn, void *);
void touchpad_reset(struct touchpad *);
void touchpad_event(struct touchpad *, const struct input_event *, report_fn, void *);
