@ TwlBg of TWL_FIRM v10962 (New 3DS): third display mode "wide 1:1", code cave.
@
@ Stock knows two modes, chosen once at launch: scaled (nothing held) and 1:1 (START or SELECT held). One mode
@ value drives both axes and both screens. These four routines add "wide": SELECT held alone gives the stock 1:1
@ mode with one difference, the top screen is captured 320 wide with the stock 4-to-5 horizontal kernel and shown
@ 320 x 192. The byte STATE + 1 (unused by stock) carries the choice. Why and how: docs/findings.md.
@
@ Placed at 0x301948 in a run of unreferenced capture-driver helpers (0x301946..0x301b30) of the init part, which
@ is mapped only during start-up. Every call site runs during start-up. Each routine is reached by a `bl` written
@ over a stock instruction (records in twlbg-wide.py).
@   as -march=armv6k wide.S; ld -Ttext=0x301948; objcopy -O binary

    .syntax unified
    .thumb
    .text

    .equ STATE,         0x127190    @ +0 "unscaled" flag (stock), +1 "wide" (added)
    .equ CAPTURE_SETUP, 0x300c8a    @ (driver object, mode): scalers, size and stride for both screens
    .equ SET_SIZE,      0x301884    @ (driver object, width, height): size register of both devices, DMA sizes
    .equ SET_STRIDE,    0x30184c    @ (driver object, stride): DMA sizes
    .equ TOP_HSCALER,   0x1ec11300  @ top capture device, horizontal scaler: length - 1, pattern, matrix at +0x40
    .equ KERNEL,        0x34b094    @ stock 4-to-5 kernel: 6 rows (taps) of 5 signed 16-bit entries (phases)
    .equ GL_FINISH,     0x103c4c    @ the call that gl_sizes replaces
    .equ LCD_WINDOW,    0x1137d8    @ (unused, screen mask, y, height, stack: x, width)

    .global buttons, capture, gl_sizes, top_window, kernel

@ Replaces `beq; movs r0, #1; strb r0, [r4]` after the button read.
@ r0 = held buttons (bit 0 SELECT, bit 1 START), r4 = STATE.
    .thumb_func
buttons:
    cmp     r0, #1
    bne     1f
    strb    r0, [r4, #1]            @ SELECT alone: wide
1:  cmp     r0, #0
    beq     2f
    movs    r0, #1
2:  strb    r0, [r4]                @ stock: any of the two held means unscaled
    bx      lr

@ Replaces `bl CAPTURE_SETUP`. r0 = driver object, r1 = stock mode (0 when unscaled), r4 = STATE.
    .thumb_func
capture:
    push    {r3, r4, r5, r6, r7, lr}
    mov     r5, r0
    bl      CAPTURE_SETUP           @ stock 1:1: 256 x 200, stride 256, identity kernel on both axes
    ldrb    r1, [r4, #1]
    cmp     r1, #0
    beq     3f
    mov     r0, r5
    movs    r1, #0xa0
    lsls    r1, r1, #1              @ 320
    movs    r2, #200
    bl      SET_SIZE
    mov     r0, r5
    movs    r1, #1
    lsls    r1, r1, #9              @ 512, the stride of the stock scaled mode
    bl      SET_STRIDE
    ldr     r0, =TOP_HSCALER
    movs    r1, #4                  @ 5 output pixels per pattern
    str     r1, [r0]
    movs    r1, #0xf                @ which take 4 source pixels
    str     r1, [r0, #4]
    adds    r0, #0x40
    ldr     r1, kernel              @ the build may point this at its own table (--filter)
    movs    r2, #6
1:  movs    r3, #0                  @ column * 2
2:  ldrsh   r6, [r1, r3]
    adds    r6, #8                  @ as the stock driver writes the horizontal matrix
    lsls    r7, r3, #1
    str     r6, [r0, r7]
    adds    r3, #2
    cmp     r3, #10
    blt     2b
    adds    r1, #10
    adds    r0, #0x20
    subs    r2, #1
    bne     1b
3:  pop     {r3, r4, r5, r6, r7, pc}

@ Replaces `bl GL_FINISH` at the end of the GL size setup. r0 = GL object, r1 is passed on.
@ The stock 1:1 branch has just stored texture width 256, top width 256, bottom width 256, height 192.
    .thumb_func
gl_sizes:
    ldr     r2, =STATE
    ldrb    r2, [r2, #1]
    cmp     r2, #0
    beq     1f
    movs    r3, #0x84
    movs    r2, #1
    lsls    r2, r2, #9
    strh    r2, [r0, r3]            @ texture width 512 = capture stride
    movs    r3, #0x88
    movs    r2, #0xa0
    lsls    r2, r2, #1
    str     r2, [r0, r3]            @ top width 320
1:  ldr     r3, =GL_FINISH + 1
    bx      r3

@ Replaces `bl LCD_WINDOW` for the top screen in the 1:1 block. [sp] = x, [sp, #4] = width.
    .thumb_func
top_window:
    ldr     r0, =STATE              @ r0 is not an argument of LCD_WINDOW
    ldrb    r0, [r0, #1]
    cmp     r0, #0
    beq     1f
    movs    r0, #40
    str     r0, [sp]
    movs    r0, #0xa0
    lsls    r0, r0, #1
    str     r0, [sp, #4]
1:  ldr     r0, =LCD_WINDOW + 1
    bx      r0

    .pool
    .align  2
kernel:
    .word   KERNEL
