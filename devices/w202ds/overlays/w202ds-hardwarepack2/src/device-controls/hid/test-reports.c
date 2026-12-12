/* SPDX-License-Identifier: GPL-2.0-only */
#include "reports.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

struct output {
    unsigned count[REPORT_COUNT];
    uint8_t report[REPORT_COUNT][KEYBOARD_SIZE];
};

static void record(void *ctx, int report, const uint8_t *data)
{
    struct output *out = ctx;
    ++out->count[report];
    memcpy(out->report[report], data, report_sizes[report]);
}

static void key(struct keyboard *kb, struct output *out, int code, int value)
{
    keyboard_event(kb, &(struct input_event){ .type=EV_KEY, .code=code, .value=value }, record, out);
}

static void keys_frame(struct keyboard *kb, struct output *out)
{
    keyboard_event(kb, &(struct input_event){ .type=EV_SYN, .code=SYN_REPORT }, record, out);
}

static void pad(struct touchpad *tp, struct output *out, int type, int code, int value)
{
    touchpad_event(tp, &(struct input_event){ .type=type, .code=code, .value=value }, record, out);
}

static void finger(struct touchpad *tp, struct output *out, int slot, int id, int x, int y)
{
    pad(tp, out, EV_ABS, ABS_MT_SLOT, slot);
    pad(tp, out, EV_ABS, ABS_MT_TRACKING_ID, id);
    if (id >= 0) {
        pad(tp, out, EV_ABS, ABS_MT_POSITION_X, x);
        pad(tp, out, EV_ABS, ABS_MT_POSITION_Y, y);
    }
}

int main(void)
{
    struct keyboard kb;
    struct touchpad tp;
    struct output out = {0};
    keyboard_reset(&kb);
    touchpad_reset(&tp);

    key(&kb, &out, KEY_LEFTSHIFT, 1);
    key(&kb, &out, KEY_A, 1);
    keys_frame(&kb, &out);
    assert(out.count[KEYBOARD] == 1);
    assert(!memcmp(out.report[KEYBOARD], (uint8_t[]){2, 0, 4, 0, 0, 0, 0, 0}, KEYBOARD_SIZE));
    key(&kb, &out, KEY_A, 2);
    keys_frame(&kb, &out);
    assert(out.count[KEYBOARD] == 1); /* host supplies repeat */
    key(&kb, &out, KEY_A, 0);
    key(&kb, &out, KEY_LEFTSHIFT, 0);
    keys_frame(&kb, &out);
    assert(!memcmp(out.report[KEYBOARD], (uint8_t[KEYBOARD_SIZE]){0}, KEYBOARD_SIZE));
    key(&kb, &out, KEY_VOLUMEUP, 1);
    keys_frame(&kb, &out);
    assert(out.count[KEYBOARD] == 2 && out.report[CONSUMER][0] == 4);
    key(&kb, &out, KEY_VOLUMEUP, 0);
    keys_frame(&kb, &out);
    assert(out.count[CONSUMER] == 2 && !out.report[CONSUMER][0]);
    for (int i = KEY_1; i <= KEY_7; ++i)
        key(&kb, &out, i, 1);
    keys_frame(&kb, &out);
    assert(!memcmp(out.report[KEYBOARD] + 2, (uint8_t[]){1, 1, 1, 1, 1, 1}, 6));
    key(&kb, &out, KEY_7, 0);
    keys_frame(&kb, &out);
    assert(!memcmp(out.report[KEYBOARD] + 2, (uint8_t[]){30, 31, 32, 33, 34, 35}, 6));

    finger(&tp, &out, 2, 1, 400, 200);
    pad(&tp, &out, EV_SYN, SYN_REPORT, 0);
    assert(!out.count[POINTER]); /* no cursor jump on initial contact */
    finger(&tp, &out, 2, 1, 410, 196);
    pad(&tp, &out, EV_SYN, SYN_REPORT, 0);
    assert(!memcmp(out.report[POINTER], (uint8_t[]){0, 10, 252, 0}, POINTER_SIZE));
    finger(&tp, &out, 0, 2, 420, 200);
    pad(&tp, &out, EV_SYN, SYN_REPORT, 0);
    assert(out.count[POINTER] == 1);
    for (int step = 1; step <= 2; ++step) {
        finger(&tp, &out, 0, 2, 420, 200 + 16 * step);
        finger(&tp, &out, 2, 1, 410, 196 + 16 * step);
        pad(&tp, &out, EV_SYN, SYN_REPORT, 0);
    }
    assert(out.count[POINTER] == 2);
    assert(!memcmp(out.report[POINTER], (uint8_t[]){0, 0, 0, 255}, POINTER_SIZE));
    pad(&tp, &out, EV_KEY, BTN_LEFT, 1);
    pad(&tp, &out, EV_SYN, SYN_REPORT, 0);
    assert(out.report[POINTER][0] == 2); /* two fingers + physical press */
    finger(&tp, &out, 0, -1, 0, 0);
    pad(&tp, &out, EV_SYN, SYN_REPORT, 0);
    assert(out.count[POINTER] == 3); /* button stays latched through a finger change */
    pad(&tp, &out, EV_KEY, BTN_LEFT, 0);
    pad(&tp, &out, EV_SYN, SYN_REPORT, 0);
    assert(!memcmp(out.report[POINTER], (uint8_t[POINTER_SIZE]){0}, POINTER_SIZE));
    puts("PASS: modifiers, release, rollover, volume, pointer deltas and two-finger gestures");
}
