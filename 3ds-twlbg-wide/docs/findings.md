# Findings: TwlBg display setup

Static analysis of the stock TwlBg from TWL_FIRM v10962 (New 3DS, title 0004013820000102), decompressed `.code` sha256 `5ae86470a4f00ca102c829928493a94bfae3119bd53c7e1679747ba69dbb958c`, size 0x1aa750. The patch is built and passes the emulator tests (section "Tests"). It was tried once on a console (New 3DS XL, 2026-11-11): the repacked stock module behaved like stock, and the wide mode came up, but the open questions below were not checked point by point. Offsets are file offsets into the decompressed `.code` unless marked as an address.

## Memory layout

- The exheader maps text at 0x300000 (size 0x4720c), read-only data right behind it (0x34720c, size 0x163088) and data at 0x4aa294. In that view, address = 0x300000 + file offset.
- The text is two programs in one blob. A descriptor at file 0x1a8 (after the bytes `7f 00 01 00 00 00 f0 1e`) holds `0x31f040, 0x281cc, 0x1281d0, 0x5f90`.
  - Init part: file 0x0 to 0x1f040, runs in place at 0x300000 + offset. It holds one-time setup code (capture driver setup, GL resource creation, static constructors).
  - Persistent part: file 0x1f040 to 0x4720c, copied to 0x100000 and run there (address = file offset + 0xe0fc0). 0x1281d0 with length 0x5f90 follows the copy and is the zero-filled area of that program.
- Thumb `bl` pairs with a +0x200000 displacement are calls from the persistent part into the init part. They are only valid during start-up: `main` (file 0x1f084, address 0x100044) ends its setup with a kernel call at address 0x1002f0, after which TWPatch's notes say the init mapping goes away.
- IO is mapped at 0x1ec00000 + (physical - 0x10100000): capture ("LGYFB") top 0x1ec11000, bottom 0x1ec10000, HID 0x1ec46000, LCD config top 0x1ed02200, bottom 0x1ed02a00.
- State struct at address 0x127190 (inside the copied image, all zero initially): byte +0 is the "unscaled" flag, +0xc the capture driver object, +0x10 and up handles and buffers. Code that loads this address only touches +0, +4, +8, +0xc, +0x10, +0x14 and +0x1c.

## Display setup as found

### 1. From the flag to the capture hardware

- Button check, file 0x1f0e8 (address 0x1000a8), bytes `00 88 c0 43 00 07 80 0f 00 d0 01 20 20 70`: reads HID, inverts, keeps bits 2 and 3 (after the shifts bit 0 is SELECT, bit 1 is START), turns any non-zero value into 1 and stores it as the flag.
  - Two other paths set the flag without reading buttons: one stores 0, one restores a saved value through address 0x100e08 (taken when the call at 0x10008a returns non-zero; when that happens is not established).
- The flag is consumed four times in `main`:
  1. Address 0x1000ba: saved through 0x100e4c (the value the restore path reads back).
  2. Address 0x1000d8: init-part call 0x300b1c, which sets up the touch panel calibration for the layout.
  3. Address 0x1000ec to 0x1000fe (file 0x1f12c): capture mode = 0 when the flag is set, 1 otherwise, passed to init-part function 0x300c8a. This is the only caller.
  4. Address 0x100154 (file 0x1f194): picks one of two blocks that call the graphics init (0x300808) and set the LCD windows.
- Capture setup 0x300c8a (file 0xc8a), mode in r1:
  - mode 0: 256 x 200, stride 256. mode 1: 320 x 240, stride 512 (the `ff 24 41 34 f0 26` site at file 0xcf0). mode 2: 384 x 288, stride 512 (present, never requested).
  - It calls 0x300bcc to pick the scaler parameters by mode from read-only tables: mode 0 length 4, pattern 0xf, one-tap identity kernel (file 0x4b088); mode 1 length 5, pattern 0xf, the 6 x 5 Nintendo kernel (file 0x4b094, the table Luma's filter option replaces); mode 2 length 6, pattern 0x1b (file 0x4b0d0).
  - 0x301778 writes them: the same length and pattern go to the vertical scaler (+0x200) and the horizontal scaler (+0x300) of every capture device; the kernel goes to both matrices, the vertical one rescaled by 255/252 (6-bit colour), the horizontal one as is, each entry plus 8.
  - 0x301884 writes the same size register (+4) on every device after checking alignment (with the swizzled output used here, width and height must be multiples of 8), then 0x301502 recomputes the DMA sizes from the top device's size register and the stride.
  - 0x30184c stores the stride (driver object +0x14) and recomputes the DMA sizes.
- Scale enable bits: the driver init 0x30161e (file 0x161e) ORs 0x8006 into the control register of every device, so vertical and horizontal scaling are both always on. "Unscaled" is the scaler running an identity kernel. There is no per-axis and no per-screen setting anywhere in the stock code: one mode value drives both axes and both screens.
- The device table is at address 0x121008: top registers, bottom registers, then the two FIFO addresses.

### 2. Texture sizes, quad sizes, LCD windows

- The GL object (address 0x12a540, a member at +0xc0 of the graphics object at 0x12a480) gets its defaults from a constructor at address 0x11521a (file 0x3425a, `f8 b5 00 24 10 c0`): +0x80 type 0, +0x84 texture width 512 (`85 80` at file 0x34272), +0x88 top width 320, +0x8c bottom width 320, +0x90 height 240, +0xcd "scaling disabled" 0. A static initializer at 0x31e7f4, listed in the relative init array at file 0x1e550, runs it before `main`.
- GL size setup: persistent function at address 0x102850 (file 0x21890), called once from the graphics init (its only caller). It stores the type, "scaling disabled" (+0xcd) and "GPU scaling" (+0xce), then per mode:
  - Unscaled branch, file 0x21916 (`23 61 a1 80 a1 60 e1 60`): height 192, texture width 256, top and bottom width 256.
  - Scaled branch, file 0x21920: height 240, top and bottom width 320. It jumps into the middle of the unscaled branch (address 0x1028da) for the two width stores and leaves the texture width at the constructor's 512.
  - GPU-scaling branch, file 0x218fa: 320 x 240 output from a 256-wide texture; not used by stock (the argument is always 0).
  - All branches meet at address 0x102910 (file 0x21950), which calls 0x103c4c and then creates the textures.
- Textures (init part, once): 0x301bd8 defines four capture textures (two per screen) and 0x301e3a two render targets, all as texture width x 256, 3 bytes per pixel. 0x301b88 then clears each capture buffer with texture width x 768 bytes, which is exactly its size.
- Each frame is drawn in two passes per screen (persistent part). Pass 1 (address 0x103b24) copies the whole capture texture into the render target with a viewport of texture width x 256. Pass 2 (address 0x103c5c) draws the render target into the 240 x 400 or 240 x 320 display buffer. Both pass the texture width and 256 straight to the texture unit setup (0x110d38); there is no special case and no second mechanism.
- Vertex data, 0x306504 (ARM, init part, once). One pixel is 0.32 units.
  - Display quads are height x width pixels per screen, centred. When "scaling disabled" is set, the top quad (DS only) moves 24 pixels towards one edge and the bottom quad 24 pixels the other way. This shift is the only use of +0xcd in the module.
  - Texture coordinates: u from 0 to width / texture width (top uses +0x88, bottom +0x8c), v from 1 - height / 256 to 1. Height and texture width are shared by both screens.
- Resulting values per mode:

| Mode | Texture | Top u | Bottom u | v | Quads |
| --- | --- | --- | --- | --- | --- |
| Stock 1:1 | 256 x 256 | 0..1 | 0..1 | 0.25..1 | 256 x 192, shifted 24 px |
| Stock scaled | 512 x 256 | 0..0.625 | 0..0.625 | 0.0625..1 | 320 x 240, centred |
| Wide 1:1 (this patch) | 512 x 256 | 0..0.625 | 0..0.5 | 0.25..1 | top 320 x 192, bottom 256 x 192, shifted 24 px |

- LCD windows: address 0x1137d8 (file 0x32818), arguments (unused, screen mask with bit 0 top and bit 1 bottom, y start, height, then on the stack x start, width). The first argument register is overwritten at once. It writes start and end (start + size - 1) to LCD config +0x10/+0x14 (y) and +0x18/+0x1c (x). Its three callers are all in `main`.
  - Unscaled: top y 0, height 192, x 72, width 256; bottom y 48, height 192, x 32, width 256.
  - Scaled: top y 0, height 240, x 40, width 320; bottom y 0, height 240, x 0, width 320.

### 2a. Capture buffers and DMA

- The capture buffers are the capture textures. The graphics object registers an allocator callback (address 0x1055bc); for the capture textures it allocates from a heap over VRAM at 0x1F000000 (0x300000 bytes, set up at address 0x102970) and records the address in the table at 0x12be68 under the index (1 to 4) that 0x1055ac set just before. A buffer is therefore texture width x 256 x 3 bytes: 196,608 in stock 1:1 mode, 393,216 in stock scaled mode.
- Pixel format: the driver init (0x30161e) selects format 1 (control bits 8 and 9), 3 bytes per pixel, and swizzled output.
- 0x301502 derives the DMA parameters from the top device's size register, the format and the stride: bytes per 8 lines = width x 8 x 3 (driver object +0x20), destination step per 8 lines = stride x 8 x 3 (+0x24), total = width x height x 3 (+0x58). Nothing is tabled per mode.
- 0x301884 (obj, width, height) requires both to be multiples of 8, writes ((height - 1) << 16) | (width - 1) to the size register of every device and recomputes the DMA parameters. 0x30184c (obj, stride) stores the stride and recomputes them.
- The scaler tables in read-only data are row-major: 6 rows (taps) of one signed 16-bit entry per phase. 0x300bcc copies the chosen table into a stack buffer, and 0x301778 writes entry (row, column) to matrix register +0x40 + row * 0x20 + column * 4.

### 3. What runs again after start

- The persistent part touches the capture registers only through the device table or the top base address. All such code was located: start (control bit 0), stop, a one-frame sync, status read and acknowledge, interrupt mask, FIFO flush, and control bit 16. None of it writes the size register, the scaler registers or the scale enable bits.
- Capture restarts (driver thread at address 0x102a20, and the stop, sync, start sequence around address 0x1041a8) reprogram the DMA from values stored in the driver object at init. They do not recompute them.
- The LCD window registers are written only by 0x1137d8, and its three callers are all in `main`.
- So the stock program sets sizes, scalers and windows once at launch and relies on them staying put, also across sleep. A launch-time patch is in the same position as stock.

### 4. Free space

- Init part: file 0x1946 to 0x1b30 (0x1ea bytes), starting with `00 23 49 01 f0 b5 16 01`. It is a run of unused capture-driver helpers (dither and read-back functions). No call and no pointer into this range exists anywhere in the module. TWPatch uses the same range for its run-once code (0x1e0 bytes from the first 4-aligned offset). Thumb `bl` from the persistent part reaches it. The cave of this patch starts at file 0x1948 (address 0x301948) and is 164 bytes long.
- Persistent part: not needed, see 3.

## The patch: SELECT = wide 1:1

Target state for SELECT held alone: everything as the stock 1:1 mode (flag 1, touch calibration, bottom screen, vertical position), except the top screen: capture 320 wide with the stock 4-to-5 horizontal kernel, texture 512 wide, quad and LCD window 320 wide at x 40.

The 1:1 path is the better base. The scaled path would need the vertical scalers of both devices and the bottom horizontal scaler rewritten, both LCD windows, height and bottom width changed, and the touch calibration call would receive the wrong mode. On the 1:1 path the GL side needs two values, and every consumer treats texture width, widths, height and the shift flag independently, so the mix uses only code that a stock mode already exercises. Texture width 512 is what stock scaled mode runs with, so buffer sizes and VRAM use equal that mode.

Because one mode value drives both axes and both screens, this cannot be done with constants. Four call sites are redirected to four short routines (`cave/wide.S`) in the init-part free space. A second byte, state struct +1 (address 0x127191), carries "wide".

| # | File offset | Address | Stock bytes | Change |
| --- | --- | --- | --- | --- |
| 1 | 0x1f0f0 | 0x1000b0 | `00 d0 01 20 20 70` | `bl buttons`, then a no-op. The routine gets the two button bits in r0 (bit 0 SELECT, bit 1 START) and the state struct in r4: it stores 1 to +1 if r0 is exactly 1, then stores (r0 != 0) to +0 as stock. |
| 2 | 0x1f13e | 0x1000fe | `00 f2 c4 fd` | `bl capture` instead of `bl 0x300c8a` (return value unused). The routine calls 0x300c8a unchanged and, if "wide", calls 0x301884 (obj, 320, 200) and 0x30184c (obj, 512), then writes the top horizontal scaler: length register 4, pattern 0xf, and the 6 x 5 kernel from address 0x34b094, each entry plus 8 as the stock driver does. |
| 3 | 0x1f1b8 | 0x100178 | `13 f0 2e fb` | `bl top_window` instead of `bl 0x1137d8` in the 1:1 block. The routine, if "wide", overwrites the two stack arguments with x 40 and width 320, then jumps to 0x1137d8. |
| 4 | 0x21954 | 0x102914 | `01 f0 9a f9` | `bl gl_sizes` instead of `bl 0x103c4c` at the common tail of the GL size setup. The routine, if "wide", stores texture width 512 and top width 320 over the values of the 1:1 branch, then jumps to 0x103c4c with its arguments untouched. |
| 5 | 0x1948 | 0x301948 | unused code | The four routines and their literals, 164 bytes. |

Record 4 sits at the common tail and not inside the 1:1 branch, because the scaled branch jumps into the middle of that branch (see section 2); a 4-byte `bl` there would be entered at its second half.

Resulting capture state in wide mode: size register 0x00c7013f (320 x 200) on both devices, stride 512, DMA 7,680 bytes per 8 lines with a destination step of 12,288 and a total of 192,000, vertical scalers and the bottom horizontal scaler identity as in stock 1:1, top horizontal scaler as in stock scaled.

Notes:

- The bottom device keeps an identity scaler but gets a 320-wide size register, so its lines carry 256 real pixels and 64 surplus ones. The bottom quad only samples the first 256 columns (u up to 0.5).
- START alone and START with SELECT stay stock 1:1; nothing held stays stock scaled. The paths that set the flag without reading buttons (see section 1) leave "wide" at 0.
- All four call sites run before the kernel call at address 0x1002f0, while the init part is still mapped. 0x102850 (record 4) has the graphics init as its only caller.

## Tests

`sh test.sh` builds the module and runs `tests/emulate.py` (unicorn). The stock capture setup, the GL size branch and the LCD window function run unmodified in the emulator, with IO as plain memory, and each test compares the patched module with what stock does in its own two modes:

- Buttons: the flag equals stock for nothing, SELECT, START, START with SELECT and unrelated buttons; "wide" is set for SELECT alone only.
- Capture: without "wide" the registers and the driver object equal stock in both modes. With "wide", the top horizontal scaler block, the stride and the per-8-lines sizes equal stock scaled; the size registers are 320 x 200; everything else equals stock 1:1.
- GL sizes: 512, 320, 256, 192 with "wide"; stock values otherwise; the replaced call still gets its arguments and return address.
- Top window: x 40 to 359 with "wide", 72 to 327 otherwise, y 0 to 191.

Four deliberate faults (scaler pattern, capture height, window offset, button bit) each make a test fail. The emulator says nothing about the hardware; see the open questions.

## Open questions

1. Bottom device with a size register wider than its scaler output (320 requested, 256 real pixels per line). Not verifiable from code. What the hardware puts into the surplus columns, and whether lines stay in sync, only a console shows. Stock does the same thing vertically in its 1:1 mode (200 lines requested, 192 real ones). The public TWPatch source (2020 alpha) is no evidence here: its widescreen routine writes only the top device's size register.
2. The DMA combination 320 wide, stride 512, 200 lines does not occur in stock. Each value occurs in a stock mode and the DMA setup is parametric, so it should hold.
3. State struct +1 is assumed to be unused padding; this rests on a search of code that loads the struct address.
4. When the restore path (flag from the object at 0x12746c, taken when the byte at 0x127349 is set, no button read) runs, and whether a relaunch inside DS mode can therefore drop "wide" while the game keeps running with its cheat.
5. Sleep: stock never rewrites these registers, so the patch should behave like stock, but whether the hardware keeps them is not visible in this module. The search for register writes covered literal addresses only, not computed ones.
6. The free range is unreferenced by direct calls and pointers; an indirect, computed reference cannot be excluded statically.
7. Geometry: 320 x 192 is 5:3, about 4% wider than the 16:10 the cheats target.
8. The texture definition call (0x31889c) was identified by its arguments only.

Resolved: the texture width in stock scaled mode is 512, set by the GL object's constructor (section 2). The capture buffers are the capture textures and grow with the texture width (section 2a). The kernel of TWL_FIRM accepts an external TwlBg with uncompressed code (console, 2026-11-11). Holding SELECT at launch triggers nothing besides the stock 1:1 mode (console, 2026-11-11).
