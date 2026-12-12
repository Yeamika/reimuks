/* SPDX-License-Identifier: GPL-2.0-only */
#include "reports.h"
#include <string.h>

/* IDs are carried by the GATT Report References, not in the value bytes. */
const uint8_t report_map[] = {
    /* Keyboard (1): eight modifiers, six keys, and one Caps/Num/etc LED byte. */
    0x05,0x01, 0x09,0x06, 0xa1,0x01, 0x85,0x01,
    0x05,0x07, 0x19,0xe0, 0x29,0xe7, 0x15,0x00, 0x25,0x01,
    0x75,0x01, 0x95,0x08, 0x81,0x02, 0x75,0x08, 0x95,0x01, 0x81,0x03,
    0x05,0x08, 0x19,0x01, 0x29,0x05, 0x75,0x01, 0x95,0x05, 0x91,0x02,
    0x75,0x03, 0x95,0x01, 0x91,0x03,
    0x05,0x07, 0x19,0x00, 0x29,0x65, 0x15,0x00, 0x25,0x65,
    0x75,0x08, 0x95,0x06, 0x81,0x00, 0xc0,
    /* Mouse (2): three buttons, relative X/Y, vertical wheel. */
    0x05,0x01, 0x09,0x02, 0xa1,0x01, 0x85,0x02, 0x09,0x01, 0xa1,0x00,
    0x05,0x09, 0x19,0x01, 0x29,0x03, 0x15,0x00, 0x25,0x01,
    0x75,0x01, 0x95,0x03, 0x81,0x02, 0x75,0x05, 0x95,0x01, 0x81,0x03,
    0x05,0x01, 0x09,0x30, 0x09,0x31, 0x09,0x38, 0x15,0x81, 0x25,0x7f,
    0x75,0x08, 0x95,0x03, 0x81,0x06, 0xc0, 0xc0,
    /* Consumer keys (3): mute, volume down and up. */
    0x05,0x0c, 0x09,0x01, 0xa1,0x01, 0x85,0x03,
    0x09,0xe2, 0x09,0xea, 0x09,0xe9, 0x15,0x00, 0x25,0x01,
    0x75,0x01, 0x95,0x03, 0x81,0x02, 0x75,0x05, 0x95,0x01, 0x81,0x03, 0xc0,
};
const size_t report_map_size = sizeof(report_map);
const size_t report_sizes[] = { KEYBOARD_SIZE, POINTER_SIZE, CONSUMER_SIZE };

static const uint8_t usages[KEY_CNT] = {
    [KEY_A]=0x04, [KEY_B]=0x05, [KEY_C]=0x06, [KEY_D]=0x07, [KEY_E]=0x08,
    [KEY_F]=0x09, [KEY_G]=0x0a, [KEY_H]=0x0b, [KEY_I]=0x0c, [KEY_J]=0x0d,
    [KEY_K]=0x0e, [KEY_L]=0x0f, [KEY_M]=0x10, [KEY_N]=0x11, [KEY_O]=0x12,
    [KEY_P]=0x13, [KEY_Q]=0x14, [KEY_R]=0x15, [KEY_S]=0x16, [KEY_T]=0x17,
    [KEY_U]=0x18, [KEY_V]=0x19, [KEY_W]=0x1a, [KEY_X]=0x1b,
    [KEY_Y]=0x1c, [KEY_Z]=0x1d,
    [KEY_1]=0x1e, [KEY_2]=0x1f, [KEY_3]=0x20, [KEY_4]=0x21, [KEY_5]=0x22,
    [KEY_6]=0x23, [KEY_7]=0x24, [KEY_8]=0x25, [KEY_9]=0x26, [KEY_0]=0x27,
    [KEY_ENTER]=0x28, [KEY_ESC]=0x29, [KEY_BACKSPACE]=0x2a, [KEY_TAB]=0x2b,
    [KEY_SPACE]=0x2c, [KEY_MINUS]=0x2d, [KEY_EQUAL]=0x2e,
    [KEY_LEFTBRACE]=0x2f, [KEY_RIGHTBRACE]=0x30, [KEY_BACKSLASH]=0x31,
    [KEY_SEMICOLON]=0x33, [KEY_APOSTROPHE]=0x34, [KEY_GRAVE]=0x35,
    [KEY_COMMA]=0x36, [KEY_DOT]=0x37, [KEY_SLASH]=0x38, [KEY_CAPSLOCK]=0x39,
    [KEY_F1]=0x3a, [KEY_F2]=0x3b, [KEY_F3]=0x3c, [KEY_F4]=0x3d,
    [KEY_F5]=0x3e, [KEY_F6]=0x3f, [KEY_F7]=0x40, [KEY_F8]=0x41,
    [KEY_F9]=0x42, [KEY_F10]=0x43, [KEY_F11]=0x44, [KEY_F12]=0x45,
    [KEY_SYSRQ]=0x46, [KEY_HOME]=0x4a, [KEY_PAGEUP]=0x4b, [KEY_DELETE]=0x4c,
    [KEY_END]=0x4d, [KEY_PAGEDOWN]=0x4e, [KEY_RIGHT]=0x4f, [KEY_LEFT]=0x50,
    [KEY_DOWN]=0x51, [KEY_UP]=0x52,
    [KEY_LEFTCTRL]=0xe0, [KEY_LEFTSHIFT]=0xe1, [KEY_LEFTALT]=0xe2, [KEY_LEFTMETA]=0xe3,
    [KEY_RIGHTCTRL]=0xe4, [KEY_RIGHTSHIFT]=0xe5, [KEY_RIGHTALT]=0xe6, [KEY_RIGHTMETA]=0xe7,
};

void keyboard_reset(struct keyboard *keyboard)
{
    memset(keyboard, 0, sizeof(*keyboard));
}

void keyboard_event(struct keyboard *keyboard, const struct input_event *ev,
                    report_fn emit, void *user)
{
    if (ev->type == EV_KEY && ev->code < KEY_CNT && (ev->value == 0 || ev->value == 1))
        keyboard->down[ev->code] = ev->value == 1;
    if (ev->type != EV_SYN || ev->code != SYN_REPORT)
        return;

    uint8_t report[KEYBOARD_SIZE] = {0};
    unsigned n = 0;
    for (unsigned i = 0; i < KEY_CNT; ++i) {
        if (!keyboard->down[i] || !usages[i])
            continue;
        if (usages[i] >= 0xe0)
            report[0] |= 1u << (usages[i] - 0xe0);
        else if (n < 6)
            report[2 + n++] = usages[i];
        else
            n = 7;
    }
    if (n > 6)
        memset(report + 2, 1, 6); /* ErrorRollOver */
    if (memcmp(report, keyboard->last, sizeof(report))) {
        memcpy(keyboard->last, report, sizeof(report));
        emit(user, KEYBOARD, report);
    }
    uint8_t media = keyboard->down[KEY_MUTE] | (keyboard->down[KEY_VOLUMEDOWN] << 1)
                    | (keyboard->down[KEY_VOLUMEUP] << 2);
    if (media != keyboard->last_consumer) {
        keyboard->last_consumer = media;
        emit(user, CONSUMER, &media);
    }
}

void touchpad_reset(struct touchpad *pad)
{
    memset(pad, 0, sizeof(*pad));
    for (int i = 0; i < SLOTS; ++i)
        pad->contacts[i].id = pad->previous[i].id = -1;
}

static uint8_t axis(int offset)
{
    return (uint8_t)(offset < -127 ? -127 : offset > 127 ? 127 : offset);
}

void touchpad_event(struct touchpad *pad, const struct input_event *ev,
                    report_fn emit, void *user)
{
    if (ev->type == EV_ABS) {
        if (ev->code == ABS_MT_SLOT) {
            pad->slot = ev->value >= 0 && ev->value < SLOTS ? ev->value : -1;
        } else if (pad->slot >= 0) {
            struct contact *c = &pad->contacts[pad->slot];
            if (ev->code == ABS_MT_TRACKING_ID)
                c->id = ev->value;
            /* Match the range checked by the W202DS driver. */
            else if (ev->code == ABS_MT_POSITION_X && ev->value >= 0 && ev->value <= 1177)
                c->x = ev->value;
            else if (ev->code == ABS_MT_POSITION_Y && ev->value >= 0 && ev->value <= 591)
                c->y = ev->value;
        }
    } else if (ev->type == EV_KEY && ev->code == BTN_LEFT) {
        pad->click = ev->value != 0;
    }
    if (ev->type != EV_SYN || ev->code != SYN_REPORT)
        return;

    int count = 0, dx = 0, dy = 0, wheel = 0;
    bool stable = true;
    for (int i = 0; i < SLOTS; ++i) {
        const struct contact *c = &pad->contacts[i], *prev = &pad->previous[i];
        stable &= c->id == prev->id;
        if (c->id >= 0) {
            ++count;
            dx += c->x - prev->x;
            dy += c->y - prev->y;
        }
    }
    int button = pad->click ? (pad->button ? pad->button : (count == 2 ? 2 : 1)) : 0;
    if (!stable || count != 2 || button)
        pad->scroll = 0;
    if (stable && count == 2 && !button) {
        /* Sum of both fingers' Y deltas; 32 units of mean travel per tick. */
        pad->scroll -= dy;
        wheel = pad->scroll / 64;
        pad->scroll %= 64;
    }
    if (!stable || count != 1)
        dx = dy = 0;
    if (button != pad->button || dx || dy || wheel) {
        const uint8_t report[] = { (uint8_t)button, axis(dx), axis(dy), axis(wheel) };
        emit(user, POINTER, report);
    }
    pad->button = button;
    memcpy(pad->previous, pad->contacts, sizeof(pad->previous));
}
