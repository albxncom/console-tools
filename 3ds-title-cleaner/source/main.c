// Title Cleaner: deletes the SD applications listed in sdmc:/3ds/title-cleaner/delete.txt.
// Each line: <title ID hex> TAB <expected product code> TAB <name>. A title is only deleted if it is
// an SD application (high word 00040000) and its installed product code matches the expected one,
// so a wrong or stale list can never hit another title. Nothing happens before A is pressed.
#include <3ds.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define LIST_PATH "sdmc:/3ds/title-cleaner/delete.txt"
#define LOG_PATH "sdmc:/3ds/title-cleaner/log.txt"
#define MAX_TITLES 512

typedef struct {
    u64 tid;
    char expected[17];
    char found[17];
    char name[48];
    bool ok;
} Entry;

static Entry entries[MAX_TITLES];
static PrintConsole top, bottom;

static int loadList(void) {
    FILE *f = fopen(LIST_PATH, "r");
    if (!f) return -1;
    char line[256];
    int n = 0;
    while (n < MAX_TITLES && fgets(line, sizeof line, f)) {
        if (line[0] == '#') continue;
        char *tid = strtok(line, "\t\r\n");
        char *code = strtok(NULL, "\t\r\n");
        char *name = strtok(NULL, "\r\n");
        if (!tid || !code) continue;
        Entry *e = &entries[n++];
        e->tid = strtoull(tid, NULL, 16);
        snprintf(e->expected, sizeof e->expected, "%s", code);
        snprintf(e->name, sizeof e->name, "%s", name ? name : "");
    }
    fclose(f);
    return n;
}

static u32 waitFor(u32 keys) {
    while (aptMainLoop()) {
        hidScanInput();
        u32 down = hidKeysDown() & keys;
        if (down) return down;
        gspWaitForVBlank();
    }
    return 0;
}

int main(void) {
    gfxInitDefault();
    consoleInit(GFX_TOP, &top);
    consoleInit(GFX_BOTTOM, &bottom);
    Result res = amInit();
    int n = R_SUCCEEDED(res) ? loadList() : -2;

    consoleSelect(&bottom);
    if (n < 0) {
        if (n == -1) printf("Cannot read\n%s\n", LIST_PATH);
        else printf("amInit failed: %08lX\n", res);
        printf("\nSTART: exit\n");
        waitFor(KEY_START);
        if (n != -2) amExit();
        gfxExit();
        return 0;
    }

    consoleSelect(&top);
    int ok = 0;
    for (int i = 0; i < n; i++) {
        Entry *e = &entries[i];
        char code[17] = {0};
        bool isSdApp = (e->tid >> 32) == 0x00040000;
        if (isSdApp && R_SUCCEEDED(AM_GetTitleProductCode(MEDIATYPE_SD, e->tid, code))) {
            snprintf(e->found, sizeof e->found, "%s", code);
            e->ok = strcmp(e->found, e->expected) == 0;
        } else {
            snprintf(e->found, sizeof e->found, "%s", isSdApp ? "not installed" : "not an SD app");
        }
        ok += e->ok;
        printf("%s %s %.28s\n", e->ok ? "\x1b[32mOK  \x1b[0m" : "\x1b[31mSKIP\x1b[0m", e->ok ? e->expected : e->found, e->name);
    }

    consoleSelect(&bottom);
    printf("%d of %d titles match.\n%d will be skipped.\n\nA: delete %d titles\nB: cancel\n", ok, n, n - ok, ok);
    if (ok == 0 || waitFor(KEY_A | KEY_B) != KEY_A) {
        amExit();
        gfxExit();
        return 0;
    }

    FILE *log = fopen(LOG_PATH, "w");
    int deleted = 0, failed = 0;
    for (int i = 0; i < n; i++) {
        Entry *e = &entries[i];
        if (!e->ok) {
            if (log) fprintf(log, "skip   %016llX %s (found %s)\n", e->tid, e->name, e->found);
            continue;
        }
        res = AM_DeleteTitle(MEDIATYPE_SD, e->tid);
        if (R_SUCCEEDED(res)) deleted++; else failed++;
        if (log) fprintf(log, "%s %016llX %s %08lX\n", R_SUCCEEDED(res) ? "delete" : "FAILED", e->tid, e->name, res);
        printf("\r%d deleted, %d failed", deleted, failed);
    }
    if (log) fclose(log);
    printf("\n\nDone. Log: %s\nRestart the console so the\nHOME Menu drops the icons.\n\nSTART: exit\n", LOG_PATH);
    waitFor(KEY_START);
    amExit();
    gfxExit();
    return 0;
}
